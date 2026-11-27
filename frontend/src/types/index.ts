export interface IntentAnalysis {
  entities: string[]
  timeRange?: string
  researchType?: string
  keywords: string[]
}

export interface TodoItem {
  id: number
  title: string
  intent: string
  query: string
  status: 'pending' | 'in_progress' | 'completed' | 'skipped'
  summary?: string
  sources_summary?: string
}

export interface Section {
  id: number
  title: string
  description?: string
  order: number
  status?: 'pending' | 'generating' | 'completed' | 'failed' | 'insufficient' | 'revised'
  content?: string
}

export interface Outline {
  id?: string
  title: string
  sections: Section[]
}

export interface TripleExtraction {
  background: string
  methods: string
  results: string
  keyData: string[]
}

export interface Literature {
  id: string
  title: string
  authors?: string[]
  year?: number
  source?: string
  url?: string
  abstract?: string
  extraction?: TripleExtraction
}

// Report generation outcome from the backend; it is not a quality acceptance score.
export type ReportOutcome = 'complete' | 'partial' | 'insufficient'

// 后端 SSE 事件类型（与 useResearch.ts 中使用的类型一致）
export type SSEEvent =
  | { type: 'status'; message: string }
  | { type: 'intent'; data: IntentAnalysis }
  | { type: 'todo_list'; tasks: TodoItem[] }
  | { type: 'task_status'; task_id: number; status: string; title?: string; intent?: string; extraction?: any }
  | { type: 'outline'; data: Outline }
  | { type: 'section_status'; section_id: number; title: string; status: 'generating' | 'completed' | 'failed' | 'insufficient'; error?: string }
  | { type: 'report_outcome'; status: ReportOutcome; sections: { id: number; status: string; error: string }[] }
  | { type: 'report_start'; attempt: number }
  | { type: 'report_chunk'; attempt: number; content: string }
  | { type: 'report_reset'; attempt: number }
  | { type: 'final_report'; report: string }
  | { type: 'done' }
  | { type: 'error'; detail?: string; message?: string }
  | { type: 'retry'; attempt: number; max_retries: number; message: string; error?: string }
  | { type: 'retry_success'; message: string }
  | { type: 'token_stats'; input_tokens: number; output_tokens: number; cost_usd: number }
  // CAMEL 双 Agent 评审事件类型（S11.沙箱-5+6 生产集成）
  | { type: 'camel_progress'; phase: string; message: string; round?: number; max_rounds?: number }
  | { type: 'camel_review_start'; round: number; max_rounds: number }
  | { type: 'camel_review_result'; round: number; score: number; verdict: string; issue_count: number; issues?: any[] }
  | { type: 'camel_revising'; round: number; message: string }
  | { type: 'camel_review_complete'; round: number; revised: string; reviewer_verdict: string; reviewer_score: number }
  | { type: 'l4_fallback'; reason: string; message: string }
  | { type: 'camel_review_fallback'; reason: string; message: string }
  // LLM Judge 质量评估事件类型（方向 A v3.0）
  | { type: 'judge_result'; correctness: number | null; clarity: number | null; relevance: number | null; completeness: number | null; citation: number | null; weighted_total: number | null; verdict: string; issues: string[]; reasoning: string; judge_status: string; prompt_version: string }

export interface ResearchRequest {
  topic: string
  searchScope: 'all' | 'bi_only' | 'web_only'
}

export interface ResearchResponse {
  id: string
  topic: string
  status: 'pending' | 'processing' | 'completed' | 'failed'
  createdAt: string
}
