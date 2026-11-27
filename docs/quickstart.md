# 科研报告助手 · 本地运行

```bash
git clone https://github.com/yhn010307-glitch/bi-research-agent-demo.git
cd bi-research-agent-demo
```

准备 Python 3.12、Node.js 20 或更高版本，以及支持工具调用的百炼模型和 API Key。下面以 Windows PowerShell 为例，在项目根目录分别打开两个终端。

**终端一 · 后端**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ./backend
Copy-Item backend/.env.example backend/.env
```

在 `backend/.env` 填入自己的 `DASHSCOPE_API_KEY` 和账户可用的 `LLM_MODEL_ID`。示例使用 DuckDuckGo 做网络检索，开启工具选择和报告审阅。回到终端一启动后端。

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn src.main:app --host 127.0.0.1 --port 8002
```

**终端二 · 前端**

```powershell
Set-Location frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5174 --strictPort
```

浏览器打开 `http://127.0.0.1:5174/`。后端健康检查位于 `http://127.0.0.1:8002/healthz`。结束时在前端、后端终端依次按 Ctrl+C。

## 体验带写作要求的研究

在 `http://127.0.0.1:8002/docs` 中展开 `POST /api/research/session`，点击 **Try it out**，为每个新任务选用新的 `session_id`，再执行以下请求。

```json
{
  "session_id": "demo-motor-imagery-001",
  "topic": "运动想象脑机接口的跨会话迁移与校准成本",
  "search_scope": "web_only",
  "custom_prompt": "比较两个来源中的解码方法，分别说明人群、校准需求和评价指标。解释这些指标能否直接比较，并给出来源链接。",
  "source_urls": []
}
```

返回 `created` 表示写作要求已保存。打开 `http://127.0.0.1:5174/research/demo-motor-imagery-001` 才会开始联网研究和模型调用。页面右上角的“动态”显示取证与写作进度。研究完成后，`GET /sessions/{session_id}` 的 `review` 字段给出停止状态、修订次数和交付状态。
