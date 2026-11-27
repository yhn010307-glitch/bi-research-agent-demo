# BI Research Agent · 科研报告助手

输入研究题目，跟着研究动态查看取证进度，在同一页阅读和下载带来源的报告。给任务附上写作要求后，Agent 还会审阅初稿，把具体修改意见交回写作环节。

[观看演示](#研究演示) · [工作流程](#工作流程) · [本地运行](docs/quickstart.md) · [案例与评测](examples/evidence.json)

## 研究演示

**两种运动想象解码方法给出的数字，能直接比较吗？** 从首页输入研究主题，随后打开带写作要求的历史任务。跟着两轮审阅和修订，查看终稿怎样区分两项指标，再核对三篇来源论文的 DOI，下载 Markdown 报告。

<a href="#完整录屏"><picture><source media="(prefers-reduced-motion: reduce)" srcset="media/agent-cover.jpg"><img src="media/agent-preview.gif" alt="从研究首页输入主题，在报告中阅读方法比较与取证结果" width="800"></picture></a>

[播放完整录屏 · 30 秒](#完整录屏) · [查看这份任务的审阅记录](examples/evidence.json)

## 一条审阅意见怎样改变报告

| 初稿 | 审阅意见 | 终稿补上的解释 |
| --- | --- | --- |
| 两项研究的结果“不可直接换算”。 | 稿件“未具体说明哪些指标不能比”。 | 一项报告准确率，另一项报告成功率。评价指标和变化方向都不同，不能将数值直接加总。 |

这份任务经历两轮修订，系统分别记录审阅已认可（`accepted`）和报告已保存（`saved`）。展开[历史任务摘录](examples/evidence.json)可以按顺序核对这三段文字。

## 工作流程

```mermaid
flowchart TD
    Task["研究主题"] --> Evidence["网络取证或读取指定来源"]
    Evidence --> Draft["根据来源形成初稿"]
    Draft --> Gate{"已开启审阅且有写作要求？"}
    Gate -->|否| Save["保存报告"]
    Gate -->|是| Review["按要求审阅"]
    Review -->|认可| Save
    Review -->|仍有意见且达到上限| Save
    Review -->|有意见且可继续| Revise["根据意见修订"]
    Revise --> Review
```

- **取证。** 在普通网络研究中，Agent 选择搜索与页面读取工具，围绕子问题收集资料。用户给出指定 URL 时，系统优先读取这些来源。读页遇到可恢复的超时或 HTTP 状态时，等待一秒后重试同一 URL，最多尝试两次。[研究编排](backend/src/agent/research_conductor.py) · [页面读取](backend/src/services/search.py)
- **审阅。** Reviewer 检查当前稿件是否满足写作要求。Reviser 按反馈改稿，再交回审阅。示例配置最多修订三次，首次认可和达到次数上限有不同的终止状态。[条件路由](backend/src/agent/gpt_review/draft_review.py) · [稿件记录](backend/src/agent/gpt_review/runtime.py)
- **交付。** FastAPI 向 Vue 页面推送进度，SQLite 保存会话、工具调用和报告。完成后可以重新打开历史任务，也可以下载 Markdown。[服务入口](backend/src/main.py) · [报告页面](frontend/src/views/Research.vue)

## 评测

| 问题 | 验证条件 | 结果 |
| --- | --- | --- |
| 报告覆盖了多少写作要求？ | 50 个自建科研任务使用冻结来源，49 份终稿由独立模型按每稿 6 项要求评分。 | 满足 **281/294 项（95.58%）**。 |
| 页面读取能从瞬时故障中恢复吗？ | 对 10 个 URL 设置 100 组成对受控场景，比较关闭与开启重试后，同一次逻辑调用能否取得目标页面的有效正文。 | 成功率由 **20% 升至 80%**。60 组可恢复的瞬时故障均在第二次尝试取得正文。 |

[评测摘要及案例](examples/evidence.json)

## 本地运行

按[启动指南](docs/quickstart.md)配置自己的模型密钥，依次启动 FastAPI 后端和 Vue 前端。打开 `http://127.0.0.1:5174/`，输入主题即可开始一次网络研究。

要复现按独立写作要求审阅的流程，可用现有会话接口同时保存主题和要求，再打开同一会话的报告页。指南内附可直接使用的请求体。[带审阅的任务](docs/quickstart.md#体验带写作要求的研究) · [第三方来源与许可证](THIRD_PARTY_NOTICES.md)

## 完整录屏

https://github.com/user-attachments/assets/0d4d774c-677c-44dc-8aed-e779e8590149

网页操作实录。片中的审阅结果和报告来自同一份已存档的任务，该任务带有独立写作要求。[下载 MP4](https://raw.githubusercontent.com/yhn010307-glitch/bi-research-agent-demo/main/media/agent-demo.mp4)
