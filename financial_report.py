#!/usr/bin/env python3
"""
Báo cáo tài chính buổi sáng - VN Market Daily Brief v4
Nguồn: cafef.vn, vietstock.vn, 24h.com.vn, cafebiz.vn, sjc.com.vn, pnj.com.vn
"""

import json, smtplib, os, sys, re, math, html as html_mod, time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime
import urllib.request
import urllib.error

# ─── Config ───────────────────────────────────────────────────────────────────

_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH      = os.path.join(_DIR, "email_config.json")
PLAN_CONFIG_PATH = os.path.join(_DIR, "plan_config.json")

def load_config():
    if not os.path.exists(CONFIG_PATH):
        print(f"[LỖI] Không tìm thấy file config: {CONFIG_PATH}")
        sys.exit(1)
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)

# ─── Plan config (đọc từ plan_config.json) ────────────────────────────────────

_DEFAULT_PLANS = {
    "monthly_income_vnd": 0,
    "annual_return_pct": 10,
    "plans": [
        {"id":"edu_fund","name":"Quỹ Học Vấn","icon":"🎓","type":"savings",
         "target_vnd":4200000000,"years":18,"dca_frequency":"monthly",
         "current_value_vnd":0,"enabled":True,"notes":"Tích lũy cho con học đại học"},
        {"id":"house","name":"Mua Nhà","icon":"🏠","type":"purchase",
         "target_vnd":20000000000,"years":10,"down_payment_pct":30,
         "loan_rate_pct":9,"loan_years":20,"dca_frequency":"monthly",
         "current_value_vnd":0,"enabled":True,"notes":"Nhà mục tiêu"},
        {"id":"car","name":"Mua Xe","icon":"🚗","type":"purchase",
         "target_vnd":4000000000,"years":5,"down_payment_pct":30,
         "loan_rate_pct":9,"loan_years":5,"dca_frequency":"monthly",
         "current_value_vnd":0,"enabled":True,"notes":"SUV hạng sang"},
    ]
}

def load_plans():
    if os.path.exists(PLAN_CONFIG_PATH):
        with open(PLAN_CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        # Fill in missing optional fields with defaults
        for p in cfg.get("plans", []):
            p.setdefault("dca_frequency", "monthly")
            p.setdefault("current_value_vnd", 0)
            p.setdefault("enabled", True)
            p.setdefault("notes", "")
            p.setdefault("icon", "📌")
        return cfg
    return _DEFAULT_PLANS

def calc_dca(plan, annual_rate=None):
    """Tính DCA cần thiết mỗi kỳ (tuần/tháng/quý)."""
    if annual_rate is None:
        annual_rate = 0.10
    freq_map = {"weekly": 52, "monthly": 12, "quarterly": 4}
    ppy = freq_map.get(plan.get("dca_frequency", "monthly"), 12)
    r   = annual_rate / ppy
    n   = plan["years"] * ppy

    if plan.get("type") == "purchase":
        target = plan["target_vnd"] * plan.get("down_payment_pct", 30) / 100
    else:
        target = plan["target_vnd"]

    current  = plan.get("current_value_vnd", 0)
    fv_cur   = current * ((1 + r) ** n)
    fv_need  = max(0, target - fv_cur)

    if fv_need <= 0 or r == 0:
        return 0.0, 0.0   # (per-period, monthly)
    pmt     = fv_need * r / ((1 + r) ** n - 1)
    # Convert to monthly equivalent
    monthly = pmt * ppy / 12
    return pmt, monthly

def calc_loan_install(plan):
    """Khoản trả nợ hàng tháng sau khi mua (chỉ cho type=purchase)."""
    if plan.get("type") != "purchase":
        return 0.0
    loan_amt = plan["target_vnd"] * (1 - plan.get("down_payment_pct", 30) / 100)
    r        = plan.get("loan_rate_pct", 9) / 100 / 12
    n        = plan.get("loan_years", 20) * 12
    return loan_amt * r / (1 - (1 + r) ** (-n))

def estimate_fv(plan, annual_rate=None):
    """Ước tính tổng tích lũy sau N năm."""
    if annual_rate is None:
        annual_rate = 0.10
    r   = annual_rate / 12
    n   = plan["years"] * 12
    _, monthly = calc_dca(plan, annual_rate)
    fv_pmt = monthly * ((1 + r) ** n - 1) / r if r > 0 else monthly * n
    fv_cur = plan.get("current_value_vnd", 0) * (1 + r) ** n
    return fv_pmt + fv_cur

def fmt_vnd(n):
    if n >= 1e9:  return f"{n/1e9:.1f}".rstrip('0').rstrip('.') + " tỷ ₫"
    if n >= 1e6:  return f"{round(n/1e6):,} triệu ₫"
    return f"{round(n):,} ₫"

def fmt_vnd_short(n):
    if n >= 1e9: return f"{n/1e9:.1f}".rstrip('0').rstrip('.')+" tỷ"
    if n >= 1e6: return f"{round(n/1e6):,} tr"
    return f"{round(n):,}"

# ─── HTTP ─────────────────────────────────────────────────────────────────────

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
}

def fetch(url, timeout=15, retries=3, backoff=1.0):
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                for enc in ("utf-8", "utf-8-sig", "windows-1252"):
                    try:
                        return raw.decode(enc)
                    except UnicodeDecodeError:
                        continue
                return raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            # 4xx (except 429 Too Many Requests) → no point retrying
            if e.code != 429:
                print(f"[WARN] {url}: HTTP {e.code} — skipping")
                return ""
            wait = backoff * (2 ** attempt)
            print(f"[WARN] {url}: HTTP 429 — retry {attempt+1}/{retries} in {wait:.1f}s")
        except Exception as e:
            if attempt < retries:
                wait = backoff * (2 ** attempt)
                print(f"[WARN] {url}: {e} — retry {attempt+1}/{retries} in {wait:.1f}s")
            else:
                print(f"[WARN] {url}: {e} — all retries exhausted")
                return ""
        time.sleep(backoff * (2 ** attempt))
    return ""

def strip_tags(html):
    text = re.sub(r'<[^>]+>', ' ', html)
    for ent, rep in [('&nbsp;',' '),('&amp;','&'),('&lt;','<'),('&gt;','>'),('&#8203;',''),('&ndash;','–')]:
        text = text.replace(ent, rep)
    return re.sub(r'\s+', ' ', text).strip()

# ─── VN-Index ─────────────────────────────────────────────────────────────────

def get_vn_index():
    html = fetch("https://cafef.vn/thi-truong-chung-khoan.chn")
    data = {}
    m = re.search(r'VN-?Index.*?(\d[\d,\.]{3,})', html, re.I | re.DOTALL)
    if m: data["vnindex"] = m.group(1).strip()
    m = re.search(r'class=["\'][^"\']*(?:change|tang|giam)[^"\']*["\'][^>]*>([\+\-]?[\d,\.]+)', html, re.I)
    if m: data["change"] = m.group(1)
    return data

# ─── Top CP tăng/giảm mạnh ────────────────────────────────────────────────────

def get_top_movers():
    """Lấy top tăng/giảm giá từ CafeF API (e.cafef.vn/topprice.ashx)."""
    raw = fetch("https://e.cafef.vn/topprice.ashx")
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    result = []
    for item in data.get("upList", [])[:5]:
        result.append({
            "ticker":    item.get("Symbol", ""),
            "price":     item.get("SymbolPrice", ""),
            "change":    item.get("SymbolChange", ""),
            "pct":       item.get("SymbolPercent", ""),
            "direction": "up",
            "volume":    f'{item.get("Volume", 0):,}',
        })
    for item in data.get("downList", [])[:5]:
        result.append({
            "ticker":    item.get("Symbol", ""),
            "price":     item.get("SymbolPrice", ""),
            "change":    item.get("SymbolChange", ""),
            "pct":       item.get("SymbolPercent", ""),
            "direction": "down",
            "volume":    f'{item.get("Volume", 0):,}',
        })
    return result

# ─── Giá vàng ─────────────────────────────────────────────────────────────────

def get_gold_prices():
    """Thu thập giá vàng từ DOJI, PNJ và gold-api.com cho XAU/USD."""
    gold = {
        "sjc_mien":   {"buy": "N/A", "sell": "N/A", "label": "Vàng miếng SJC"},
        "sjc_nhan":   {"buy": "N/A", "sell": "N/A", "label": "Vàng nhẫn SJC 9999"},
        "doji_24k":   {"buy": "N/A", "sell": "N/A", "label": "Vàng 24K (DOJI)"},
        "pnj_nhan":   {"buy": "N/A", "sell": "N/A", "label": "Vàng nhẫn PNJ 9999"},
        "xau_usd":    {"price": "N/A", "change": "",  "label": "Vàng thế giới (XAU/USD)"},
    }

    # 1. XAU/USD từ gold-api.com (public, không cần key)
    raw_xau = fetch("https://api.gold-api.com/price/XAU")
    if raw_xau:
        try:
            xau_data = json.loads(raw_xau)
            price = xau_data.get("price", 0)
            if price:
                gold["xau_usd"]["price"] = f"{price:,.1f}"
        except Exception:
            pass

    # 2. DOJI 24K
    html_dj = fetch("https://giavang.doji.vn/")
    if html_dj:
        rows = re.findall(r'<tr[^>]*>(.*?)</tr>', html_dj, re.DOTALL | re.I)
        for row in rows:
            cells = [strip_tags(c) for c in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', row, re.DOTALL | re.I)]
            if len(cells) >= 3:
                name = cells[0].lower()
                if '24k' in name or '9999' in name or 'vàng hạt' in name:
                    nums = [re.sub(r'[^\d,\.]', '', c) for c in cells[1:] if re.sub(r'[^\d]','',c)]
                    if len(nums) >= 2:
                        gold["doji_24k"]["buy"]  = nums[0]
                        gold["doji_24k"]["sell"] = nums[1]
                        break

    # 3. PNJ nhẫn
    html_pnj = fetch("https://www.pnj.com.vn/blog/gia-vang/")
    if html_pnj:
        rows = re.findall(r'<tr[^>]*>(.*?)</tr>', html_pnj, re.DOTALL | re.I)
        for row in rows:
            cells = [strip_tags(c) for c in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', row, re.DOTALL | re.I)]
            if len(cells) >= 3:
                name = cells[0].lower()
                if 'nhẫn' in name or '9999' in name or 'nhan' in name:
                    nums = [re.sub(r'[^\d,\.]', '', c) for c in cells[1:] if re.sub(r'[^\d]','',c)]
                    if len(nums) >= 2:
                        gold["pnj_nhan"]["buy"]  = nums[0]
                        gold["pnj_nhan"]["sell"] = nums[1]
                        break

    # 4. SJC từ cafef gold page (fallback)
    html_cf = fetch("https://cafef.vn/du-lieu/gia-vang-hom-nay/trong-nuoc.chn")
    if html_cf:
        # Tìm giá SJC trong text
        m = re.search(r'SJC[^<]{0,80}(\d{2,3}[,\.]\d{3})[^<]{0,30}(\d{2,3}[,\.]\d{3})', html_cf, re.I)
        if m:
            gold["sjc_mien"]["buy"]  = m.group(1)
            gold["sjc_mien"]["sell"] = m.group(2)

    return gold

# ─── Phân tích chuyên gia ─────────────────────────────────────────────────────

def get_expert_analysis():
    articles = []
    # URL mới của CafeF cho báo cáo phân tích
    html = fetch("https://cafef.vn/du-lieu/phan-tich-bao-cao/cap-nhat-doanh-nghiep-khuyen-nghi.chn")
    for link, title in re.findall(
            r'href=["\']([^"\']+/du-lieu/report/[^"\']+)["\'][^>]*>([^<]{20,200})<', html, re.I):
        title = html_mod.unescape(strip_tags(title)).strip()
        if len(title) > 20 and title not in {a["title"] for a in articles}:
            articles.append({"title": title,
                              "url": link if link.startswith("http") else "https://cafef.vn"+link,
                              "source": "CafeF"})
        if len(articles) >= 5: break

    if len(articles) < 6:
        html2 = fetch("https://vietstock.vn/nhan-dinh-thi-truong.htm")
        for link, title in re.findall(
                r'<a[^>]+href=["\']([^"\']*vietstock[^"\']*)["\'][^>]*title=["\']([^"\']{30,200})["\']', html2, re.I):
            if title.strip() not in {a["title"] for a in articles}:
                articles.append({"title": title.strip(), "url": link, "source": "Vietstock"})
            if len(articles) >= 7: break
    return articles[:7]

# ─── Tin tức ──────────────────────────────────────────────────────────────────

def get_news_cafef():
    html = fetch("https://cafef.vn/")
    news, seen = [], set()
    for url, title in re.findall(
            r'<a[^>]+href=["\']([^"\']*cafef\.vn[^"\']*\.chn[^"\']*)["\'][^>]*>([^<]{20,120})</a>', html, re.I):
        title = strip_tags(title).strip()
        if len(title) > 20 and title not in seen and not title.startswith("http"):
            seen.add(title)
            news.append({"title": title, "url": url if url.startswith("http") else "https://cafef.vn"+url})
        if len(news) >= 8: break
    return news

def get_geopolitical_news():
    kw = ['chiến','thương mại','fed','lãi suất','trung quốc','mỹ','nga','dầu','vàng','tỷ giá','usd','opec']
    all_news = []
    for url in ["https://cafebiz.vn/", "https://www.24h.com.vn/tai-chinh-chung-khoan-c87.html"]:
        html = fetch(url)
        for link, title in re.findall(
                r'<a[^>]+href=["\']([^"\']+)["\'][^>]*title=["\']([^"\']{20,150})["\']', html, re.I):
            all_news.append({"title": title.strip(), "url": link})
        for link, title in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>([^<]{20,120})</a>', html, re.I):
            all_news.append({"title": strip_tags(title).strip(), "url": link})
    geo, seen = [], set()
    for item in all_news:
        if any(k in item["title"].lower() for k in kw) and item["title"] not in seen:
            seen.add(item["title"]); geo.append(item)
        if len(geo) >= 8: break
    return geo

def get_funds_vietstock():
    html = fetch("https://vietstock.vn/quy-dau-tu.htm")
    funds, seen = [], set()
    for link, name in re.findall(r'<a[^>]+href=["\']([^"\']*quy[^"\']*)["\'][^>]*>([^<]{5,80})</a>', html, re.I):
        name = strip_tags(name).strip()
        if len(name) > 5 and name not in seen and re.search(r'[Qq]u[ỹy]|VF|DCDS|VESAF|SSI|TCBF|MB', name):
            seen.add(name)
            funds.append({"name": name, "url": link if link.startswith("http") else "https://vietstock.vn"+link})
        if len(funds) >= 6: break
    if len(funds) < 3:
        funds = [
            {"name": "DCDS – Dragon Capital Dividend",      "url": "https://vietstock.vn/quy-dau-tu.htm"},
            {"name": "VESAF – VinaCapital Equity",          "url": "https://vietstock.vn/quy-dau-tu.htm"},
            {"name": "VFM VN30 ETF",                        "url": "https://vietstock.vn/quy-dau-tu.htm"},
            {"name": "SSISCA – SSI Secure Capital",         "url": "https://vietstock.vn/quy-dau-tu.htm"},
            {"name": "TCBF – Techcombank Bond Fund",        "url": "https://vietstock.vn/quy-dau-tu.htm"},
            {"name": "MBBOND – MB Bond Fund",               "url": "https://vietstock.vn/quy-dau-tu.htm"},
        ]
    return funds

# ─── Dynamic plan tab builder ────────────────────────────────────────────────

def build_education_fund_plan():
    phases = [
        {
            "label": "Giai đoạn 1 – Tăng trưởng mạnh",
            "years": "Năm 1–6", "horizon": "12–18 năm còn lại",
            "strategy": "Tối đa hoá tăng trưởng vốn, chấp nhận biến động cao",
            "color": "#2b6cb0",
            "allocation": [
                ("Quỹ cổ phiếu tăng trưởng (VESAF, DCDS, VFM VN30 ETF)", 50),
                ("Cổ phiếu đầu ngành VN (VCB, FPT, VHM, HPG, MWG…)",      30),
                ("Quỹ/ETF cổ phiếu toàn cầu (nếu có tài khoản)",           10),
                ("Trái phiếu ngắn hạn / quỹ trái phiếu (TCBF, MBBOND)",   10),
            ],
            "dca":      "Đầu tư cố định mỗi tháng; tăng 10% mỗi năm theo thu nhập",
            "monthly":  "5–10 triệu / tháng",
            "rebalance":"Mỗi 6 tháng",
            "tip":      "Tận dụng thị trường giảm để DCA thêm; không rút vốn.",
        },
        {
            "label": "Giai đoạn 2 – Cân bằng",
            "years": "Năm 7–12", "horizon": "6–11 năm còn lại",
            "strategy": "Bảo toàn lợi nhuận đã tích lũy, giảm dần rủi ro",
            "color": "#2f855a",
            "allocation": [
                ("Quỹ cân bằng (SSISCA, DCDS)",                        35),
                ("Cổ phiếu blue-chip cổ tức (VCB, CTG, BID, REE)",    25),
                ("Trái phiếu DN / Chính phủ kỳ hạn 3–5 năm",          30),
                ("Tiền gửi có kỳ hạn 12 tháng",                        10),
            ],
            "dca":      "Tiếp tục DCA; chuyển dần lợi nhuận cổ phiếu sang trái phiếu",
            "monthly":  "Duy trì mức cũ; phần lợi nhuận chốt chuyển sang TP",
            "rebalance":"Mỗi quý",
            "tip":      "Năm thứ 10: chốt 20–25% cổ phiếu, chuyển sang TP trung hạn.",
        },
        {
            "label": "Giai đoạn 3 – Bảo toàn vốn",
            "years": "Năm 13–18", "horizon": "0–5 năm còn lại",
            "strategy": "Ưu tiên bảo toàn vốn, thanh khoản cao, sẵn sàng chi dùng",
            "color": "#c05621",
            "allocation": [
                ("Trái phiếu chính phủ / quỹ trái phiếu an toàn",  50),
                ("Tiền gửi có kỳ hạn 6–12 tháng",                   30),
                ("Quỹ tiền tệ / tiết kiệm linh hoạt",               15),
                ("Cổ phiếu blue-chip cổ tức thấp rủi ro",            5),
            ],
            "dca":      "Ngừng đầu tư mới vào cổ phiếu; chỉ tái đầu tư cổ tức vào TP",
            "monthly":  "Chuyển toàn bộ tích lũy mới vào tiền gửi và quỹ TP",
            "rebalance":"Hàng tháng kiểm tra thanh khoản",
            "tip":      "Năm 17–18: chuyển 100% về tiền gửi và tiền mặt; sẵn sàng chi học phí.",
        },
    ]
    monthly, rate = 7_000_000, 0.10/12
    milestones, fv = [], 0
    for m in range(1, 217):
        fv = fv*(1+rate)+monthly
        if m % 24 == 0 or m == 216:
            milestones.append((m//12, round(fv/1_000_000)))
    return phases, milestones

# ─── Kế hoạch Mua Nhà & Xe ────────────────────────────────────────────────────

def build_house_car_plan():
    """
    Kế hoạch tích lũy mua nhà 20 tỷ / 10 năm và xe 4 tỷ / 5 năm.
    Bao gồm: phân bổ tài sản, DCA, đánh giá rủi ro dòng tiền.
    """

    # ── Xe 4 tỷ / 5 năm ──────────────────────────────────────────────────────
    car_target = 4_000_000_000          # 4 tỷ
    car_years  = 5
    car_down_pct = 0.30                 # trả trước 30% = 1.2 tỷ
    car_down = car_target * car_down_pct
    car_loan = car_target - car_down

    # Tích lũy 1.2 tỷ trong 5 năm (lãi kép ~8%/năm tiền gửi/TP ngắn hạn)
    car_rate   = 0.08/12
    car_months = car_years * 12
    # FV = PMT * [(1+r)^n - 1] / r  →  PMT = FV * r / [(1+r)^n - 1]
    car_pmt = car_down * car_rate / ((1+car_rate)**car_months - 1)

    # Loan installment (lãi vay mua xe ~9%/năm, 5 năm)
    loan_rate = 0.09/12
    car_installment = car_loan * loan_rate / (1 - (1+loan_rate)**(-car_months))

    car_milestones = []
    fv = 0
    for m in range(1, car_months+1):
        fv = fv*(1+car_rate)+car_pmt
        if m % 12 == 0:
            car_milestones.append((m//12, round(fv/1_000_000)))

    car_models = [
        {"model": "Toyota Land Cruiser 300",
         "price": "~4,0–4,5 tỷ",
         "pros":  "Bền bỉ, giữ giá tốt, địa hình mọi loại đường",
         "cons":  "Tiêu hao nhiên liệu cao (~14L/100km), kích thước lớn"},
        {"model": "Lexus RX 350 / RX 500h",
         "price": "~3,8–4,3 tỷ",
         "pros":  "Sang trọng, tiết kiệm (hybrid), chi phí bảo dưỡng thấp hơn BMW/MB",
         "cons":  "Ít off-road, phiên bản hybrid cần chú ý acquy lâu dài"},
        {"model": "BMW X5 xDrive40i",
         "price": "~3,9–4,5 tỷ",
         "pros":  "Lái thể thao, nội thất công nghệ cao, tăng tốc ấn tượng",
         "cons":  "Chi phí bảo dưỡng cao, mất giá nhanh hơn Toyota/Lexus"},
        {"model": "Mercedes-Benz GLE 450 4MATIC",
         "price": "~4,0–4,6 tỷ",
         "pros":  "Đẳng cấp, thoải mái hàng ghế sau, dàn âm thanh Burmester",
         "cons":  "Giá phụ tùng đắt, chi phí maintain ~30–50 tr/năm"},
        {"model": "Volvo XC90 B6 AWD",
         "price": "~3,5–4,0 tỷ",
         "pros":  "An toàn nhất phân khúc, vận hành êm ái, thân thiện môi trường",
         "cons":  "Ít đại lý tại VN, phụ tùng phải đặt hàng"},
        {"model": "Porsche Cayenne (base)",
         "price": "~4,0–4,5 tỷ",
         "pros":  "Hiệu năng vượt trội, thương hiệu danh giá, giữ giá tốt",
         "cons":  "Tốn xăng, chi phí dịch vụ rất cao"},
    ]

    # ── Nhà 20 tỷ / 10 năm ───────────────────────────────────────────────────
    house_target   = 20_000_000_000     # 20 tỷ
    house_years    = 10
    house_down_pct = 0.30               # trả trước 30% = 6 tỷ
    house_down     = house_target * house_down_pct
    house_loan     = house_target - house_down

    # Tích lũy 6 tỷ trong 10 năm – danh mục đa dạng ~10%/năm
    h_rate   = 0.10/12
    h_months = house_years * 12
    house_pmt = house_down * h_rate / ((1+h_rate)**h_months - 1)

    # Vay ngân hàng 14 tỷ, lãi suất ~9%/năm, kỳ hạn 20 năm
    hl_rate   = 0.09/12
    hl_months = 20*12
    house_installment = house_loan * hl_rate / (1 - (1+hl_rate)**(-hl_months))

    house_milestones = []
    fv = 0
    for m in range(1, h_months+1):
        fv = fv*(1+h_rate)+house_pmt
        if m % 12 == 0:
            house_milestones.append((m//12, round(fv/1_000_000)))

    house_strategy = [
        ("Quỹ tăng trưởng (VESAF, DCDS, VN30 ETF)",             "Năm 1–6",  45),
        ("Cổ phiếu blue-chip cổ tức (VCB, FPT, VHM…)",          "Năm 1–6",  30),
        ("Trái phiếu DN / Chính phủ trung hạn",                  "Năm 1–10", 15),
        ("Tiền gửi kỳ hạn 12 tháng (dự phòng linh hoạt)",       "Năm 1–10", 10),
    ]

    # Năm 7–10: chuyển dần cổ phiếu → trái phiếu / tiền gửi
    house_strategy_late = [
        ("Trái phiếu chính phủ / quỹ TP an toàn",   "Năm 7–10", 50),
        ("Tiền gửi kỳ hạn 6–12 tháng",               "Năm 7–10", 35),
        ("Quỹ tiền tệ linh hoạt",                     "Năm 7–10", 15),
    ]

    # ── Rủi ro dòng tiền ─────────────────────────────────────────────────────
    risks = [
        {
            "level": "🔴 Cao",
            "name": "Lãi suất tăng mạnh",
            "impact": "Lãi vay ngân hàng tăng 1–2% → khoản trả hàng tháng tăng 2–4 triệu.",
            "mitigation": "Chọn gói lãi suất cố định 3–5 năm đầu; giữ quỹ khẩn cấp 6 tháng sinh hoạt phí.",
        },
        {
            "level": "🔴 Cao",
            "name": "Thu nhập gián đoạn (mất việc / bệnh tật)",
            "impact": "Không đủ trả nợ → nguy cơ phát mãi tài sản, phá kế hoạch đầu tư.",
            "mitigation": "Mua bảo hiểm nhân thọ + bảo hiểm thu nhập; duy trì quỹ khẩn cấp ≥ 6 tháng.",
        },
        {
            "level": "🟡 Trung bình",
            "name": "Thị trường chứng khoán giảm sâu",
            "impact": "Danh mục tích lũy mất 30–40% giá trị → hụt vốn trả trước.",
            "mitigation": "Giảm tỷ trọng cổ phiếu xuống <20% trước 2 năm thanh toán; chuyển sang TP/tiền gửi.",
        },
        {
            "level": "🟡 Trung bình",
            "name": "Lạm phát & giá BĐS tăng vượt kế hoạch",
            "impact": "Nhà mục tiêu 20 tỷ có thể lên 24–26 tỷ sau 10 năm nếu lạm phát 3–4%/năm.",
            "mitigation": "Đặt mục tiêu tích lũy dư 20–25% so với giá hiện tại; review hàng năm.",
        },
        {
            "level": "🟡 Trung bình",
            "name": "Chi phí nuôi xe vượt kế hoạch",
            "impact": "Xăng, bảo hiểm, bảo dưỡng, đỗ xe: ~5–8 triệu/tháng → ~90 triệu/năm.",
            "mitigation": "Tính đủ TCO (Total Cost of Ownership); ưu tiên xe hybrid để tiết kiệm nhiên liệu.",
        },
        {
            "level": "🟢 Thấp",
            "name": "Tỷ giá USD/VND biến động",
            "impact": "Ảnh hưởng nếu đầu tư ETF nước ngoài hoặc xe nhập khẩu tăng giá.",
            "mitigation": "Giữ phần lớn danh mục bằng VND; hạn chế tỷ trọng ngoại tệ <15%.",
        },
    ]

    return {
        "car": {
            "target": car_target, "years": car_years,
            "down": car_down, "down_pct": car_down_pct*100,
            "loan": car_loan,
            "monthly_save": round(car_pmt/1_000_000, 1),
            "monthly_install": round(car_installment/1_000_000, 1),
            "milestones": car_milestones,
            "models": car_models,
        },
        "house": {
            "target": house_target, "years": house_years,
            "down": house_down, "down_pct": house_down_pct*100,
            "loan": house_loan,
            "monthly_save": round(house_pmt/1_000_000, 1),
            "monthly_install": round(house_installment/1_000_000, 1),
            "milestones": house_milestones,
            "strategy_early": house_strategy,
            "strategy_late": house_strategy_late,
        },
        "risks": risks,
    }

# ─── HTML helpers ─────────────────────────────────────────────────────────────


# ─── HTML micro-helpers ───────────────────────────────────────────────────────

def _bar(pct, color, width_factor=2):
    w = min(pct * width_factor, 130)
    return (f'<span style="display:inline-block;width:{w}px;height:7px;'
            f'background:{color};border-radius:3px;vertical-align:middle;margin-right:5px;"></span>')

def fund_rows(items):
    rows = ""
    for f in items:
        rows += (f'<tr style="border-bottom:1px solid #f0f0f0;">'
                 f'<td style="padding:7px 6px;font-size:13px;">'
                 f'<a href="{f["url"]}" style="color:#1a56db;text-decoration:none;">{f["name"]}</a>'
                 f'</td></tr>')
    return rows

def _news_rows(items):
    if not items:
        return "<tr><td style='padding:8px;color:#999;font-size:12px;'>Đang cập nhật…</td></tr>"
    return "".join(
        f'<tr><td style="padding:7px 4px;border-bottom:1px solid #f0f0f0;">'
        f'<a href="{i["url"]}" style="color:#1a56db;text-decoration:none;font-size:13px;">'
        f'{i["title"]}</a></td></tr>'
        for i in items)

def _expert_rows(items):
    if not items:
        return "<tr><td style='padding:8px;color:#999;font-size:12px;'>Đang cập nhật…</td></tr>"
    rows = ""
    for i in items:
        badge = (f'<span style="font-size:10px;background:#e2e8f0;color:#4a5568;'
                 f'padding:1px 5px;border-radius:10px;margin-left:6px;">{i["source"]}</span>')
        rows += (f'<tr><td style="padding:7px 4px;border-bottom:1px solid #f0f0f0;">'
                 f'<a href="{i["url"]}" style="color:#553c9a;text-decoration:none;font-size:13px;">'
                 f'{i["title"]}</a>{badge}</td></tr>')
    return rows

# ─── Tab 1: Thị trường (market + gold + news) ────────────────────────────────

def _tab_market(top_stocks, geo_news, cafef_news, funds, vn_data, expert_articles, gold):

    def vol_stock_rows(items):
        if not items:
            return "<tr><td colspan='5' style='padding:8px;color:#999;font-size:12px;'>Đang cập nhật…</td></tr>"
        rows = ""
        up_done = False
        for idx, s in enumerate(items, 1):
            direction = s.get("direction", "up")
            color = "#38a169" if direction == "up" else "#e53e3e"
            arrow = "▲" if direction == "up" else "▼"
            # Thêm header phân cách
            if not up_done and direction == "down":
                rows += (f'<tr style="background:#fff5f5;">'
                         f'<td colspan="5" style="padding:5px 8px;font-size:11px;font-weight:700;color:#e53e3e;">▼ Top giảm giá</td></tr>')
                up_done = True
            elif idx == 1:
                rows += (f'<tr style="background:#f0fff4;">'
                         f'<td colspan="5" style="padding:5px 8px;font-size:11px;font-weight:700;color:#38a169;">▲ Top tăng giá</td></tr>')
            rows += (f'<tr style="border-bottom:1px solid #f0f0f0;">'
                     f'<td style="padding:7px 5px;font-size:11px;color:#718096;">{idx}</td>'
                     f'<td style="padding:7px 5px;font-weight:700;font-size:13px;">{s["ticker"]}</td>'
                     f'<td style="padding:7px 5px;font-size:13px;">{s["price"]}</td>'
                     f'<td style="padding:7px 5px;color:{color};font-size:13px;">{arrow} {s.get("pct","")}%</td>'
                     f'<td style="padding:7px 5px;font-size:12px;color:#4a5568;">{s.get("volume","")}</td>'
                     f'</tr>')
        return rows

    def gold_rows(g):
        items = [
            ("🌍", g["xau_usd"]["label"],  f'{g["xau_usd"]["price"]} USD/oz', ""),
            ("🇻🇳", g["sjc_mien"]["label"], g["sjc_mien"]["buy"],  g["sjc_mien"]["sell"]),
            ("🇻🇳", g["sjc_nhan"]["label"], g["sjc_nhan"]["buy"],  g["sjc_nhan"]["sell"]),
            ("💛",  g["doji_24k"]["label"],  g["doji_24k"]["buy"],  g["doji_24k"]["sell"]),
            ("💍",  g["pnj_nhan"]["label"],  g["pnj_nhan"]["buy"],  g["pnj_nhan"]["sell"]),
        ]
        rows = ""
        for icon, label, buy, sell in items:
            sell_td = f'<td style="padding:7px 8px;font-size:13px;color:#e53e3e;font-weight:600;">{sell}</td>' if sell else ''
            rows += (f'<tr style="border-bottom:1px solid #fef3c7;">'
                     f'<td style="padding:7px 8px;font-size:12px;">{icon} {label}</td>'
                     f'<td style="padding:7px 8px;font-size:13px;color:#38a169;font-weight:600;">{buy}</td>'
                     f'{sell_td}</tr>')
        return rows

    return f"""
    <h2 style="margin:0 0 12px;font-size:15px;color:#1a365d;border-left:4px solid #e53e3e;padding-left:10px;">
      🌍 Biến động địa chính trị & kinh tế vĩ mô</h2>
    <table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:28px;">{_news_rows(geo_news)}</table>

    <h2 style="margin:0 0 4px;font-size:15px;color:#1a365d;border-left:4px solid #f6ad55;padding-left:10px;">
      📊 Top cổ phiếu tăng/giảm mạnh nhất</h2>
    <p style="margin:0 0 10px;font-size:11px;color:#718096;padding-left:14px;">Phiên gần nhất – Nguồn: CafeF</p>
    <table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:28px;">
      <tr style="background:#f7fafc;">
        <th style="padding:7px 5px;text-align:left;font-size:11px;color:#718096;width:24px;">#</th>
        <th style="padding:7px 5px;text-align:left;font-size:11px;color:#718096;">Mã</th>
        <th style="padding:7px 5px;text-align:left;font-size:11px;color:#718096;">Giá</th>
        <th style="padding:7px 5px;text-align:left;font-size:11px;color:#718096;">% Thay đổi</th>
        <th style="padding:7px 5px;text-align:left;font-size:11px;color:#718096;">KLGD</th>
      </tr>
      {vol_stock_rows(top_stocks)}</table>

    <h2 style="margin:0 0 12px;font-size:15px;color:#1a365d;border-left:4px solid #f6e05e;padding-left:10px;">
      🥇 Giá vàng hôm nay</h2>
    <table width="100%" cellpadding="0" cellspacing="0"
           style="margin-bottom:6px;background:#fffff0;border-radius:6px;overflow:hidden;">
      <tr style="background:#fef3c7;">
        <th style="padding:7px 8px;text-align:left;font-size:11px;color:#744210;">Loại vàng</th>
        <th style="padding:7px 8px;text-align:left;font-size:11px;color:#38a169;">Mua vào</th>
        <th style="padding:7px 8px;text-align:left;font-size:11px;color:#e53e3e;">Bán ra</th>
      </tr>
      {gold_rows(gold)}</table>
    <p style="margin:0 0 28px;font-size:10px;color:#a0aec0;">
      Đơn vị: nghìn ₫/chỉ (VN) · USD/oz (TG) · Nguồn: SJC, DOJI, PNJ</p>

    <h2 style="margin:0 0 12px;font-size:15px;color:#1a365d;border-left:4px solid #9f7aea;padding-left:10px;">
      🧠 Phân tích & nhận định chuyên gia</h2>
    <table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:28px;">{_expert_rows(expert_articles)}</table>

    <h2 style="margin:0 0 12px;font-size:15px;color:#1a365d;border-left:4px solid #68d391;padding-left:10px;">
      💼 Quỹ đầu tư đáng cân nhắc</h2>
    <table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:28px;">
      {fund_rows(funds)}</table>

    <h2 style="margin:0 0 12px;font-size:15px;color:#1a365d;border-left:4px solid #76e4f7;padding-left:10px;">
      📰 Tin tức thị trường (CafeF)</h2>
    <table width="100%" cellpadding="0" cellspacing="0">{_news_rows(cafef_news)}</table>"""


# ─── Tab per-plan (dynamic) ───────────────────────────────────────────────────

def build_plan_tab(plan, annual_rate):
    """Sinh HTML cho 1 kế hoạch bất kỳ (savings hoặc purchase)."""
    pmt, monthly = calc_dca(plan, annual_rate)
    freq_label   = {"weekly":"tuần","monthly":"tháng","quarterly":"quý"}.get(
                    plan.get("dca_frequency","monthly"), "tháng")
    is_purchase  = plan.get("type") == "purchase"
    current      = plan.get("current_value_vnd", 0)

    if is_purchase:
        down_pct  = plan.get("down_payment_pct", 30)
        target_dp = plan["target_vnd"] * down_pct / 100
        loan_amt  = plan["target_vnd"] * (1 - down_pct/100)
        install   = calc_loan_install(plan)
    else:
        down_pct  = 0
        target_dp = plan["target_vnd"]
        loan_amt  = 0
        install   = 0

    # Milestones
    r_m = annual_rate / 12
    ms, fv_ms = [], 0.0
    for m in range(1, plan["years"]*12 + 1):
        fv_ms = fv_ms*(1+r_m)+monthly
        if m % 24 == 0 or m == plan["years"]*12:
            ok = "✅" if fv_ms >= target_dp else ""
            ms.append((m//12, round(fv_ms/1_000_000), ok))

    ms_rows = "".join(
        f'<tr style="border-bottom:1px solid #f0f0f0;">'
        f'<td style="padding:5px 8px;font-size:12px;">Năm {yr}</td>'
        f'<td style="padding:5px 8px;font-size:12px;font-weight:600;color:#2b6cb0;">~{val:,} triệu ₫</td>'
        f'<td style="padding:5px 8px;font-size:12px;">{ok}</td></tr>'
        for yr, val, ok in ms)

    # Summary stat cells
    def cell(lbl, val, sub="", col="#1a202c"):
        sub_html = f'<p style="margin:2px 0 0;font-size:10px;color:#a0aec0;">{sub}</p>' if sub else ''
        return (f'<td style="padding:12px 14px;text-align:center;border-right:1px solid #e2e8f0;">'
                f'<p style="margin:0;font-size:10px;color:#718096;text-transform:uppercase;">{lbl}</p>'
                f'<p style="margin:3px 0 0;font-size:17px;font-weight:700;color:{col};">{val}</p>'
                f'{sub_html}</td>')

    cells = [cell("Mục tiêu", fmt_vnd_short(plan["target_vnd"]))]
    if is_purchase:
        cells.append(cell(f"Trả trước ({down_pct:.0f}%)", fmt_vnd_short(target_dp), "", "#2b6cb0"))
    cells.append(cell(f"DCA/{freq_label}", fmt_vnd_short(pmt),
                      f"≈{fmt_vnd_short(monthly)}/tháng" if freq_label != "tháng" else "", "#2f855a"))
    if is_purchase:
        cells.append(cell("Trả nợ/tháng", fmt_vnd_short(install), "sau khi mua", "#c05621"))
    if current > 0:
        cells.append(cell("Vốn hiện có", fmt_vnd_short(current), "giảm DCA", "#553c9a"))
    cells[-1] = cells[-1].replace("border-right:1px solid #e2e8f0;","")

    # Glidepath (chỉ cho savings)
    gp_html = ""
    if not is_purchase:
        y = plan["years"]
        p1 = max(1, round(y*0.35)); p2 = max(p1+1, round(y*0.65))
        phases = [
            (f"Tăng trưởng (Năm 1–{p1})", "#2b6cb0",
             [("Quỹ cổ phiếu tăng trưởng (VESAF, DCDS, VN30 ETF)", 50),
              ("Cổ phiếu đầu ngành (VCB, FPT, VHM…)", 30),
              ("Trái phiếu trung hạn (TCBF, MBBOND)", 10), ("Tiền gửi kỳ hạn", 10)]),
            (f"Cân bằng (Năm {p1+1}–{p2})", "#2f855a",
             [("Quỹ cân bằng (SSISCA, DCDS)", 35), ("Cổ phiếu blue-chip cổ tức", 25),
              ("Trái phiếu DN/Chính phủ", 30), ("Tiền gửi kỳ hạn", 10)]),
            (f"Bảo toàn (Năm {p2+1}–{y})", "#c05621",
             [("Trái phiếu chính phủ an toàn", 50), ("Tiền gửi kỳ hạn 6–12 tháng", 30),
              ("Quỹ tiền tệ linh hoạt", 15), ("Cổ phiếu cổ tức thấp rủi ro", 5)]),
        ]
        for label, col, alloc in phases:
            alloc_rows = "".join(
                f'<tr><td style="padding:4px 0;font-size:12px;color:#4a5568;width:65%;">{a}</td>'
                f'<td style="padding:4px 0;font-size:12px;">'
                f'<span style="display:inline-block;width:{min(p*1.4,110)}px;height:6px;'
                f'background:{col};border-radius:3px;vertical-align:middle;margin-right:4px;"></span>'
                f'<strong>{p}%</strong></td></tr>'
                for a, p in alloc)
            gp_html += (f'<div style="border:1px solid #e2e8f0;border-radius:7px;margin-bottom:10px;overflow:hidden;">'
                        f'<div style="background:{col};padding:7px 12px;">'
                        f'<span style="color:#fff;font-weight:700;font-size:12px;">{label}</span></div>'
                        f'<div style="padding:8px 12px;">'
                        f'<table width="100%" cellpadding="0" cellspacing="0">{alloc_rows}</table>'
                        f'</div></div>')

    # Car models (only for purchase plans with "xe" / "car" in name)
    car_html = ""
    if is_purchase and any(k in plan.get("name","").lower() for k in ["xe","car","ô tô","auto"]):
        models = [
            ("Toyota Land Cruiser 300","~4,0–4,5 tỷ","Bền bỉ, giữ giá tốt","Tốn xăng, kích thước lớn"),
            ("Lexus RX 500h","~3,8–4,3 tỷ","Hybrid, bảo dưỡng tốt","Ít off-road"),
            ("BMW X5 xDrive40i","~3,9–4,5 tỷ","Lái thể thao, CN cao","Chi phí cao, mất giá nhanh"),
            ("Mercedes GLE 450","~4,0–4,6 tỷ","Đẳng cấp, thoải mái","Bảo dưỡng 30–50 tr/năm"),
            ("Volvo XC90 B6","~3,5–4,0 tỷ","An toàn nhất phân khúc","Ít đại lý VN"),
            ("Porsche Cayenne","~4,0–4,5 tỷ","Hiệu năng vượt trội","Dịch vụ rất cao"),
        ]
        car_rows = "".join(
            f'<tr style="border-bottom:1px solid #e2e8f0;vertical-align:top;">'
            f'<td style="padding:7px;font-size:12px;font-weight:700;">{m}</td>'
            f'<td style="padding:7px;font-size:11px;color:#4a5568;">{pr}</td>'
            f'<td style="padding:7px;font-size:11px;color:#276749;">{pro}</td>'
            f'<td style="padding:7px;font-size:11px;color:#c05621;">{con}</td></tr>'
            for m, pr, pro, con in models)
        car_html = (f'<h3 style="margin:16px 0 8px;font-size:13px;">🚘 Gợi ý dòng xe phù hợp</h3>'
                    f'<table width="100%" cellpadding="0" cellspacing="0"'
                    f' style="border:1px solid #e2e8f0;border-radius:7px;overflow:hidden;font-size:12px;">'
                    f'<tr style="background:#edf2f7;">'
                    f'<th style="padding:7px;text-align:left;font-size:11px;">Mẫu xe</th>'
                    f'<th style="padding:7px;text-align:left;font-size:11px;">Giá</th>'
                    f'<th style="padding:7px;text-align:left;font-size:11px;color:#276749;">Ưu</th>'
                    f'<th style="padding:7px;text-align:left;font-size:11px;color:#c05621;">Nhược</th>'
                    f'</tr>{car_rows}</table>')

    # Loan info block
    loan_block = ""
    if is_purchase:
        loan_block = (f'<h3 style="margin:0 0 8px;font-size:13px;color:#276749;">💳 Vay ngân hàng sau khi mua</h3>'
                      f'<div style="background:#f0fff4;border-radius:7px;padding:10px 14px;margin-bottom:16px;">'
                      f'<div style="display:flex;gap:20px;flex-wrap:wrap;">'
                      f'<div><div style="font-size:10px;color:#718096;">Số tiền vay</div>'
                      f'<div style="font-size:15px;font-weight:700;color:#276749;">{fmt_vnd(loan_amt)}</div></div>'
                      f'<div><div style="font-size:10px;color:#718096;">Trả hàng tháng</div>'
                      f'<div style="font-size:15px;font-weight:700;color:#276749;">{fmt_vnd(install)}</div></div>'
                      f'<div><div style="font-size:10px;color:#718096;">Lãi suất</div>'
                      f'<div style="font-size:15px;font-weight:700;color:#276749;">{plan.get("loan_rate_pct",9)}%/năm</div></div>'
                      f'<div><div style="font-size:10px;color:#718096;">Kỳ hạn</div>'
                      f'<div style="font-size:15px;font-weight:700;color:#276749;">{plan.get("loan_years",20)} năm</div></div>'
                      f'</div></div>')

    notes_html = (f'<p style="margin:0 0 14px;font-size:12px;color:#4a5568;background:#f7fafc;'
                  f'padding:8px 12px;border-radius:6px;">📌 {plan["notes"]}</p>'
                  if plan.get("notes") else "")

    return (f'<table width="100%" cellpadding="0" cellspacing="0"'
            f' style="background:#f7fafc;border-radius:8px;overflow:hidden;margin-bottom:14px;">'
            f'<tr>{"".join(cells)}</tr></table>'
            f'{notes_html}'
            + (f'<h3 style="margin:0 0 8px;font-size:13px;color:#1a365d;">🛤️ Chiến lược Glidepath DCA</h3>' if gp_html else '')
            + gp_html
            + car_html
            + f'<h3 style="margin:16px 0 8px;font-size:13px;color:#1a365d;">'
              f'📈 Tích lũy ước tính (~{annual_rate*100:.0f}%/năm · DCA {fmt_vnd_short(monthly)}/{freq_label})</h3>'
              f'<table width="100%" cellpadding="0" cellspacing="0"'
              f' style="background:#fff;border:1px solid #e2e8f0;border-radius:7px;overflow:hidden;margin-bottom:14px;">'
              f'<tr style="background:#ebf8ff;">'
              f'<th style="padding:6px 8px;text-align:left;font-size:11px;color:#2b6cb0;">Năm</th>'
              f'<th style="padding:6px 8px;text-align:left;font-size:11px;color:#2b6cb0;">Tích lũy ước tính</th>'
              f'<th style="padding:6px 8px;text-align:left;font-size:11px;color:#2b6cb0;">Đạt mục tiêu</th>'
              f'</tr>{ms_rows}</table>'
            + loan_block
            + f'<p style="font-size:11px;color:#78350f;background:#fef9c3;'
              f'padding:8px 12px;border-radius:6px;margin:0;">'
              f'⚠️ Cập nhật <strong>Vốn hiện có</strong> trong <strong>plan_manager.html</strong> '
              f'hàng tháng → DCA tự điều chỉnh theo thực tế.</p>')


# ─── Tab: Rủi ro dòng tiền tổng hợp ─────────────────────────────────────────

def build_cashflow_risk_tab(plan_cfg):
    annual_rate = plan_cfg.get("annual_return_pct", 10) / 100
    enabled     = [p for p in plan_cfg.get("plans",[]) if p.get("enabled", True)]
    income      = plan_cfg.get("monthly_income_vnd", 0)
    total_dca   = sum(calc_dca(p, annual_rate)[1] for p in enabled)
    total_debt  = sum(calc_loan_install(p)          for p in enabled)
    pct_income  = (total_dca / income * 100) if income > 0 else 0

    plan_rows = "".join(
        f'<tr style="border-bottom:1px solid #f0f0f0;">'
        f'<td style="padding:7px 8px;font-size:13px;">{p.get("icon","📌")} {p["name"]}</td>'
        f'<td style="padding:7px 8px;font-size:13px;font-weight:600;color:#2b6cb0;">'
        f'{fmt_vnd(calc_dca(p,annual_rate)[1])}/tháng</td>'
        f'<td style="padding:7px 8px;font-size:12px;color:#c05621;">'
        f'{"" if calc_loan_install(p)==0 else fmt_vnd(calc_loan_install(p))+"/tháng"}</td>'
        f'<td style="padding:7px 8px;font-size:11px;color:#718096;">'
        f'{p["years"]} năm · {p.get("dca_frequency","monthly")}</td></tr>'
        for p in enabled)

    ts = "color:#e53e3e" if pct_income>50 else ("color:#2f855a" if pct_income>0 else "color:#1a202c")
    income_hint = ""
    if income > 0:
        mi = int(total_dca*2.5/1_000_000); si = int(total_dca*3/1_000_000)
        income_hint = (f'<p style="margin:6px 0 0;font-size:12px;color:#718096;">'
                       f'Thu nhập đề xuất: ≥ <strong>{mi:,}–{si:,} triệu ₫/tháng</strong>'
                       f' để tỷ lệ tiết kiệm ≤ 40%</p>')

    base_risks = [
        ("🔴","Lãi suất vay tăng","Trả nợ tăng 2–4 tr/tháng mỗi +1%","Chọn lãi cố định 3–5 năm đầu"),
        ("🔴","Mất thu nhập đột ngột","Không đủ DCA + trả nợ","BH nhân thọ ≥ 5 năm TN; quỹ khẩn cấp 6 tháng"),
        ("🟡","Thị trường giảm 30–40%","Danh mục hụt vốn","Giảm CP → TP/TG 2 năm trước khi cần"),
        ("🟡","Lạm phát giá BĐS/xe","Mục tiêu tăng 3–5%/năm","Đặt dư 20%; review hàng năm"),
        ("🟢","Tỷ giá biến động","Xe nhập, ETF ngoại biến động","Giữ phần lớn VND (<15% ngoại tệ)"),
    ]
    if pct_income > 50:
        base_risks.append(
            ("🔴", f"Tổng DCA {pct_income:.0f}% thu nhập (NGUY HIỂM)",
             "Không đủ sinh hoạt, dễ vỡ kế hoạch",
             "Giảm số kế hoạch chạy song song hoặc giãn thời gian"))

    risk_rows = "".join(
        f'<tr style="border-bottom:1px solid #e2e8f0;vertical-align:top;">'
        f'<td style="padding:8px 7px;font-size:12px;white-space:nowrap;">{lvl}</td>'
        f'<td style="padding:8px 7px;font-size:12px;font-weight:700;">{name}</td>'
        f'<td style="padding:8px 7px;font-size:11px;color:#4a5568;">{impact}</td>'
        f'<td style="padding:8px 7px;font-size:11px;color:#276749;">{fix}</td></tr>'
        for lvl, name, impact, fix in base_risks)

    return (f'<h3 style="margin:0 0 12px;font-size:14px;">💸 Tổng DCA hàng tháng</h3>'
            f'<table width="100%" cellpadding="0" cellspacing="0"'
            f' style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;margin-bottom:8px;">'
            f'<tr style="background:#f7fafc;">'
            f'<th style="padding:7px 8px;text-align:left;font-size:11px;color:#4a5568;">Kế hoạch</th>'
            f'<th style="padding:7px 8px;text-align:left;font-size:11px;color:#4a5568;">DCA/tháng</th>'
            f'<th style="padding:7px 8px;text-align:left;font-size:11px;color:#4a5568;">Trả nợ sau mua</th>'
            f'<th style="padding:7px 8px;text-align:left;font-size:11px;color:#4a5568;">Chi tiết</th></tr>'
            f'{plan_rows}'
            f'<tr style="background:#fff5f5;">'
            f'<td style="padding:9px 8px;font-size:13px;font-weight:700;">Tổng DCA</td>'
            f'<td style="padding:9px 8px;font-size:14px;font-weight:700;{ts};">{fmt_vnd(total_dca)}/tháng</td>'
            f'<td colspan="2"></td></tr></table>'
            f'{income_hint}'
            f'<h3 style="margin:16px 0 8px;font-size:14px;color:#742a2a;">📋 Bảng rủi ro dòng tiền</h3>'
            f'<table width="100%" cellpadding="0" cellspacing="0"'
            f' style="border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;margin-bottom:16px;">'
            f'<tr style="background:#fed7d7;">'
            f'<th style="padding:7px;text-align:left;font-size:11px;color:#742a2a;">Mức</th>'
            f'<th style="padding:7px;text-align:left;font-size:11px;color:#742a2a;">Rủi ro</th>'
            f'<th style="padding:7px;text-align:left;font-size:11px;color:#742a2a;">Tác động</th>'
            f'<th style="padding:7px;text-align:left;font-size:11px;color:#742a2a;">Biện pháp</th></tr>'
            f'{risk_rows}</table>'
            f'<div style="background:#f0fff4;border:1px solid #9ae6b4;border-radius:8px;padding:12px 16px;">'
            f'<p style="margin:0 0 6px;font-size:12px;font-weight:700;color:#276749;">✅ Khuyến nghị tổng thể</p>'
            f'<ul style="margin:0;padding-left:18px;font-size:12px;color:#2f855a;line-height:1.9;">'
            f'<li>Thứ tự ưu tiên: Quỹ khẩn cấp 6 tháng → Bảo hiểm nhân thọ → DCA kế hoạch</li>'
            f'<li>Ưu tiên theo thứ tự: kế hoạch học vấn → nhà (tích sản) → xe (tiêu sản)</li>'
            f'<li>Cập nhật <strong>Vốn hiện có</strong> hàng tháng trong plan_manager.html</li>'
            f'<li>Tái cân bằng mỗi 6 tháng; giảm CP → TP/TG 2 năm trước mục tiêu</li>'
            f'</ul></div>')


# ─── Build full email HTML ────────────────────────────────────────────────────

def _section_header(icon, title, color, anchor_id):
    """Thanh tiêu đề mỗi section trong email tuyến tính."""
    return (f'<div id="{anchor_id}" style="background:{color};padding:12px 20px;'
            f'margin:0 0 0 0;border-radius:0;">'
            f'<a href="#toc" style="float:right;font-size:11px;color:rgba(255,255,255,.7);'
            f'text-decoration:none;">▲ Lên đầu</a>'
            f'<span style="color:#fff;font-weight:700;font-size:15px;">{icon} {title}</span>'
            f'</div>')


def build_html(top_stocks, geo_news, cafef_news, funds, vn_data,
               expert_articles, gold, plan_cfg):
    """
    Sinh email HTML tuyến tính – KHÔNG dùng JavaScript.
    Tương thích mọi email client (Gmail, Outlook, Apple Mail…).
    Các section hiển thị toàn bộ; mục lục anchor ở đầu để nhảy nhanh.
    """
    today        = datetime.now().strftime("%A, %d/%m/%Y")
    vnindex_val  = vn_data.get("vnindex", "N/A")
    vnindex_chg  = vn_data.get("change",  "")
    chg_color    = "#e53e3e" if vnindex_chg.startswith("-") else "#38a169"
    annual_rate  = plan_cfg.get("annual_return_pct", 10) / 100
    enabled_plans= [p for p in plan_cfg.get("plans",[]) if p.get("enabled", True)]

    # ── Mục lục (Table of Contents) ─────────────────────────────────────────
    toc_items = [("sec-market", "📊", "Thị trường & Đầu tư", "#2b6cb0")]
    for p in enabled_plans:
        toc_items.append((f"sec-{p['id']}", p.get("icon","📌"), p["name"], "#2f855a"))
    toc_items.append(("sec-risk", "⚠️", "Rủi ro dòng tiền", "#c05621"))

    toc_links = "".join(
        f'<a href="#{sid}" style="display:inline-block;margin:3px 4px;padding:5px 12px;'
        f'background:{col};color:#fff;border-radius:14px;text-decoration:none;'
        f'font-size:12px;font-weight:600;">{icon} {title}</a>'
        for sid, icon, title, col in toc_items)

    # ── Các section ──────────────────────────────────────────────────────────
    market_html = _tab_market(top_stocks, geo_news, cafef_news, funds,
                               vn_data, expert_articles, gold)

    plan_sections = ""
    for p in enabled_plans:
        sid        = f"sec-{p['id']}"
        plan_html  = build_plan_tab(p, annual_rate)
        plan_sections += (
            _section_header(p.get("icon","📌"), p["name"], "#2f855a", sid)
            + f'<div style="padding:20px 24px;">{plan_html}</div>'
            + '<div style="height:1px;background:#e2e8f0;margin:0 24px;"></div>')

    risk_html = build_cashflow_risk_tab(plan_cfg)

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
</head>
<body style="margin:0;padding:0;background:#f0f4f8;font-family:'Segoe UI',Arial,sans-serif;">
<div style="max-width:680px;margin:20px auto;background:#fff;border-radius:12px;overflow:hidden;
            box-shadow:0 2px 12px rgba(0,0,0,.1);">

  <!-- Header -->
  <div style="background:linear-gradient(135deg,#1a365d 0%,#2b6cb0 100%);padding:22px 24px;">
    <p style="margin:0;color:#bee3f8;font-size:11px;letter-spacing:1px;text-transform:uppercase;">
      Báo cáo tài chính buổi sáng</p>
    <h1 style="margin:5px 0 0;color:#fff;font-size:22px;font-weight:700;">
      🌅 VN Market Daily Brief</h1>
    <p style="margin:5px 0 0;color:#90cdf4;font-size:13px;">{today}</p>
  </div>

  <!-- VN-Index -->
  <div style="padding:14px 24px 14px;background:#ebf8ff;border-bottom:2px solid #bee3f8;">
    <p style="margin:0;font-size:10px;color:#2b6cb0;letter-spacing:1px;text-transform:uppercase;">VN-INDEX</p>
    <p style="margin:3px 0 0;font-size:30px;font-weight:700;color:#1a365d;line-height:1;">
      {vnindex_val}
      <span style="font-size:14px;color:{chg_color};font-weight:600;margin-left:10px;">{vnindex_chg}</span>
    </p>
  </div>

  <!-- Mục lục anchor – tương thích mọi email client -->
  <div id="toc" style="padding:12px 20px;background:#f7fafc;border-bottom:2px solid #e2e8f0;">
    <p style="margin:0 0 6px;font-size:11px;color:#718096;font-weight:600;
              text-transform:uppercase;letter-spacing:.5px;">📍 Nội dung</p>
    {toc_links}
  </div>

  <!-- Section 1: Thị trường -->
  {_section_header("📊", "Thị trường & Đầu tư", "#2b6cb0", "sec-market")}
  <div style="padding:20px 24px;">
    {market_html}
  </div>

  <!-- Divider -->
  <div style="height:4px;background:linear-gradient(90deg,#1a365d,#2b6cb0,#68d391);"></div>

  <!-- Sections: Kế hoạch -->
  {plan_sections}

  <!-- Section cuối: Rủi ro dòng tiền -->
  {_section_header("⚠️", "Rủi ro dòng tiền tổng hợp", "#c05621", "sec-risk")}
  <div style="padding:20px 24px;">
    {risk_html}
  </div>

  <!-- Footer -->
  <div style="padding:12px 24px;background:#f7f8fc;border-top:2px solid #e2e8f0;text-align:center;">
    <p style="margin:0;font-size:10px;color:#a0aec0;">
      Nguồn: cafef.vn · vietstock.vn · cafebiz.vn · 24h.com.vn · sjc.com.vn · doji.vn · pnj.com.vn<br>
      Tạo tự động lúc {datetime.now().strftime('%H:%M')} ngày {datetime.now().strftime('%d/%m/%Y')}
    </p>
  </div>

</div>
</body>
</html>"""


# ─── Email ────────────────────────────────────────────────────────────────────

def send_email(cfg, subject, html_body):
    raw = cfg["recipient_email"]
    recipients = [r.strip() for r in raw.replace(";", ",").split(",") if r.strip()]
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = cfg["gmail_address"]
    msg["To"]      = ", ".join(recipients)
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as srv:
        srv.login(cfg["gmail_address"], cfg["gmail_app_password"])
        srv.sendmail(cfg["gmail_address"], recipients, msg.as_string())
    print(f"✅ Email đã gửi tới {', '.join(recipients)}")


# ─── Setup ────────────────────────────────────────────────────────────────────

def setup():
    print("=== Cấu hình Gmail ===")
    print("Tạo App Password: https://myaccount.google.com/apppasswords\n")
    gmail  = input("Gmail của bạn: ").strip()
    app_pw = input("App Password (16 ký tự): ").strip()
    recip  = input(f"Email nhận [{gmail}]: ").strip() or gmail
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump({"gmail_address": gmail, "gmail_app_password": app_pw,
                   "recipient_email": recip}, f, indent=2, ensure_ascii=False)
    print(f"✅ Đã lưu: {CONFIG_PATH}")


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    if "--setup" in sys.argv:
        setup(); return

    cfg      = load_config()
    plan_cfg = load_plans()
    print("🔄 Đang thu thập dữ liệu…")

    print("  → VN-Index…");           vn_data         = get_vn_index()
    print("  → Top CP tăng/giảm…");   top_stocks      = get_top_movers()
    print("  → Giá vàng…");           gold            = get_gold_prices()
    print("  → Tin địa chính trị…");  geo_news        = get_geopolitical_news()
    print("  → Phân tích CG…");       expert_articles = get_expert_analysis()
    print("  → Tin CafeF…");          cafef_news      = get_news_cafef()
    print("  → Quỹ đầu tư…");         funds           = get_funds_vietstock()
    print("  → Tạo email HTML…")

    html    = build_html(top_stocks, geo_news, cafef_news, funds, vn_data,
                         expert_articles, gold, plan_cfg)
    subject = (f"📊 VN Market Brief {datetime.now().strftime('%d/%m/%Y')} "
               f"| VN-Index: {vn_data.get('vnindex','N/A')}")
    print("  → Gửi email…")
    send_email(cfg, subject, html)

if __name__ == "__main__":
    main()
