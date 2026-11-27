# Third-party source notices

## GPT Researcher

The research workflow, context selection, tool selection and execution, prompts, and LangGraph Reviewer/Reviser workflow adapt [GPT Researcher](https://github.com/assafelovic/gpt-researcher/tree/3582a6841fe7dc801e2a34e34ee408641aea9bce), Apache License 2.0. Local integration supplies the model and search adapters, per-session storage, event streaming and frontend. The source headers and the module manifests identify copied and adapted components. [License](licenses/gpt-researcher-Apache-2.0.txt) · [Tool manifest](backend/src/agent/gpt_mcp/source-lock.json) · [Review manifest](backend/src/agent/gpt_review/source-lock.json)

## PaperQA2 and STORM

The retained evidence and citation helpers adapt code from [PaperQA2](https://github.com/Future-House/paper-qa/tree/57e89f7223b0960d5ee5ea048c69e3c47e088572) and the legacy section-generation path adapts code from [STORM](https://github.com/stanford-oval/storm/tree/fb951af7744dab086e34962e9bc6fe878e145f83). Local changes connect these helpers to BI research records, the model client, and the citation registry. [PaperQA2 license](licenses/paperqa2-Apache-2.0.txt) · [STORM license](licenses/storm-MIT.txt)

## BI retrieval contract

The standalone web path ships the data classes from the companion BI_Reasearch project in `backend/src/services/rag_contracts.py`. The client uses the provider's copy when a local BI_Reasearch checkout is configured. The model, data and search index for that provider are distributed separately from this source snapshot.
