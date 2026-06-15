import os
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

load_dotenv()

app = GreenNodeAgentBaseApp()

DASHBOARD_UI = """<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Claw-a-thon Demo Agent</title>
<style>
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{font-family:'Segoe UI',Arial,sans-serif;background:#f0f4f8;color:#1a202c;font-size:14px}}
  .wrap{{max-width:720px;margin:0 auto;padding:20px 16px 60px}}
  .header{{background:linear-gradient(135deg,#1a365d,#2b6cb0);border-radius:12px;padding:22px 24px;margin-bottom:20px;color:#fff}}
  .header h1{{font-size:22px;font-weight:700;margin-bottom:4px}}
  .header p{{font-size:12px;opacity:.8;margin-top:4px}}
  .badge-live{{display:inline-block;background:#22c55e;color:#fff;font-size:11px;font-weight:700;padding:2px 10px;border-radius:99px;margin-left:10px;vertical-align:middle}}
  .sec-bar{{border-radius:0;padding:10px 18px;margin-bottom:0;display:flex;align-items:center;border-radius:8px 8px 0 0}}
  .sec-bar span{{color:#fff;font-weight:700;font-size:14px}}
  .card{{background:#fff;border-radius:10px;box-shadow:0 1px 4px rgba(0,0,0,.07);margin-bottom:18px;overflow:hidden}}
  .card-body{{padding:18px 20px}}
  .stat-row{{display:flex;gap:0;flex-wrap:wrap;background:#f7fafc;border-radius:8px;overflow:hidden;margin-bottom:14px}}
  .stat{{flex:1;min-width:130px;padding:12px 14px;border-right:1px solid #e2e8f0;text-align:center}}
  .stat:last-child{{border-right:none}}
  .stat .lbl{{font-size:10px;color:#718096;text-transform:uppercase;letter-spacing:.5px;margin-bottom:3px}}
  .stat .val{{font-size:17px;font-weight:700;color:#1a365d}}
  .stat .val.green{{color:#2f855a}}
  .stat .val.blue{{color:#2b6cb0}}
  .stat .val.orange{{color:#c05621}}
  table{{width:100%;border-collapse:collapse;font-size:12px}}
  th{{padding:7px 10px;text-align:left;font-size:11px;color:#718096;background:#f7fafc;font-weight:600}}
  td{{padding:8px 10px;border-bottom:1px solid #f0f4f8;vertical-align:top}}
  tr:last-child td{{border-bottom:none}}
  code{{background:#edf2f7;color:#2d3748;padding:2px 7px;border-radius:4px;font-size:12px;font-family:monospace}}
  .note{{font-size:11px;color:#78350f;background:#fef9c3;padding:8px 12px;border-radius:6px;margin-top:10px}}
  .pill{{display:inline-block;padding:3px 10px;border-radius:12px;font-size:11px;font-weight:600}}
  .pill-blue{{background:#ebf8ff;color:#2b6cb0}}
  .pill-green{{background:#f0fff4;color:#276749}}
  .pill-orange{{background:#fffaf0;color:#c05621}}
  .divider{{height:4px;background:linear-gradient(90deg,#1a365d,#2b6cb0,#68d391);margin-bottom:18px;border-radius:2px}}
</style>
</head>
<body>
<div class="wrap">

  <div class="header">
    <p style="font-size:11px;color:#bee3f8;letter-spacing:1px;text-transform:uppercase;margin-bottom:4px">GreenNode AgentBase</p>
    <h1>&#x1F9E0; Claw-a-thon Demo Agent <span class="badge-live">LIVE</span></h1>
    <p>LangChain + Memory &nbsp;&#x2022;&nbsp; Agent thông minh với bộ nhớ dài hạn</p>
    <p style="margin-top:8px;font-size:11px;opacity:.7">Khởi động lúc: {started_at}</p>
  </div>

  <div class="divider"></div>

  <!-- Trạng thái -->
  <div class="card">
    <div class="sec-bar" style="background:#2b6cb0"><span>&#x1F4CA; Trạng thái hệ thống</span></div>
    <div class="card-body">
      <div class="stat-row">
        <div class="stat"><div class="lbl">Trạng thái</div><div class="val green">&#x2705; ACTIVE</div></div>
        <div class="stat"><div class="lbl">Framework</div><div class="val blue">LangChain</div></div>
        <div class="stat"><div class="lbl">Bộ nhớ</div><div class="val green">&#x2705; Kết nối</div></div>
        <div class="stat"><div class="lbl">LLM</div><div class="val blue">{llm_model}</div></div>
      </div>
      <table>
        <tr><th>Thành phần</th><th>Chi tiết</th><th>Trạng thái</th></tr>
        <tr><td>Short-term memory</td><td>AgentBaseMemoryEvents (checkpointer)</td><td><span class="pill pill-green">&#x2705; Bật</span></td></tr>
        <tr><td>Long-term memory</td><td>MemoryClient SDK (remember / recall)</td><td><span class="pill pill-green">&#x2705; Bật</span></td></tr>
        <tr><td>LLM Provider</td><td>OpenAI-compatible endpoint</td><td><span class="pill pill-blue">&#x1F4A1; Sẵn sàng</span></td></tr>
        <tr><td>Health endpoint</td><td><code>GET /health</code></td><td><span class="pill pill-green">&#x2705; 200 OK</span></td></tr>
      </table>
    </div>
  </div>

  <!-- Hướng dẫn gọi API -->
  <div class="card">
    <div class="sec-bar" style="background:#2f855a"><span>&#x1F4AC; Hướng dẫn gọi Agent</span></div>
    <div class="card-body">
      <table>
        <tr><th>Method</th><th>Endpoint</th><th>Mô tả</th></tr>
        <tr><td><code>POST</code></td><td><code>/invocations</code></td><td>Gửi tin nhắn, nhận phản hồi từ agent</td></tr>
        <tr><td><code>GET</code></td><td><code>/health</code></td><td>Kiểm tra trạng thái hoạt động</td></tr>
      </table>
      <div class="note" style="margin-top:14px">
        <strong>&#x26A0;&#xFE0F; Header bắt buộc</strong> khi dùng memory:<br>
        <code>X-GreenNode-AgentBase-User-Id: &lt;user-id&gt;</code>&nbsp;&nbsp;
        <code>X-GreenNode-AgentBase-Session-Id: &lt;session-id&gt;</code>
      </div>
      <div style="margin-top:14px;background:#1a202c;border-radius:8px;padding:14px 16px;font-size:12px;font-family:monospace;color:#e2e8f0;overflow-x:auto">
        <span style="color:#68d391">curl</span> -X POST /invocations \\<br>
        &nbsp;&nbsp;-H <span style="color:#fbd38d">"Content-Type: application/json"</span> \\<br>
        &nbsp;&nbsp;-H <span style="color:#fbd38d">"X-GreenNode-AgentBase-User-Id: user-123"</span> \\<br>
        &nbsp;&nbsp;-H <span style="color:#fbd38d">"X-GreenNode-AgentBase-Session-Id: session-1"</span> \\<br>
        &nbsp;&nbsp;-d <span style="color:#fbd38d">'{{"message": "Xin chào!"}}'</span>
      </div>
    </div>
  </div>

  <!-- Payload -->
  <div class="card">
    <div class="sec-bar" style="background:#744210"><span>&#x1F4E5; Request &amp; Response</span></div>
    <div class="card-body">
      <table>
        <tr><th>Trường</th><th>Kiểu</th><th>Mô tả</th></tr>
        <tr><th colspan="3" style="background:#f0fff4;color:#276749;padding-top:10px">Request body</th></tr>
        <tr><td><code>message</code></td><td><span class="pill pill-blue">string</span></td><td>Nội dung tin nhắn gửi cho agent</td></tr>
        <tr><th colspan="3" style="background:#ebf8ff;color:#2b6cb0;padding-top:10px">Response body</th></tr>
        <tr><td><code>status</code></td><td><span class="pill pill-blue">string</span></td><td><code>success</code> hoặc <code>error</code></td></tr>
        <tr><td><code>response</code></td><td><span class="pill pill-blue">string</span></td><td>Phản hồi từ agent (LLM)</td></tr>
        <tr><td><code>timestamp</code></td><td><span class="pill pill-blue">string</span></td><td>Thời điểm xử lý (ISO 8601)</td></tr>
      </table>
    </div>
  </div>

  <!-- Bộ nhớ -->
  <div class="card">
    <div class="sec-bar" style="background:#c05621"><span>&#x1F9E0; Cơ chế bộ nhớ</span></div>
    <div class="card-body">
      <table>
        <tr><th>Loại</th><th>Cơ chế</th><th>Phạm vi</th></tr>
        <tr>
          <td><span class="pill pill-blue">Short-term</span></td>
          <td>AgentBaseMemoryEvents — lưu toàn bộ lịch sử hội thoại</td>
          <td>Theo <code>session_id</code></td>
        </tr>
        <tr>
          <td><span class="pill pill-green">Long-term</span></td>
          <td>MemoryClient — trích xuất &amp; tìm kiếm sự kiện ngữ nghĩa</td>
          <td>Theo <code>user_id</code></td>
        </tr>
      </table>
      <div class="note">
        Agent tự động gọi tool <strong>remember</strong> để lưu thông tin quan trọng và <strong>recall</strong> để truy xuất ký ức liên quan trước khi trả lời.
      </div>
    </div>
  </div>

  <div style="text-align:center;font-size:11px;color:#a0aec0;padding-top:8px">
    Powered by GreenNode AgentBase &nbsp;&#x2022;&nbsp; Runtime: claw-a-thon-demo-agent<br>
    Console: <a href="https://aiplatform.console.vngcloud.vn/agent-runtime?tab=runtime" style="color:#2b6cb0">aiplatform.console.vngcloud.vn</a>
  </div>

</div>
</body>
</html>"""


_STARTED_AT = datetime.now().strftime("%H:%M:%S %d/%m/%Y")


async def ui_handler(request: Request) -> HTMLResponse:
    html = DASHBOARD_UI.format(
        started_at=_STARTED_AT,
        llm_model=LLM_MODEL.split("/")[-1] if LLM_MODEL else "—",
    )
    return HTMLResponse(html)


app.add_route("/", ui_handler, methods=["GET"])

# --- Memory Configuration ---
# Create a memory with: /agentbase-memory
# Set the memory ID here or via MEMORY_ID env var
MEMORY_ID = os.environ.get("MEMORY_ID", "")
if not MEMORY_ID:
    raise ValueError("MEMORY_ID environment variable is required for memory-enabled agents")

# Strategy ID for long-term memory namespace partitioning
# This is fixed per memory instance — do NOT pass as a tool parameter
MEMORY_STRATEGY_ID = os.environ.get("MEMORY_STRATEGY_ID", "default")

# CheckpointSaver: persists conversation state as events in AgentBase Memory
# This enables multi-turn conversations that survive restarts
checkpointer = AgentBaseMemoryEvents(memory_id=MEMORY_ID)

# MemoryClient: used by long-term memory tools to store/search semantic facts
memory_client = MemoryClient()

# --- LLM Configuration ---
# Uses any OpenAI-compatible LLM provider (GreenNode AIP, OpenAI, Ollama, etc.)
# Set LLM_BASE_URL, LLM_API_KEY, and LLM_MODEL in your .env file.
# For GreenNode AIP: use /agentbase-llm to manage API keys and browse models.
# For other providers: set the appropriate base URL and API key.
# Production: use /agentbase-identity to store API key, inject via @requires_api_key
LLM_MODEL = os.environ.get("LLM_MODEL", "")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
if not LLM_MODEL or not LLM_BASE_URL or not LLM_API_KEY:
    raise ValueError(
        "LLM_MODEL, LLM_BASE_URL, and LLM_API_KEY environment variables are required. "
        "Set them in your .env file or use /agentbase-llm to get a platform API key."
    )

llm = ChatOpenAI(
    model=LLM_MODEL,
    base_url=LLM_BASE_URL,
    api_key=LLM_API_KEY,
)


# --- Long-Term Memory Tools (via MemoryClient SDK) ---
# actor_id: retrieved from LangGraph configurable (set in handler via context.user_id)
# strategy_id: app-level config (MEMORY_STRATEGY_ID), fixed per memory instance
# Neither should be exposed as tool parameters to avoid LLM hallucination


def _get_actor_id() -> str:
    """Get actor_id from LangGraph configurable (set during graph.invoke)."""
    config = get_config()
    return config["configurable"].get("actor_id", "default")


def _build_namespace(actor_id: str) -> str:
    """Build memory namespace from strategy_id (app config) and actor_id (runtime config)."""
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


# --- Create Agent with Checkpointer ---
# create_agent builds a compiled LangGraph StateGraph with tool-calling support.
# checkpointer: persists conversation state via AgentBase Memory (short-term)
# Long-term memory is handled by remember/recall tools via MemoryClient SDK
agent = create_agent(
    llm,
    tools=[remember, recall],
    system_prompt=(
        "You are a helpful assistant with long-term memory. "
        "Use 'remember' to store important facts about the user. "
        "Use 'recall' to search for previously stored facts."
    ),
    checkpointer=checkpointer,
)


@app.entrypoint
def handler(payload: dict, context: RequestContext) -> dict:
    """Main agent entrypoint with LangChain + Memory support.

    Args:
        payload: JSON body with "message"
        context: Request metadata (session_id, user_id, request_headers)
    """
    if not context.user_id or not context.session_id:
        return {
            "status": "error",
            "error": "Missing required headers: X-GreenNode-AgentBase-User-Id and X-GreenNode-AgentBase-Session-Id are required when using memory.",
        }

    message = payload.get("message", "Hello")

    config = {
        "configurable": {
            "thread_id": context.session_id,
            "actor_id": context.user_id,
        }
    }

    result = agent.invoke(
        {"messages": [{"role": "user", "content": message}]},
        config=config,
    )
    ai_message = result["messages"][-1]
    return {
        "status": "success",
        "response": ai_message.content,
        "timestamp": datetime.now().isoformat(),
    }


@app.ping
def health_check() -> PingStatus:
    """Custom health check for GET /health endpoint."""
    return PingStatus.HEALTHY


if __name__ == "__main__":
    app.run(port=8080, host="0.0.0.0")
