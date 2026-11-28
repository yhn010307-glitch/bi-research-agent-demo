<h1 align="center">BI Research Agent · 脑信息学综述助手</h1>

<p align="center">从一个研究问题出发，查论文、比较方法、按要求改稿。拿到带出处的综述后，可以沿着同一份材料继续追问。</p>

<p align="center"><a href="#项目预览">项目预览</a> · <a href="#核心功能">核心功能</a> · <a href="#系统流程">系统流程</a> · <a href="#技术栈">技术栈</a> · <a href="docs/quickstart.md">本地运行</a></p>

## 项目预览

**研究工作台 · 选择论文来源**

![工作台中填入视神经萎缩研究问题，检索范围选中“BI 期刊与网络”](media/research-topic.png)

**审阅动态 · 查看初稿到复审的过程**

![运动想象解码任务的动态面板，显示初稿完成、修订和重新送审](media/research-review.png)

**报告阅读 · 查看引用、下载与追问**

![运动想象解码报告，正文包含论文 DOI，右上角有下载和问答入口](media/research-report.png)

第一张图用“放疗后出现视神经萎缩的研究，怎样记录视力变化和视神经结构改变？”演示提交前的来源选择。后两张图取自已完成的运动想象解码任务，可以对照两轮修订和实际交付的终稿。[混合检索示例](docs/quickstart.md#视神经萎缩的混合检索) · [完整报告与来源核对](examples/motor-imagery-report.md) · [30 秒操作录屏](https://raw.githubusercontent.com/yhn010307-glitch/bi-research-agent-demo/main/media/agent-demo.mp4)

## 核心功能

### 🧭 课题拆解与工具调用

> 准备组会时，“比较几种运动想象解码方法”往往包含好几个问题。研究对象是谁、用了什么方法、按什么指标评估，都需要找到相应的材料。

- **任务规划**　研究流程根据主题和首批检索结果生成子问题，保留原始问题，逐项检索，并将选中的证据片段关联到对应任务。[研究编排](backend/src/agent/research_conductor.py)
- **工具选择**　通过 LangChain StructuredTool 暴露网络搜索、网页读取和可选的本地文献检索。模型在首轮研究中选择工具，Pydantic 校验查询词或 URL 等入参。[工具适配](backend/src/agent/gpt_mcp/tool_adapter.py)
- **调用记录**　为模型发起的每次工具调用分配独立编号，记录参数、耗时、状态与原始结果。回看会话时，可以区分工具执行失败和检索成功但没有命中。[调用记录](backend/src/agent/gpt_mcp/tool_adapter.py)

### 🔎 多源检索与论文溯源

> 本地论文和网上找到的研究可以放进同一份综述。比较到某个具体数字时，还要能回到对应的网页或 PDF 原页。

- **本地与网络检索**　默认使用 DuckDuckGo 检索网络。接入 BI 文献库后，可在同一任务中查询本地索引和网络来源。已有指定 URL 时，直接读取这些页面。[混合检索配置](docs/quickstart.md#视神经萎缩的混合检索)
- **正文提取与重试**　BeautifulSoup 提取网页正文，PyMuPDF 读取在线 PDF。遇到超时或 HTTP 503 等可恢复错误时，页面工具对同一 URL 最多再尝试一次。[页面读取](backend/src/services/search.py)
- **证据定位**　网络片段保留来源 URL，本地片段保留文献库返回的论文 ID、章节和 PDF 起止页码。选入研究上下文的材料随会话归档，便于核对原文。[证据记录](backend/src/agent/research_state.py)

### ✍️ 按写作要求审阅与修订

> 两篇论文都给了百分数，一篇报告准确率，另一篇报告成功率。组会需要讲清楚它们为什么不能直接比较。

- **按要求审稿**　启用审阅并提交写作要求后，LangGraph 将已有初稿交给 Reviewer，按本次要求判断稿件是否需要修改。[审阅流程](backend/src/agent/gpt_review/native_editor.py)
- **修订与复审**　Reviser 根据意见改稿，再送回 Reviewer。审阅认可或达到修订上限时结束循环，示例配置允许最多三轮修订。[修订与停止条件](backend/src/agent/gpt_review/runtime.py)
- **版本留存**　同一任务保存初稿、各轮修订稿、审阅意见和停止原因，可以逐轮对照哪项要求改变了报告。[修订记录](examples/evidence.json)

**一次实际修订**　运动想象解码初稿写的是“因任务类型、评估标准与数据集不同而不可直接换算”。审阅指出“未具体说明哪些指标不能比”，终稿明确写出“评估指标也不一致（准确率 vs. 成功率）”。[阅读终稿与来源核对](examples/motor-imagery-report.md)

### 💬 实时进度与会话记忆

> 研究进行中，刷新页面后还要能接上原任务。报告交付后，追问“刚才说的两个指标分别来自哪篇论文？”也需要用到这次研究的材料。

- **进度推送与重连**　FastAPI 通过 SSE 推送任务状态、审阅动态和终稿。连接中断后，客户端可按事件编号接回同一服务进程中的研究任务，补收后续事件。[事件流](backend/src/main.py)
- **会话归档**　SQLite 在同一事务中保存终稿、研究上下文和完成状态。再次打开已完成的会话时，可直接读取已保存的报告。[报告交付](backend/src/db/database.py)
- **报告追问**　根据当前问题，从本会话报告和研究材料中选取相关片段，并带入最近最多 8 条对话消息，让后续问题沿用前文的人群、方法和指标。[问答上下文](backend/src/agent/chat_llm.py)

## 系统流程

```mermaid
sequenceDiagram
    autonumber
    actor U as 研究者
    participant W as 研究工作台
    participant A as 研究编排
    participant T as 检索工具
    participant R as 审阅与修订
    participant D as SQLite
    U->>W: 提交主题、搜索范围和可选写作要求
    W->>A: 创建研究会话并订阅进度
    alt 用户指定来源 URL
        A->>T: 直接读取给定页面
        T-->>A: 返回正文与出处
    else 按主题研究
        A->>T: 首轮选用工具，收集主题材料
        T-->>A: 返回初步检索结果
        A->>A: 根据首批材料规划子问题
        loop 逐项取证
            A->>T: 查询网络或已启用的本地与网络来源
            T-->>A: 返回与该问题相关的材料
            A-->>W: 通过 SSE 推送任务进度
        end
    end
    A->>A: 根据研究材料撰写初稿
    opt 已启用审阅且用户给出写作要求
        A->>R: 提交初稿与要求
        loop 有修改意见且未达上限
            R->>R: 按意见修订并复审
        end
        R-->>A: 返回交付稿和审阅记录
    end
    A->>D: 保存报告、研究材料与完成状态
    A-->>W: 推送终稿
    opt 用户围绕报告追问
        W->>A: 发送本会话的新问题
        A->>D: 读取报告、材料和最近对话
        A-->>W: 选取相关内容并回答
    end
```

## 技术栈

| 层次 | 技术 | 用途 |
| --- | --- | --- |
| 研究编排 | Python · GPT Researcher · LangChain · Pydantic | 规划子问题，描述工具接口，校验调用参数并收集材料 |
| 稿件审阅 | LangGraph | 编排 Reviewer 与 Reviser 的交接、复审和终止 |
| 检索与解析 | DuckDuckGo · BeautifulSoup · PyMuPDF · BI 本地文献检索接口（可选） | 联网查找论文、读取 HTML 和 PDF、召回本地文献片段 |
| 服务与存储 | FastAPI · SSE · SQLModel · SQLite | 推送研究进度，持久化任务、证据、稿件与会话历史 |
| 报告工作台 | Vue 3 · TypeScript · Vite | 提交主题与来源、查看审阅动态、下载报告和发起追问 |

项目适配了 GPT Researcher 的研究与审阅流程，并接入 BI 文献检索、会话存储和报告工作台。[上游版本与开源许可](THIRD_PARTY_NOTICES.md)

## 本地运行

准备 Python 3.12、Node.js 20+ 和支持工具调用的百炼模型密钥，按指南分别启动后端与前端。首页可直接开始网络研究。指南另附带写作要求的请求示例，以及接入本地论文索引所需的配置。[安装与启动](docs/quickstart.md) · [体验报告审阅](docs/quickstart.md#体验带写作要求的研究)

## 工程验证

| 验证目标 | 条件 | 结果 |
| --- | --- | --- |
| 终稿是否覆盖写作要求 | 50 个自建任务，每稿使用三份冻结来源，由独立模型对 49 份终稿逐项评分 | 满足 **281 / 294 项要求（95.58%）** |
| 重试能否恢复页面读取 | 10 个 URL、100 组成对受控场景，对比关闭和开启有界重试后，同一次工具调用能否取得有效正文 | 关闭时 **20 / 100**，开启后 **80 / 100** |

[查看评测记录与统计口径](examples/evidence.json)
