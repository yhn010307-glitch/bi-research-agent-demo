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

## 视神经萎缩的混合检索

**研究问题**　放疗后出现视神经萎缩的研究，怎样记录视力变化和视神经结构改变？

适合写入任务的要求是“按论文列出研究人群、检查方法、观察时间和出处。区分视力下降、视盘表现与影像指标。标明哪些病例明确记录了视神经萎缩，哪些研究讨论的是更广义的放射性视神经病变。”

### 准备两类资料

- **本地论文。** RiSK 登记研究讨论儿童和青少年放疗后的眼部不良反应，PDF 第 7 页回顾了出现视神经萎缩的病例。可用论文 DOI 和页码核对本地命中的段落。[RiSK 研究全文](https://link.springer.com/article/10.1007/s00066-021-01793-2)
- **网络论文。** Wang 等对放射性视神经病变做了回顾性研究，报告视功能、眼底与影像检查。它提供了不同检查方式和观察时间的比较材料。[PubMed 摘要](https://pubmed.ncbi.nlm.nih.gov/37846361/)

以上是供试题核对的文献线索。完整历史报告和审阅回放使用的是运动想象解码案例。

### 启用本地与网络检索

1. 公开版默认运行网络检索。要启用本地资料，同一后端 Python 环境须能导入配套的 `BI_Reasearch`。准备包含相关论文的兼容索引、对应 PDF 及建库所用的嵌入模型。
2. 启动后端前设置 `BI_RESEARCH_PROJECT_DIR` 指向提供方的 `BI_Reasearch` 目录。在 `backend/.env` 设置 `ENABLE_RAG=true`，并用 `BI_RESEARCH_DATA_DIR`、`BI_RESEARCH_INDEX_DIR`、`BI_RESEARCH_EMBEDDING_MODEL` 指向自己的资源。此适配器检查索引目录中的 `corpus_manifest.json`，并加载摘要关键词、段落、章节三个索引。已有其他格式的扩展索引须先通过适配器或转换接入。[检索接口与加载条件](../backend/src/services/rag_client.py)
3. 首页选 **BI 期刊与网络**，将“指定来源”留空。通过 API 创建带写作要求的会话时，设置 `search_scope` 为 `all`、`source_urls` 为 `[]`。填入指定 URL 会切换为直接读取这些页面。[研究来源分流](../backend/src/agent/research_conductor.py)
4. 运行后在 `GET /sessions/{session_id}` 的 `tool_calls` 核对 `rag` 和 `web` 两路各自返回的状态与条数。最后沿报告引用查回本地页码和在线来源，确认两边的材料分别支持了哪项观察。同一论文经两路找到时按同一来源计。
