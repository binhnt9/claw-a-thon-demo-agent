import asyncio
import os
import re
from datetime import datetime

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from langchain.agents import create_agent
from langchain_core.tools import tool
from starlette.requests import Request
from starlette.responses import HTMLResponse

from greennode_agentbase import (
    GreenNodeAgentBaseApp,
    RequestContext,
    PingStatus,
)
from greennode_agentbase.memory import MemoryClient
from greennode_agentbase.memory.models import MemoryRecordSearchRequest
from greennode_agent_bridge import AgentBaseMemoryEvents
from langgraph.config import get_config

from financial_report import (
    load_plans, calc_dca, calc_loan_install, estimate_fv,
    fmt_vnd, fmt_vnd_short, get_vn_index, get_gold_prices,
)

load_dotenv()

app = GreenNodeAgentBaseApp()

_PLAN_COLOR   = "#2f855a"   # all plan sections — matches preview_report.html
_MARKET_COLOR = "#2b6cb0"
_RISK_COLOR   = "#c05621"
_AI_COLOR     = "#553c9a"


# ─── HTML helpers ─────────────────────────────────────────────────────────────

def _md_to_html(text: str) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', text)
    lines = text.split("\n")
    out, in_ul = [], False
    for line in lines:
        s = line.strip()
        if s.startswith("- ") or s.startswith("• "):
            if not in_ul:
                out.append('<ul style="margin:6px 0;padding-left:18px;">')
                in_ul = True
            out.append(f'<li style="margin:4px 0;font-size:13px;color:#2d3748;line-height:1.55;">{s[2:]}</li>')
        elif s.startswith("## ") or s.startswith("### "):
            if in_ul: out.append("</ul>"); in_ul = False
            out.append(f'<h4 style="margin:10px 0 4px;font-size:13px;color:#1a365d;font-weight:700;">{s.lstrip("# ")}</h4>')
        elif s.startswith("# "):
            if in_ul: out.append("</ul>"); in_ul = False
            out.append(f'<h3 style="margin:12px 0 5px;font-size:14px;color:#1a365d;font-weight:700;">{s[2:]}</h3>')
        elif s:
            if in_ul: out.append("</ul>"); in_ul = False
            out.append(f'<p style="margin:6px 0;font-size:13px;color:#2d3748;line-height:1.6;">{s}</p>')
        else:
            if in_ul: out.append("</ul>"); in_ul = False
    if in_ul:
        out.append("</ul>")
    return "\n".join(out)


def _calc_milestones(current_vnd, monthly_pmt, years, annual_rate, target_need):
    """Simulate year-by-year accumulation; return (year, fv_m, progress_html)."""
    r = annual_rate / 12
    step = 2 if years > 5 else 1
    milestones = []
    fv = float(current_vnd)
    reached = False
    for m in range(1, years * 12 + 1):
        fv = fv * (1 + r) + monthly_pmt
        if m % (step * 12) == 0 or m == years * 12:
            year = m // 12
            pct = min(100.0, fv / target_need * 100) if target_need > 0 else 0.0
            bar_color = "#38a169" if pct >= 100 else ("#2b6cb0" if pct >= 50 else "#e6a817")
            bar_w = min(60, int(pct * 0.6))
            bar = (
                f'<span style="display:inline-block;width:{bar_w}px;height:6px;'
                f'background:{bar_color};border-radius:3px;vertical-align:middle;margin-right:4px;"></span>'
            )
            if pct >= 100 and not reached:
                progress_html = f'{bar}<strong style="color:#38a169;">✅ 100%</strong>'
                reached = True
            elif pct >= 100:
                progress_html = f'{bar}<strong style="color:#38a169;">✅ 100%</strong>'
            else:
                progress_html = f'{bar}<span style="color:{bar_color};font-weight:600;">{pct:.0f}%</span>'
            milestones.append((year, round(fv / 1_000_000), progress_html))
    return milestones


def _build_plan_section(p: dict, annual_rate: float) -> str:
    icon, pid, name, notes = p["icon"], p["id"], p["name"], p["notes"]
    target_vnd    = p["target_vnd"]
    current_vnd   = p["current_value_vnd"]
    monthly_dca   = p["monthly_dca"]
    loan_install  = p["loan_install"]
    target_need   = p["target_need"]
    is_purchase   = p["type"] == "purchase"

    # ── Summary stats cells ──────────────────────────────────────────────────
    stats = [("Mục tiêu", fmt_vnd(target_vnd), None, "#1a202c")]
    if is_purchase:
        dp = p.get("down_payment_pct", 30)
        stats.append((f"Trả trước ({dp}%)",
                       fmt_vnd_short(target_vnd * dp / 100),
                       None, "#2b6cb0"))
    stats.append(("DCA/tháng",
                  fmt_vnd_short(monthly_dca) if monthly_dca >= 1e3 else fmt_vnd(monthly_dca),
                  None, "#2f855a"))
    if is_purchase and loan_install > 0:
        stats.append(("Trả nợ/tháng", fmt_vnd_short(loan_install), "sau khi mua", "#c05621"))

    cells_html = ""
    for i, (lbl, val, sub, clr) in enumerate(stats):
        br = "border-right:1px solid #e2e8f0;" if i < len(stats) - 1 else ""
        sub_tag = f'<p style="margin:2px 0 0;font-size:10px;color:#a0aec0;">{sub}</p>' if sub else ""
        cells_html += (
            f'<td style="padding:12px 14px;text-align:center;{br}">'
            f'<p style="margin:0;font-size:10px;color:#718096;text-transform:uppercase;">{lbl}</p>'
            f'<p style="margin:3px 0 0;font-size:17px;font-weight:700;color:{clr};">{val}</p>'
            f'{sub_tag}</td>'
        )

    # ── Milestone table ──────────────────────────────────────────────────────
    milestones  = _calc_milestones(current_vnd, monthly_dca, p["years"], annual_rate, target_need)
    m_rows = "".join(
        f'<tr style="border-bottom:1px solid #f0f0f0;">'
        f'<td style="padding:5px 8px;font-size:12px;">Năm {yr}</td>'
        f'<td style="padding:5px 8px;font-size:12px;font-weight:600;color:#2b6cb0;">~{fv_m:,} triệu ₫</td>'
        f'<td style="padding:5px 8px;font-size:12px;">{tick}</td>'
        f'</tr>'
        for yr, fv_m, tick in milestones
    )

    # ── Loan info (purchase only) ────────────────────────────────────────────
    loan_html = ""
    if is_purchase and loan_install > 0:
        loan_amt = target_vnd * (1 - p.get("down_payment_pct", 30) / 100)
        loan_html = (
            f'<h3 style="margin:0 0 8px;font-size:13px;color:#276749;">💳 Vay ngân hàng sau khi mua</h3>'
            f'<div style="background:#f0fff4;border-radius:7px;padding:10px 14px;margin-bottom:16px;">'
            f'<div style="display:flex;gap:20px;flex-wrap:wrap;">'
            f'<div><div style="font-size:10px;color:#718096;">Số tiền vay</div>'
            f'<div style="font-size:15px;font-weight:700;color:#276749;">{fmt_vnd_short(loan_amt)} ₫</div></div>'
            f'<div><div style="font-size:10px;color:#718096;">Trả hàng tháng</div>'
            f'<div style="font-size:15px;font-weight:700;color:#276749;">{fmt_vnd_short(loan_install)} triệu ₫</div></div>'
            f'<div><div style="font-size:10px;color:#718096;">Lãi suất</div>'
            f'<div style="font-size:15px;font-weight:700;color:#276749;">{p.get("loan_rate_pct",9)}%/năm</div></div>'
            f'<div><div style="font-size:10px;color:#718096;">Kỳ hạn</div>'
            f'<div style="font-size:15px;font-weight:700;color:#276749;">{p.get("loan_years",20)} năm</div></div>'
            f'</div></div>'
        )

    # ── Car model suggestions (car plan only) ───────────────────────────────
    car_models_html = ""
    if pid == "car":
        _CAR_MODELS = [
            ("Toyota Land Cruiser 300", "~4,0–4,5 tỷ",
             "Bền bỉ, giữ giá tốt, địa hình mọi loại",
             "Tốn xăng (~14L/100km), kích thước lớn"),
            ("Lexus RX 500h",           "~3,8–4,3 tỷ",
             "Hybrid tiết kiệm, bảo dưỡng tốt hơn BMW/MB",
             "Ít off-road, acquy hybrid cần chú ý"),
            ("BMW X5 xDrive40i",        "~3,9–4,5 tỷ",
             "Lái thể thao, nội thất công nghệ cao",
             "Chi phí bảo dưỡng cao, mất giá nhanh"),
            ("Mercedes-Benz GLE 450",   "~4,0–4,6 tỷ",
             "Đẳng cấp, thoải mái hàng ghế sau",
             "Bảo dưỡng 30–50 triệu/năm"),
            ("Volvo XC90 B6 AWD",       "~3,5–4,0 tỷ",
             "An toàn nhất phân khúc, êm ái",
             "Ít đại lý tại VN, phụ tùng đặt hàng"),
            ("Porsche Cayenne (base)",  "~4,0–4,5 tỷ",
             "Hiệu năng vượt trội, giữ giá tốt",
             "Dịch vụ rất cao"),
        ]
        model_rows = "".join(
            f'<tr style="border-bottom:1px solid #e2e8f0;vertical-align:top;">'
            f'<td style="padding:7px;font-size:12px;font-weight:700;">{m}</td>'
            f'<td style="padding:7px;font-size:11px;color:#4a5568;">{price}</td>'
            f'<td style="padding:7px;font-size:11px;color:#276749;">{pros}</td>'
            f'<td style="padding:7px;font-size:11px;color:#c05621;">{cons}</td>'
            f'</tr>'
            for m, price, pros, cons in _CAR_MODELS
        )
        car_models_html = (
            f'<h3 style="margin:16px 0 8px;font-size:13px;">🚘 Gợi ý dòng xe phù hợp ngân sách</h3>'
            f'<table width="100%" cellpadding="0" cellspacing="0" '
            f'style="border:1px solid #e2e8f0;border-radius:7px;overflow:hidden;font-size:12px;margin-bottom:14px;">'
            f'<tr style="background:#edf2f7;">'
            f'<th style="padding:7px;text-align:left;font-size:11px;">Mẫu xe</th>'
            f'<th style="padding:7px;text-align:left;font-size:11px;">Giá</th>'
            f'<th style="padding:7px;text-align:left;font-size:11px;color:#276749;">Ưu điểm</th>'
            f'<th style="padding:7px;text-align:left;font-size:11px;color:#c05621;">Nhược điểm</th>'
            f'</tr>{model_rows}</table>'
        )

    return (
        f'<div id="sec-{pid}" style="background:{_PLAN_COLOR};padding:12px 20px;">'
        f'<a href="#toc" style="float:right;font-size:11px;color:rgba(255,255,255,.7);text-decoration:none;">▲ Lên đầu</a>'
        f'<span style="color:#fff;font-weight:700;font-size:15px;">{icon} {name}</span>'
        f'</div>'
        f'<div style="padding:20px 24px;">'
        f'<table width="100%" cellpadding="0" cellspacing="0" '
        f'style="background:#f7fafc;border-radius:8px;overflow:hidden;margin-bottom:14px;">'
        f'<tr>{cells_html}</tr></table>'
        f'<p style="margin:0 0 14px;font-size:12px;color:#4a5568;background:#f7fafc;'
        f'padding:8px 12px;border-radius:6px;">📌 {notes}</p>'
        f'<h3 style="margin:16px 0 8px;font-size:13px;color:#1a365d;">'
        f'📈 Tích lũy ước tính (~{annual_rate*100:.0f}%/năm · DCA {fmt_vnd_short(monthly_dca)}/tháng)</h3>'
        f'<table width="100%" cellpadding="0" cellspacing="0" '
        f'style="background:#fff;border:1px solid #e2e8f0;border-radius:7px;overflow:hidden;margin-bottom:14px;">'
        f'<tr style="background:#ebf8ff;">'
        f'<th style="padding:6px 8px;text-align:left;font-size:11px;color:#2b6cb0;">Năm</th>'
        f'<th style="padding:6px 8px;text-align:left;font-size:11px;color:#2b6cb0;">Tích lũy ước tính</th>'
        f'<th style="padding:6px 8px;text-align:left;font-size:11px;color:#2b6cb0;">Đạt mục tiêu</th>'
        f'</tr>{m_rows}</table>'
        f'{car_models_html}'
        f'{loan_html}'
        f'</div>'
    )


def _build_gold_table(gold: dict) -> str:
    items = [
        ("🌍", "XAU/USD",              f'{gold["xau_usd"]["price"]} USD/oz', ""),
        ("🇻🇳", "SJC Miếng",           gold["sjc_mien"]["buy"],  gold["sjc_mien"]["sell"]),
        ("💛",  "DOJI 24K",            gold["doji_24k"]["buy"],  gold["doji_24k"]["sell"]),
        ("💍",  "PNJ Nhẫn 9999",       gold["pnj_nhan"]["buy"],  gold["pnj_nhan"]["sell"]),
    ]
    rows = ""
    for icon, label, buy, sell in items:
        sell_td = (
            f'<td style="padding:7px 8px;font-size:13px;color:#e53e3e;font-weight:600;">{sell}</td>'
            if sell else "<td></td>"
        )
        rows += (
            f'<tr style="border-bottom:1px solid #fef3c7;">'
            f'<td style="padding:7px 8px;font-size:12px;">{icon} {label}</td>'
            f'<td style="padding:7px 8px;font-size:13px;color:#38a169;font-weight:600;">{buy}</td>'
            f'{sell_td}</tr>'
        )
    return (
        '<table width="100%" cellpadding="0" cellspacing="0" '
        'style="margin-bottom:6px;background:#fffff0;border-radius:6px;overflow:hidden;">'
        '<tr style="background:#fef3c7;">'
        '<th style="padding:7px 8px;text-align:left;font-size:11px;color:#744210;">Loại vàng</th>'
        '<th style="padding:7px 8px;text-align:left;font-size:11px;color:#38a169;">Mua vào</th>'
        '<th style="padding:7px 8px;text-align:left;font-size:11px;color:#e53e3e;">Bán ra</th>'
        f'</tr>{rows}</table>'
        '<p style="margin:0;font-size:10px;color:#a0aec0;">Đơn vị: nghìn ₫/chỉ (VN) · USD/oz (TG) '
        '· Nguồn: SJC, DOJI, PNJ</p>'
    )


def _build_risk_section(plans: list) -> str:
    total_dca  = sum(p["monthly_dca"] for p in plans)
    total_loan = sum(p["loan_install"] for p in plans if p["loan_install"] > 0)

    dca_rows = ""
    for p in plans:
        loan_cell = (
            f'<td style="padding:7px 8px;font-size:12px;color:#c05621;">'
            f'{fmt_vnd_short(p["loan_install"])} triệu ₫/tháng</td>'
            if p["loan_install"] > 0 else
            '<td style="padding:7px 8px;font-size:12px;color:#a0aec0;">—</td>'
        )
        dca_rows += (
            f'<tr style="border-bottom:1px solid #f0f0f0;">'
            f'<td style="padding:7px 8px;font-size:13px;">{p["icon"]} {p["name"]}</td>'
            f'<td style="padding:7px 8px;font-size:13px;font-weight:600;color:#2b6cb0;">'
            f'{fmt_vnd_short(p["monthly_dca"])} triệu ₫/tháng</td>'
            f'{loan_cell}'
            f'<td style="padding:7px 8px;font-size:11px;color:#718096;">'
            f'{p["years"]} năm · {p.get("dca_frequency","monthly")}</td>'
            f'</tr>'
        )
    dca_rows += (
        f'<tr style="background:#fff5f5;">'
        f'<td style="padding:9px 8px;font-size:13px;font-weight:700;">Tổng DCA</td>'
        f'<td style="padding:9px 8px;font-size:14px;font-weight:700;color:#1a202c;">'
        f'{fmt_vnd_short(total_dca)} triệu ₫/tháng</td>'
        f'<td colspan="2"></td></tr>'
    )

    _RISKS = [
        ("🔴", "Lãi suất vay tăng",
         "Trả nợ tăng 2–4 tr/tháng mỗi +1%",
         "Chọn lãi cố định 3–5 năm đầu"),
        ("🔴", "Mất thu nhập đột ngột",
         "Không đủ DCA + trả nợ",
         "BH nhân thọ ≥ 5 năm TN; quỹ khẩn cấp 6 tháng"),
        ("🟡", "Thị trường giảm 30–40%",
         "Danh mục hụt vốn",
         "Giảm CP → TP/TG 2 năm trước khi cần"),
        ("🟡", "Lạm phát giá BĐS/xe",
         "Mục tiêu tăng 3–5%/năm",
         "Đặt dư 20%; review hàng năm"),
        ("🟢", "Tỷ giá biến động",
         "Xe nhập, ETF ngoại biến động",
         "Giữ phần lớn VND (<15% ngoại tệ)"),
    ]
    risk_rows = "".join(
        f'<tr style="border-bottom:1px solid #e2e8f0;vertical-align:top;">'
        f'<td style="padding:8px 7px;font-size:12px;white-space:nowrap;">{lvl}</td>'
        f'<td style="padding:8px 7px;font-size:12px;font-weight:700;">{name}</td>'
        f'<td style="padding:8px 7px;font-size:11px;color:#4a5568;">{impact}</td>'
        f'<td style="padding:8px 7px;font-size:11px;color:#276749;">{mit}</td>'
        f'</tr>'
        for lvl, name, impact, mit in _RISKS
    )

    return (
        f'<div id="sec-risk" style="background:{_RISK_COLOR};padding:12px 20px;">'
        f'<a href="#toc" style="float:right;font-size:11px;color:rgba(255,255,255,.7);text-decoration:none;">▲ Lên đầu</a>'
        f'<span style="color:#fff;font-weight:700;font-size:15px;">⚠️ Rủi ro dòng tiền tổng hợp</span>'
        f'</div>'
        f'<div style="padding:20px 24px;">'
        f'<h3 style="margin:0 0 12px;font-size:14px;">💸 Tổng DCA hàng tháng</h3>'
        f'<table width="100%" cellpadding="0" cellspacing="0" '
        f'style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;margin-bottom:8px;">'
        f'<tr style="background:#f7fafc;">'
        f'<th style="padding:7px 8px;text-align:left;font-size:11px;color:#4a5568;">Kế hoạch</th>'
        f'<th style="padding:7px 8px;text-align:left;font-size:11px;color:#4a5568;">DCA/tháng</th>'
        f'<th style="padding:7px 8px;text-align:left;font-size:11px;color:#4a5568;">Trả nợ sau mua</th>'
        f'<th style="padding:7px 8px;text-align:left;font-size:11px;color:#4a5568;">Chi tiết</th>'
        f'</tr>{dca_rows}</table>'
        f'<h3 style="margin:16px 0 8px;font-size:14px;color:#742a2a;">📋 Bảng rủi ro dòng tiền</h3>'
        f'<table width="100%" cellpadding="0" cellspacing="0" '
        f'style="border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;margin-bottom:16px;">'
        f'<tr style="background:#fed7d7;">'
        f'<th style="padding:7px;text-align:left;font-size:11px;color:#742a2a;">Mức</th>'
        f'<th style="padding:7px;text-align:left;font-size:11px;color:#742a2a;">Rủi ro</th>'
        f'<th style="padding:7px;text-align:left;font-size:11px;color:#742a2a;">Tác động</th>'
        f'<th style="padding:7px;text-align:left;font-size:11px;color:#742a2a;">Biện pháp</th>'
        f'</tr>{risk_rows}</table>'
        f'<div style="background:#f0fff4;border:1px solid #9ae6b4;border-radius:8px;padding:12px 16px;">'
        f'<p style="margin:0 0 6px;font-size:12px;font-weight:700;color:#276749;">✅ Khuyến nghị tổng thể</p>'
        f'<ul style="margin:0;padding-left:18px;font-size:12px;color:#2f855a;line-height:1.9;">'
        f'<li>Thứ tự ưu tiên: Quỹ khẩn cấp 6 tháng → Bảo hiểm nhân thọ → DCA kế hoạch</li>'
        f'<li>Ưu tiên: học vấn → nhà (tích sản) → xe (tiêu sản)</li>'
        f'<li>Tái cân bằng danh mục mỗi 6 tháng; giảm CP → TP/TG 2 năm trước mục tiêu</li>'
        f'</ul></div>'
        f'</div>'
    )


def _build_report_html(now, vn_data, gold, plans, expert_advice, annual_rate=0.10):
    date_str = now.strftime("%H:%M - %d/%m/%Y")
    vni      = vn_data.get("vnindex", "—")
    vni_chg  = vn_data.get("change", "")
    vni_color = "#38a169" if "+" in str(vni_chg) else ("#e53e3e" if "-" in str(vni_chg) else "#718096")

    # TOC pill links
    toc_links = (
        f'<a href="#sec-market" style="display:inline-block;margin:3px 4px;padding:5px 12px;'
        f'background:{_MARKET_COLOR};color:#fff;border-radius:14px;text-decoration:none;'
        f'font-size:12px;font-weight:600;">💛 Giá vàng</a>'
    )
    for p in plans:
        toc_links += (
            f'<a href="#sec-{p["id"]}" style="display:inline-block;margin:3px 4px;padding:5px 12px;'
            f'background:{_PLAN_COLOR};color:#fff;border-radius:14px;text-decoration:none;'
            f'font-size:12px;font-weight:600;">{p["icon"]} {p["name"]}</a>'
        )
    toc_links += (
        f'<a href="#sec-risk" style="display:inline-block;margin:3px 4px;padding:5px 12px;'
        f'background:{_RISK_COLOR};color:#fff;border-radius:14px;text-decoration:none;'
        f'font-size:12px;font-weight:600;">⚠️ Rủi ro dòng tiền</a>'
        f'<a href="#sec-ai" style="display:inline-block;margin:3px 4px;padding:5px 12px;'
        f'background:{_AI_COLOR};color:#fff;border-radius:14px;text-decoration:none;'
        f'font-size:12px;font-weight:600;">🤖 Lời khuyên AI</a>'
    )

    plan_sections = ""
    for p in plans:
        plan_sections += _build_plan_section(p, annual_rate)
        plan_sections += '<div style="height:1px;background:#e2e8f0;margin:0 24px;"></div>'

    gold_html = _build_gold_table(gold)
    risk_html = _build_risk_section(plans)
    advice_html = _md_to_html(expert_advice)

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>VN Market Morning Brief · GreenNode AgentBase</title>
</head>
<body style="margin:0;padding:0;background:#f0f4f8;font-family:'Segoe UI',Arial,sans-serif;">
<div style="max-width:680px;margin:20px auto;background:#fff;border-radius:12px;overflow:hidden;
            box-shadow:0 2px 12px rgba(0,0,0,.1);">

  <!-- Header -->
  <div style="background:linear-gradient(135deg,#1a365d 0%,#2b6cb0 100%);padding:22px 24px;">
    <p style="margin:0;color:#bee3f8;font-size:11px;letter-spacing:1px;text-transform:uppercase;">
      GreenNode AgentBase &nbsp;·&nbsp; Claw-a-thon 2026</p>
    <h1 style="margin:5px 0 0;color:#fff;font-size:22px;font-weight:700;">
      📊 VN Market Morning Brief</h1>
    <p style="margin:5px 0 0;color:#90cdf4;font-size:13px;">{date_str} &nbsp;·&nbsp; Tự động cập nhật &nbsp;·&nbsp; AI-powered</p>
  </div>

  <!-- VN-Index bar -->
  <div style="padding:14px 24px;background:#ebf8ff;border-bottom:2px solid #bee3f8;">
    <p style="margin:0;font-size:10px;color:#2b6cb0;letter-spacing:1px;text-transform:uppercase;">VN-INDEX</p>
    <p style="margin:3px 0 0;font-size:30px;font-weight:700;color:#1a365d;line-height:1;">
      {vni}
      <span style="font-size:14px;color:{vni_color};font-weight:600;margin-left:10px;">{vni_chg or "—"}</span>
    </p>
  </div>

  <!-- TOC -->
  <div id="toc" style="padding:12px 20px;background:#f7fafc;border-bottom:2px solid #e2e8f0;">
    <p style="margin:0 0 6px;font-size:11px;color:#718096;font-weight:600;
              text-transform:uppercase;letter-spacing:.5px;">📍 Nội dung</p>
    {toc_links}
  </div>

  <!-- Giá vàng section -->
  <div id="sec-market" style="background:{_MARKET_COLOR};padding:12px 20px;">
    <a href="#toc" style="float:right;font-size:11px;color:rgba(255,255,255,.7);text-decoration:none;">▲ Lên đầu</a>
    <span style="color:#fff;font-weight:700;font-size:15px;">🥇 Giá vàng hôm nay</span>
  </div>
  <div style="padding:20px 24px;">
    {gold_html}
  </div>
  <div style="height:4px;background:linear-gradient(90deg,#1a365d,#2b6cb0,#68d391);"></div>

  <!-- Investment plan sections -->
  {plan_sections}

  <!-- Risk section -->
  {risk_html}
  <div style="height:1px;background:#e2e8f0;margin:0 24px;"></div>

  <!-- AI Expert Advice -->
  <div id="sec-ai" style="background:{_AI_COLOR};padding:12px 20px;">
    <a href="#toc" style="float:right;font-size:11px;color:rgba(255,255,255,.7);text-decoration:none;">▲ Lên đầu</a>
    <span style="color:#fff;font-weight:700;font-size:15px;">🤖 Lời khuyên từ chuyên gia AI</span>
  </div>
  <div style="padding:20px 24px;">
    <p style="margin:0 0 14px;font-size:11px;color:#553c9a;background:#eef2ff;
              padding:8px 12px;border-radius:6px;border-left:3px solid #553c9a;">
      💡 Phân tích dựa trên dữ liệu thị trường thực tế và kế hoạch tài chính của bạn · GreenNode AI Platform</p>
    {advice_html}
  </div>

  <!-- Footer -->
  <div style="padding:12px 24px;background:#f7f8fc;border-top:2px solid #e2e8f0;text-align:center;">
    <p style="margin:0;font-size:10px;color:#a0aec0;">
      Nguồn: cafef.vn · sjc.com.vn · doji.vn · pnj.com.vn · gold-api.com<br>
      Tự động cập nhật lúc {date_str} · GreenNode AgentBase
    </p>
  </div>

</div>
</body>
</html>"""


# ─── Landing page handler ─────────────────────────────────────────────────────

async def ui_handler(request: Request) -> HTMLResponse:
    now = datetime.now()
    try:
        plans_cfg   = await asyncio.to_thread(load_plans)
        annual_rate = plans_cfg.get("annual_return_pct", 10) / 100

        vn_data, gold = await asyncio.gather(
            asyncio.to_thread(get_vn_index),
            asyncio.to_thread(get_gold_prices),
        )

        plan_summaries = []
        for plan in plans_cfg.get("plans", []):
            if not plan.get("enabled", True):
                continue
            pmt, monthly = calc_dca(plan, annual_rate)
            loan         = calc_loan_install(plan)
            fv           = estimate_fv(plan, annual_rate)
            target_need  = (
                plan["target_vnd"] * plan.get("down_payment_pct", 30) / 100
                if plan.get("type") == "purchase"
                else plan["target_vnd"]
            )
            plan_summaries.append({
                "id":                plan["id"],
                "name":              plan.get("name", ""),
                "icon":              plan.get("icon", "📌"),
                "type":              plan.get("type", "savings"),
                "target_vnd":        plan["target_vnd"],
                "years":             plan["years"],
                "current_value_vnd": plan.get("current_value_vnd", 0),
                "monthly_dca":       monthly,
                "loan_install":      loan,
                "estimated_fv":      fv,
                "target_need":       target_need,
                "notes":             plan.get("notes", ""),
                "down_payment_pct":  plan.get("down_payment_pct", 0),
                "loan_rate_pct":     plan.get("loan_rate_pct", 0),
                "loan_years":        plan.get("loan_years", 0),
                "dca_frequency":     plan.get("dca_frequency", "monthly"),
            })

        plan_lines = [
            f"- {p['icon']} {p['name']}: mục tiêu {fmt_vnd(p['target_vnd'])}, "
            f"{p['years']} năm, vốn hiện có {fmt_vnd(p['current_value_vnd'])}, "
            f"DCA/tháng {fmt_vnd(p['monthly_dca'])}, dự kiến {fmt_vnd(p['estimated_fv'])}"
            for p in plan_summaries
        ]
        vni_str  = f"VN-Index: {vn_data.get('vnindex','N/A')} ({vn_data.get('change','N/A')})"
        gold_str = (f"Vàng thế giới {gold['xau_usd']['price']} USD/oz, "
                    f"Vàng nhẫn PNJ {gold['pnj_nhan']['buy']}, DOJI 24K {gold['doji_24k']['buy']}")

        prompt = (
            f"Bạn là chuyên gia tài chính cá nhân với 20 năm kinh nghiệm tại thị trường Việt Nam.\n\n"
            f"Dữ liệu thị trường hôm nay ({now.strftime('%d/%m/%Y')}):\n"
            f"- {vni_str}\n"
            f"- {gold_str}\n\n"
            f"Các kế hoạch tài chính đang theo dõi:\n"
            + "\n".join(plan_lines)
            + "\n\nHãy đưa ra lời khuyên tài chính thực tế, súc tích bằng tiếng Việt (khoảng 200-250 từ):\n"
            "1. Nhận xét thị trường hôm nay ảnh hưởng thế nào đến kế hoạch đầu tư\n"
            "2. Đánh giá mức DCA cho từng kế hoạch (hợp lý / cần điều chỉnh)\n"
            "3. 2-3 hành động cụ thể khuyến nghị cho tháng này\n"
            "4. Cảnh báo rủi ro nếu có\n\n"
            "Dùng bullet points, ngắn gọn, dễ hiểu."
        )

        try:
            ai_resp      = await asyncio.to_thread(llm.invoke, [{"role": "user", "content": prompt}])
            expert_advice = ai_resp.content
        except Exception as e:
            expert_advice = f"Không thể tải lời khuyên AI lúc này ({e}). Vui lòng thử lại sau."

        html = _build_report_html(now, vn_data, gold, plan_summaries, expert_advice, annual_rate)
        return HTMLResponse(html)

    except Exception as e:
        return HTMLResponse(
            f"<html><body style='font-family:sans-serif;padding:20px;'>"
            f"<h2>Lỗi tải báo cáo</h2><pre>{e}</pre></body></html>",
            status_code=500,
        )


app.add_route("/", ui_handler, methods=["GET"])

# ─── Memory Configuration ─────────────────────────────────────────────────────

MEMORY_ID = os.environ.get("MEMORY_ID", "")
if not MEMORY_ID:
    raise ValueError("MEMORY_ID environment variable is required for memory-enabled agents")

MEMORY_STRATEGY_ID = os.environ.get("MEMORY_STRATEGY_ID", "default")

checkpointer  = AgentBaseMemoryEvents(memory_id=MEMORY_ID)
memory_client = MemoryClient()

# ─── LLM Configuration ────────────────────────────────────────────────────────

LLM_MODEL    = os.environ.get("LLM_MODEL", "")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "")
LLM_API_KEY  = os.environ.get("LLM_API_KEY", "")
if not LLM_MODEL or not LLM_BASE_URL or not LLM_API_KEY:
    raise ValueError(
        "LLM_MODEL, LLM_BASE_URL, and LLM_API_KEY environment variables are required."
    )

llm = ChatOpenAI(
    model=LLM_MODEL,
    base_url=LLM_BASE_URL,
    api_key=LLM_API_KEY,
)


# ─── Long-Term Memory Tools ───────────────────────────────────────────────────

def _get_actor_id() -> str:
    config = get_config()
    return config["configurable"].get("actor_id", "default")


def _build_namespace(actor_id: str) -> str:
    return f"/strategies/{MEMORY_STRATEGY_ID}/actors/{actor_id}"


@tool
def remember(fact: str) -> str:
    """Store a fact in long-term memory for later retrieval.

    Args:
        fact: The fact or information to remember.
    """
    namespace = _build_namespace(_get_actor_id())
    memory_client.insert_memory_records_directly(
        id=MEMORY_ID,
        namespace=namespace,
        request=[fact],
    )
    return f"Remembered: {fact}"


@tool
def recall(query: str) -> str:
    """Search long-term memory for facts relevant to a query.

    Args:
        query: Natural language search query.
    """
    namespace = _build_namespace(_get_actor_id())
    results = memory_client.search_memory_records(
        id=MEMORY_ID,
        namespace=namespace,
        request=MemoryRecordSearchRequest(query=query, limit=10),
    )
    if not results:
        return "No relevant memories found."
    return "\n".join(f"- {r.memory} (score: {r.score:.2f})" for r in results)


# ─── LangChain Agent ──────────────────────────────────────────────────────────

agent = create_agent(
    llm,
    tools=[remember, recall],
    system_prompt=(
        "You are a helpful financial assistant with long-term memory. "
        "Use 'remember' to store important facts about the user. "
        "Use 'recall' to search for previously stored facts."
    ),
    checkpointer=checkpointer,
)


@app.entrypoint
def handler(payload: dict, context: RequestContext) -> dict:
    if not context.user_id or not context.session_id:
        return {
            "status": "error",
            "error": "Missing required headers: X-GreenNode-AgentBase-User-Id and X-GreenNode-AgentBase-Session-Id.",
        }

    message = payload.get("message", "Hello")
    config  = {
        "configurable": {
            "thread_id": context.session_id,
            "actor_id":  context.user_id,
        }
    }

    result     = agent.invoke({"messages": [{"role": "user", "content": message}]}, config=config)
    ai_message = result["messages"][-1]
    return {
        "status":    "success",
        "response":  ai_message.content,
        "timestamp": datetime.now().isoformat(),
    }


@app.ping
def health_check() -> PingStatus:
    return PingStatus.HEALTHY


if __name__ == "__main__":
    app.run(port=8080, host="0.0.0.0")
