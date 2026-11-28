# BI Research Agent · 脑信息学综述助手

输入一个研究主题，把不同论文的研究对象、方法和指标整理成带出处的综述。你可以指定来源和写作要求，查看审阅意见如何改变初稿，再围绕同一份报告继续追问。

**Python · FastAPI · LangChain · LangGraph · SQLite · Vue 3**

[试一个视神经萎缩混合检索问题](docs/quickstart.md#视神经萎缩的混合检索) · [阅读历史报告与来源核对](examples/motor-imagery-report.md) · [30 秒历史操作录屏（MP4）](https://raw.githubusercontent.com/yhn010307-glitch/bi-research-agent-demo/main/media/agent-demo.mp4) · [本地运行](docs/quickstart.md)

## 产品预览

### 从一个研究问题开始

**放疗后出现视神经萎缩的研究，怎样记录视力变化和视神经结构改变？** 图中已填写这个问题，选中“BI 期刊与网络”，任务尚未提交。要让两路都参与检索，需先接入含相关论文的兼容本地索引，并将“指定来源”留空。[混合检索配置与文献示例](docs/quickstart.md#视神经萎缩的混合检索)

![研究首页中已输入视神经萎缩文献问题，搜索范围为 BI 期刊与网络](media/research-topic.png)

### 查看两轮审阅如何推进

下面两张图来自已完成的**运动想象解码研究**。它的写作要求包括说明哪些指标或人群不能直接比较。“动态”面板依次显示初稿完成、收到意见、修订和重新送审。

![历史研究的动态面板，显示初稿完成以及两轮修订后重新送审](media/research-review.png)

### 阅读终稿，沿出处核对结论

这份运动想象报告保留了论文 DOI。右上角可以下载 Markdown，或打开“问答”继续讨论当前报告。[阅读这份归档终稿及来源核对说明](examples/motor-imagery-report.md)

![历史报告的正文、论文 DOI，以及右上角的下载和问答入口](media/research-report.png)

## 核心能力

| 开发问题 | 实现 |
| --- | --- |
| 一个研究题目如何拆开查？ | 模型从 LangChain 工具中选择搜索、页面读取等操作。系统用首批资料规划子问题，再逐题取证并记录对应的证据编号。[研究编排](backend/src/agent/research_conductor.py) · [工具接口](backend/src/agent/gpt_mcp/tool_adapter.py) |
| 不同来源的材料怎样进入报告？ | 网络研究保留页面原文和来源，指定 URL 时直接读取给定资料。接入配套 BI 文献库后，可沿论文 ID、片段和 PDF 页码回溯本地材料。公开示例默认启用网络检索，本地检索另需配置文献库与索引。[证据记录](backend/src/agent/research_state.py) · [本地检索接口](backend/src/services/rag_client.py) |
| 一份初稿如何按要求改到交付？ | 启用审阅且任务带有写作要求时，LangGraph 将稿件送交 Reviewer。需要修改时由 Reviser 根据意见改稿，再送复审。系统保存各轮稿件，区分审阅通过和达到修订上限。[审阅与修订](backend/src/agent/gpt_review/runtime.py) |
| 页面刷新或继续追问时如何接回任务？ | FastAPI 通过 SSE 推送研究进度，断线重连可接回同一运行中的任务。SQLite 保存终稿和研究材料。追问时从当前会话选取相关材料，并带入最近最多 8 条对话消息。[会话与重连](backend/src/main.py) · [报告问答](backend/src/agent/chat_llm.py) |

## 完整案例 · 两篇研究的数字能直接比较吗？

研究任务要求按同类指标比较运动想象解码方法。下面是同一任务中一条意见带来的变化。

| 初稿摘录 | 审阅意见摘录 | 终稿摘录 |
| --- | --- | --- |
| “因任务类型、评估标准与数据集不同而不可直接换算” | “未具体说明哪些指标不能比” | “评估指标也不一致（准确率 vs. 成功率），因此无法进行数值比较或加总” |

这项任务经过两轮修订。完整案例保留实际交付的模型原稿，并单列与论文摘要逐项核对的说明。[阅读完整案例](examples/motor-imagery-report.md) · [查看修订记录](examples/evidence.json)

## 系统流程

```mermaid
sequenceDiagram
    participant U as 研究者
    participant A as 研究助手
    participant T as 检索与读取工具
    participant R as Reviewer / Reviser
    participant D as 会话存储
    U->>A: 提交主题，可附来源和写作要求
    A->>T: 获取来源材料
    T-->>A: 返回原文及来源信息
    A-->>U: 推送研究进度
    opt 已启用审阅且有写作要求
        A->>R: 提交初稿和写作要求
        R->>R: 审稿，有意见时修订并复审
        R-->>A: 返回稿件和审阅记录
    end
    A->>D: 保存终稿、材料和终态
    A-->>U: 交付带引用的报告
    U->>A: 围绕报告追问
    D-->>A: 提供本会话报告、材料及对话历史
    A-->>U: 基于现有材料回答
```

## 评测

| 验证什么 | 怎样验证 | 结果 |
| --- | --- | --- |
| 终稿对写作要求的覆盖 | 50 个自建任务使用冻结来源，独立模型对 49 份终稿逐项评分，每稿 6 项要求。 | 满足 **281 / 294 项（95.58%）**。 |
| 页面工具从瞬时故障中恢复的能力 | 在 10 个 URL 上构造 100 组成对受控场景，比较关闭和启用有界重试时，同一调用能否取得目标页面的有效正文。 | 最终成功率从 **20% 提升至 80%**。60 组可恢复故障均在第二次尝试取得正文。 |

[评测记录与统计口径](examples/evidence.json) · [页面读取的重试策略](backend/src/services/search.py)

## 本地运行

按指南准备 Python 3.12、Node.js 20+ 和支持工具调用的模型密钥，启动 FastAPI 后端与 Vue 前端。普通网络研究从首页开始。要体验按独立写作要求审稿，指南提供了创建会话的完整请求示例。[安装与启动](docs/quickstart.md) · [运行带写作要求的研究](docs/quickstart.md#体验带写作要求的研究)

研究流程适配 GPT Researcher，BI 集成提供文献检索接口、会话存储、进度推送和报告工作台。[开源来源与许可证](THIRD_PARTY_NOTICES.md)
