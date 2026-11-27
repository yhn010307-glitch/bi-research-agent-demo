# BI Research Agent · 科研报告助手

研究者想比较两篇论文的解码方法，先要弄清楚作者研究了谁、怎样校准、怎样衡量效果。BI Research Agent 接受研究主题和写作要求，在网页中展示取证进度、生成带来源的报告，并把审阅意见落实到具体段落。读者可以回看初稿、修订记录和最终稿。

[**下载 77 秒完整演示（MP4）**](https://raw.githubusercontent.com/yhn010307-glitch/bi-research-agent-demo/ff200564c668378671a61293c5bed90b62045440/media/demo.mp4) · 00:37 起看 Agent 的报告、审阅意见和终稿改动，首段展示文献 RAG。 视频为真实项目界面的历史结果回放，配中文字幕。

[![项目演示动态预览](media/demo-preview.gif)](https://raw.githubusercontent.com/yhn010307-glitch/bi-research-agent-demo/ff200564c668378671a61293c5bed90b62045440/media/demo.mp4)

在一份运动想象解码报告中，初稿写道两项研究的结果“不可直接换算”。Reviewer 要求指出具体是哪些指标。终稿补充了一项使用准确率、另一项使用成功率，并说明了变化方向和任务设置。该历史任务经过两次修订，最后获 Reviewer 接受并保存。[案例与评测摘要](examples/evidence.json)

## 从研究要求到终稿

1. **取证。** 选择网络研究范围后，Agent 按任务选择搜索与页面读取工具，执行子问题并归集来源。页面读取遇到超时或可重试的 HTTP 状态时，会在 1 秒后重试同一 URL，最多尝试两次。[研究编排](backend/src/agent/research_conductor.py) · [页面工具](backend/src/services/search.py)
2. **审阅与修订。** 有独立写作要求时，LangGraph 将初稿和要求送入 Reviewer。认可后结束，有反馈则由 Reviser 改稿并再次送审。示例配置允许最多三次修订，到达上限会留下独立的停止状态。[条件路由](backend/src/agent/gpt_review/draft_review.py) · [稿件和审阅记录](backend/src/agent/gpt_review/runtime.py)
3. **交付。** FastAPI 用 SSE 推送研究动态，Vue 展示草稿与最终报告。SQLite 保存会话、工具调用和稿件，读者可以重新打开报告或下载 Markdown。[服务入口](backend/src/main.py) · [报告页面](frontend/src/views/Research.vue)

## 评测结果

| 问题 | 条件 | 结果 |
|---|---|---|
| 终稿覆盖了多少写作要求？ | 50 个自建科研任务，每题使用冻结来源。49 份终稿取得独立模型评分，每稿按 6 项要求逐项判断。 | 满足 281/294 项，需求覆盖率 **95.58%**。 |
| 页面工具能从瞬时故障中恢复吗？ | 10 个 URL，100 组成对故障及正常场景，固定正文并注入 HTTP 故障，比较关闭与开启有界重试。 | 同一逻辑调用最终取得有效正文的比例从 **20% 升至 80%**。60 组可恢复的瞬时故障全部在第二次尝试成功。 |

## 本地运行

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

项目适配了 GPT Researcher 的工具和审阅流程，保留其上游来源、固定版本和许可证。[第三方来源声明](THIRD_PARTY_NOTICES.md)
