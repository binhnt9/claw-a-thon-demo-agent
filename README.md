# claw-a-thon-demo-agent

A GreenNode AgentBase agent built with LangChain + Memory.

## Prerequisites

- Python 3.10+
- Docker
- A GreenNode IAM Service Account ([create one here](https://iam.console.vngcloud.vn/service-accounts))

## Setup

1. Create and activate a virtual environment:
   ```bash
   python3 -m venv venv && source venv/bin/activate
   ```

2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

3. Configure credentials:
   ```bash
   cp .env.example .env
   # Edit .env with your credentials
   ```

## Configure LLM

Set the following in `.env`:

```
LLM_API_KEY=your-api-key
LLM_BASE_URL=your-provider-base-url
LLM_MODEL=your-model-name
```

**Provider examples:**
- **GreenNode AIP**: Use `/agentbase-llm` to get an API key. Set `LLM_BASE_URL=https://maas-llm-aiplatform-hcm.api.vngcloud.vn/v1`
- **OpenAI**: Set `LLM_BASE_URL=https://api.openai.com/v1`, model e.g. `gpt-4o`

## Configure Memory

Create a memory store with `/agentbase-memory`, then set `MEMORY_ID` in `.env`.

## Run Locally

```bash
python3 main.py
```

Test it (memory requires both headers):
```bash
curl -X POST http://127.0.0.1:8080/invocations \
  -H "Content-Type: application/json" \
  -H "X-GreenNode-AgentBase-User-Id: test-user" \
  -H "X-GreenNode-AgentBase-Session-Id: test-session-1" \
  -d '{"message": "Hello, agent!"}'
```

Health check:
```bash
curl http://127.0.0.1:8080/health
```

## Deploy to AgentBase Runtime

```bash
# Build and push via /agentbase-deploy
```

See the [AgentBase Console](https://aiplatform.console.vngcloud.vn) to manage runtimes, identities, and memory.

## Project Structure

- `main.py` - Agent entrypoint with LangChain + Memory handler
- `Dockerfile` - Container image definition
- `requirements.txt` - Python dependencies
- `.env.example` - Environment variable template
- `.greennode.json` - AgentBase SDK configuration (gitignored)
