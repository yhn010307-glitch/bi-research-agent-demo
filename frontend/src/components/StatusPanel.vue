<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import type { ReportOutcome } from '@/types'

const API_BASE_URL = ''  // dev proxy handles all /sessions, /research, /memory, /api

const props = defineProps<{
  sessionId: string
  // 实时 token 统计（来自 SSE）
  tokenStats?: { inputTokens: number; outputTokens: number; costUsd: number }
  // Legacy completion marker; intermediate work percentages are not measured.
  progress?: number
  isLoading?: boolean
  status?: string
  reportOutcome?: ReportOutcome | null
  elapsedSeconds?: number | null
  outline?: { title: string; sections: OutlineSection[] } | null
  // CAMEL 双 Agent 评审状态（S11.沙箱-5+6 生产集成）
  camelStatus?: {
    phase: string
    round: number
    maxRounds: number
    reviewerScore: number | null
    reviewerVerdict: string
    issuesCount: number
  } | null
  // LLM Judge 质量评估状态（方向 A v3.0）
  judgeStatus?: {
    correctness: number | null
    clarity: number | null
    relevance: number | null
    completeness: number | null
    citation: number | null
    weightedTotal: number | null
    verdict: string
    issues: string[]
    reasoning: string
    judgeStatus: string
    promptVersion: string
  } | null
}>()

// 轮询定时器（用于加载已有会话的 token 数据）
let pollTimer: ReturnType<typeof setInterval> | null = null
// 上次有效更新时间戳（用于判断是否有新内容）
let panelActive = true
// 用户活动标记（输入时暂停轮询）

interface OutlineSection {
  id: number
  title: string
  description?: string
  order: number
  status?: string
}

interface SessionInfo {
  topic: string
  status: string
  report_chars?: number
  outline?: { title: string; sections: OutlineSection[] }
  token_input: number
  token_output: number
  token_cost_usd: number
}

interface SessionResponse {
  session: SessionInfo
  report_outcome?: ReportOutcome | null
  report?: {
    outline?: { title: string; sections: OutlineSection[] }
  }
}

const sessionInfo = ref<SessionInfo | null>(null)
const reportOutline = ref<{ title: string; sections: OutlineSection[] } | null>(null)
const storedReportOutcome = ref<ReportOutcome | null>(null)
// An explicit null clears an obsolete outcome after a save; only an absent prop falls back.
const displayedReportOutcome = computed(() => props.reportOutcome === undefined
  ? storedReportOutcome.value : props.reportOutcome)
const displayedOutline = computed(() => props.outline ?? reportOutline.value)
const outlineExpanded = ref(true)
const loading = ref(true)

const statusMap: Record<string, { label: string; cls: string }> = {
  created: { label: '待开始', cls: 'status-pending' },
  running: { label: '进行中', cls: 'status-running' },
  completed: { label: '已完成', cls: 'status-completed' },
  failed: { label: '失败', cls: 'status-failed' },
  cancelled: { label: '已取消', cls: 'status-cancelled' },
}

async function loadSessionInfo() {
  if (!sessionInfo.value) loading.value = true
  if (!props.sessionId) {
    loading.value = false
    return
  }
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 5000)
  try {
    const res = await fetch(`${API_BASE_URL}/sessions/${props.sessionId}`, { signal: controller.signal })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data: SessionResponse = await res.json()
    if (!panelActive) return
    sessionInfo.value = data.session || null
    storedReportOutcome.value = data.report_outcome ?? null
    if (data.report?.outline) {
      reportOutline.value = data.report.outline
    }
    if (!reportOutline.value) {
      const wmRes = await fetch(
        `${API_BASE_URL}/memory/working/get`,
        { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session_id: props.sessionId, category: 'outline' }), signal: controller.signal }
      )
      if (wmRes.ok) {
        const wmData = await wmRes.json()
        if (wmData.memories?.length) {
          try {
            reportOutline.value = JSON.parse(wmData.memories[0].content)
          } catch { /* ignore */ }
        }
      }
    }
    // Token changes never mean completion; stop only on a persisted terminal state.
    if (['completed', 'failed', 'cancelled'].includes(data.session?.status)) {
      stopPolling()
    }
  } catch (e: any) {
    if (e.name !== 'AbortError') {
      console.error('Failed to load session info:', e)
    }
  } finally {
    clearTimeout(timer)
    loading.value = false
  }
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

function startPolling() {
  if (pollTimer) return  // 已在轮询中
  pollTimer = setInterval(() => {
    if (props.sessionId) {
      loadSessionInfo()
    }
  }, 5000)
}

const currentStatus = () => {
  if (!sessionInfo.value) return null
  if (['failed', 'cancelled'].includes(sessionInfo.value.status)) return statusMap[sessionInfo.value.status]
  if (displayedReportOutcome.value === 'insufficient') return { label: '证据不足', cls: 'status-failed' }
  if (displayedReportOutcome.value === 'partial') return { label: '部分完成', cls: 'status-failed' }
  if (props.isLoading && sessionInfo.value.status === 'created') return statusMap.running
  return statusMap[sessionInfo.value.status] || { label: sessionInfo.value.status, cls: 'status-pending' }
}

const formatToken = (n: number) => {
  if (!n) return '0'
  if (n < 1000) return String(n)
  if (n < 1000000) return `${(n / 1000).toFixed(1)}k`
  return `${(n / 1000000).toFixed(1)}M`
}

// Both inputs are cumulative records for this session, not additive charges.
// Keep the newest lower bound while a stream or a later chat/save refreshes DB.
const liveTokenStats = computed(() => {
  return {
    inputTokens: Math.max(props.tokenStats?.inputTokens || 0, sessionInfo.value?.token_input || 0),
    outputTokens: Math.max(props.tokenStats?.outputTokens || 0, sessionInfo.value?.token_output || 0),
    costUsd: Math.max(props.tokenStats?.costUsd || 0, sessionInfo.value?.token_cost_usd || 0),
  }
})

const reportSize = () => {
  if (!sessionInfo.value) return ''
  const chars = sessionInfo.value.report_chars || 0
  if (chars === 0) return ''
  if (chars < 1000) return `${chars}字`
  return `${(chars / 1000).toFixed(1)}k字`
}

const formatCost = (n: number) => {
  if (!n) return '$0.0000'
  return `$${n.toFixed(4)}`
}

const formatElapsed = (seconds: number) => {
  const total = Math.max(0, Math.floor(seconds))
  if (total < 60) return `${total} 秒`
  if (total < 3600) return `${Math.floor(total / 60)} 分 ${total % 60} 秒`
  return `${Math.floor(total / 3600)} 小时 ${Math.floor(total % 3600 / 60)} 分 ${total % 60} 秒`
}

onMounted(() => {
  loadSessionInfo()
  // 有活动时不轮询；无活动时每 5 分钟检查一次
  startPolling()
})

watch(() => props.progress, (progress) => {
  if (progress === 100 && props.isLoading === undefined) void loadSessionInfo()
})
watch(() => props.isLoading, (active, previous) => {
  if (previous && !active) void loadSessionInfo()
})

onUnmounted(() => {
  panelActive = false
  stopPolling()
})

defineExpose({ refreshSession: loadSessionInfo })
</script>

<template>
  <aside class="status-panel">
    <div v-if="isLoading || elapsedSeconds != null" class="section activity-section" role="status">
      <div class="activity-label">当前状态</div>
      <p class="activity-status">{{ status || (isLoading ? '正在连接研究服务' : '本次连接已结束') }}</p>
      <p v-if="elapsedSeconds != null" class="activity-elapsed" title="仅统计本页本次连接，不包含此前服务端运行时间">
        {{ isLoading ? '本次连接已等待' : '本次连接等待时长' }}：{{ formatElapsed(elapsedSeconds) }}
      </p>
    </div>
    <!-- 加载状态 -->
    <div v-if="loading" class="loading">
      <span class="loading-spinner"></span>
      加载中...
    </div>

    <template v-else-if="sessionInfo">
    <!-- CAMEL 双 Agent 评审状态（S11.沙箱-5+6 生产集成） -->
    <div v-if="camelStatus" class="section camel-section">
      <div class="section-title toggle-btn" style="width:100%; display:flex; align-items:center; gap:6px;">
        <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="#7c3aed" stroke-width="2">
          <circle cx="12" cy="12" r="10"/>
          <path d="M12 8v4l3 3"/>
        </svg>
        <span>AI 深度审稿中</span>
        <span style="margin-left:auto; font-size:11px; color:#94a3b8; font-weight:400">
          第{{ camelStatus.round }}/{{ camelStatus.maxRounds }}轮
        </span>
      </div>
      <!-- Reviewer 评分展示 -->
      <div v-if="camelStatus.reviewerScore !== null" class="camel-score-row">
        <span class="info-label" style="width:auto">审稿评分</span>
        <span class="camel-score" :class="camelStatus.reviewerScore >= 3.5 ? 'score-pass' : 'score-fail'">
          {{ camelStatus.reviewerScore.toFixed(1) }}/5.0
        </span>
        <span class="camel-verdict" :class="camelStatus.reviewerScore >= 3.5 ? 'verdict-pass' : 'verdict-fail'">
          {{ camelStatus.reviewerScore >= 3.5 ? 'PASS' : 'FAIL' }}
        </span>
        <span class="camel-issues">{{ camelStatus.issuesCount }} 条建议</span>
      </div>
      <div v-else class="camel-thinking">
        <span class="camel-spinner"></span>
        <span style="font-size:12px; color:#64748b">专家审稿中，请稍候...</span>
      </div>
    </div>

    <!-- LLM Judge 质量评估结果（方向 A v3.0） -->
    <div v-if="judgeStatus" class="section judge-section">
      <div class="section-title" style="display:flex;align-items:center;gap:6px;margin-bottom:10px;">
        <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="#059669" stroke-width="2">
          <path d="M9 12l2 2 4-4M21 12c0 4.97-4.03 9-9 9s-9-4.03-9-9 9-9 9 9c0 4.97 4.03 9 9 9z"/>
        </svg>
        <span>质量评估</span>
      </div>
      <!-- 总分 + PASS/FAIL 徽章 -->
      <p v-if="judgeStatus.weightedTotal === null" class="judge-reasoning">评估未完成，无评分</p>
      <div v-else class="judge-summary-row">
        <span class="judge-score" :class="judgeStatus.weightedTotal >= 3.5 ? 'score-pass' : 'score-fail'">
          {{ judgeStatus.weightedTotal?.toFixed(2) }}/5.0
        </span>
        <span class="judge-verdict" :class="judgeStatus.verdict === 'PASS' ? 'verdict-pass' : 'verdict-fail'">
          {{ judgeStatus.verdict }}
        </span>
        <span v-if="judgeStatus.reasoning" class="judge-reasoning">
          {{ judgeStatus.reasoning }}
        </span>
      </div>
      <!-- 五维雷达 -->
      <div v-if="judgeStatus.weightedTotal !== null" class="judge-dimension-grid">
        <div class="judge-dim" title="正确性">
          <span class="dim-label">正确</span>
          <div class="dim-bar">
            <div class="dim-fill" :class="(judgeStatus.correctness ?? 0) >= 4 ? 'fill-good' : (judgeStatus.correctness ?? 0) >= 3 ? 'fill-mid' : 'fill-bad'" :style="{ width: ((judgeStatus.correctness ?? 0) * 20) + '%' }"></div>
          </div>
          <span class="dim-score">{{ judgeStatus.correctness }}</span>
        </div>
        <div class="judge-dim" title="清晰度">
          <span class="dim-label">清晰</span>
          <div class="dim-bar">
            <div class="dim-fill" :class="(judgeStatus.clarity ?? 0) >= 4 ? 'fill-good' : (judgeStatus.clarity ?? 0) >= 3 ? 'fill-mid' : 'fill-bad'" :style="{ width: ((judgeStatus.clarity ?? 0) * 20) + '%' }"></div>
          </div>
          <span class="dim-score">{{ judgeStatus.clarity }}</span>
        </div>
        <div class="judge-dim" title="相关性">
          <span class="dim-label">相关</span>
          <div class="dim-bar">
            <div class="dim-fill" :class="(judgeStatus.relevance ?? 0) >= 4 ? 'fill-good' : (judgeStatus.relevance ?? 0) >= 3 ? 'fill-mid' : 'fill-bad'" :style="{ width: ((judgeStatus.relevance ?? 0) * 20) + '%' }"></div>
          </div>
          <span class="dim-score">{{ judgeStatus.relevance }}</span>
        </div>
        <div class="judge-dim" title="完整性">
          <span class="dim-label">完整</span>
          <div class="dim-bar">
            <div class="dim-fill" :class="(judgeStatus.completeness ?? 0) >= 4 ? 'fill-good' : (judgeStatus.completeness ?? 0) >= 3 ? 'fill-mid' : 'fill-bad'" :style="{ width: ((judgeStatus.completeness ?? 0) * 20) + '%' }"></div>
          </div>
          <span class="dim-score">{{ judgeStatus.completeness }}</span>
        </div>
        <div class="judge-dim" title="引用准确性">
          <span class="dim-label">引用</span>
          <div class="dim-bar">
            <div class="dim-fill" :class="(judgeStatus.citation ?? 0) >= 4 ? 'fill-good' : (judgeStatus.citation ?? 0) >= 3 ? 'fill-mid' : 'fill-bad'" :style="{ width: ((judgeStatus.citation ?? 0) * 20) + '%' }"></div>
          </div>
          <span class="dim-score">{{ judgeStatus.citation }}</span>
        </div>
      </div>
      <!-- 问题列表 -->
      <div v-if="judgeStatus.issues && judgeStatus.issues.length" class="judge-issues">
        <span class="issues-label">问题 ({{ judgeStatus.issues.length }})</span>
        <ul class="issues-list">
          <li v-for="(issue, idx) in judgeStatus.issues" :key="idx" class="issue-item">
            {{ issue }}
          </li>
        </ul>
      </div>
    </div>

    <!-- 会话信息区 -->
    <div class="section">
      <div class="section-title">会话信息</div>

      <div class="info-row">
        <span class="info-label">状态</span>
        <span v-if="currentStatus()" class="status-badge" :class="currentStatus()!.cls">
          {{ currentStatus()!.label }}
        </span>
      </div>

        <div class="info-row">
          <span class="info-label">主题</span>
          <span class="info-value topic-text" :title="sessionInfo.topic">
            {{ sessionInfo.topic }}
          </span>
        </div>

        <div v-if="reportSize()" class="info-row">
          <span class="info-label">报告</span>
          <span class="info-value">{{ reportSize() }}</span>
        </div>
      </div>

      <!-- Token 用量统计 -->
      <div class="section">
        <div class="section-title">Token 统计</div>
        <div class="memory-stats">
          <div class="stat-card">
            <span class="stat-num">{{ formatToken(liveTokenStats.inputTokens) }}</span>
            <span class="stat-label">Input</span>
          </div>
          <div class="stat-card">
            <span class="stat-num">{{ formatToken(liveTokenStats.outputTokens) }}</span>
            <span class="stat-label">Output</span>
          </div>
          <div class="stat-card">
            <span class="stat-num cost">{{ formatCost(liveTokenStats.costUsd) }}</span>
            <span class="stat-label">费用</span>
          </div>
        </div>
      </div>

      <!-- 研究大纲（论文目录结构） -->
      <div v-if="displayedOutline?.sections?.length" class="section outline-section">
        <button class="section-title toggle-btn" @click="outlineExpanded = !outlineExpanded">
          <span>研究大纲</span>
          <svg
            viewBox="0 0 16 16" width="12" height="12"
            :style="{ transform: outlineExpanded ? 'rotate(180deg)' : '' }"
            style="transition: transform 0.2s"
            fill="currentColor"
          >
            <path d="M4 6l4 4 4-4H4z"/>
          </svg>
        </button>

        <div v-if="outlineExpanded" class="outline-list">
          <div
            v-for="(sec, idx) in displayedOutline!.sections"
            :key="sec.id"
            class="outline-item"
          >
            <span class="sec-order">{{ idx + 1 }}</span>
            <span class="sec-title">{{ sec.title }}</span>
            <span v-if="sec.status" class="sec-status">{{ ({ pending: '待写作', generating: '写作中', completed: '已完成', failed: '生成失败', insufficient: '证据不足', revised: '已修订' } as Record<string, string>)[sec.status] || sec.status }}</span>
          </div>
        </div>
      </div>
    </template>

    <div v-else class="empty">
      暂无会话信息
    </div>
  </aside>
</template>

<style scoped>
.status-panel {
  width: 100%;
  height: 100%;
  background: #ffffff;
  border-right: 1px solid #e5e7eb;
  display: flex;
  flex-direction: column;
  overflow-y: auto;
}

.loading {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 24px;
  color: #94a3b8;
  font-size: 13px;
}

.loading-spinner {
  width: 14px;
  height: 14px;
  border: 2px solid #e5e7eb;
  border-top-color: #2563eb;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}

@keyframes spin { to { transform: rotate(360deg); } }

.empty {
  padding: 24px;
  text-align: center;
  color: #94a3b8;
  font-size: 13px;
}

.activity-section {
  background: #f8faff;
  border-bottom: 2px solid #e0e7ff;
}

.activity-label {
  font-size: 11px;
  font-weight: 700;
  color: #64748b;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.activity-status {
  margin: 8px 0;
  font-size: 13px;
  font-weight: 700;
  color: #2563eb;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.activity-elapsed {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.5;
}

.section {
  padding: 14px 16px;
  border-bottom: 1px solid #f3f4f6;
}

.section-title {
  font-size: 11px;
  font-weight: 700;
  color: #64748b;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  margin-bottom: 10px;
  display: block;
}

.toggle-btn {
  width: 100%;
  display: flex;
  justify-content: space-between;
  align-items: center;
  background: none;
  border: none;
  cursor: pointer;
  padding: 0;
  font-size: 11px;
  font-weight: 700;
  color: #64748b;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  margin-bottom: 0;
}

.toggle-btn:hover {
  color: #1f2937;
}

.info-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 8px;
  font-size: 13px;
}

.info-row:last-child {
  margin-bottom: 0;
}

.info-label {
  color: #94a3b8;
  flex-shrink: 0;
  width: 40px;
  font-size: 12px;
}

.info-value {
  color: #374151;
  word-break: break-all;
}

.topic-text {
  font-weight: 500;
  font-size: 13px;
  color: #1f2937;
}

.status-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 6px;
}

.status-pending { background: rgba(148, 163, 184, 0.2); color: #64748b; }
.status-running { background: rgba(34, 197, 94, 0.15); color: #16a34a; }
.status-completed { background: rgba(37, 99, 235, 0.12); color: #2563eb; }
.status-failed { background: rgba(220, 38, 38, 0.12); color: #dc2626; }
.status-cancelled { background: rgba(148, 163, 184, 0.15); color: #94a3b8; }

.memory-stats {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.stat-card {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  background: #f9fafb;
  border-radius: 10px;
}

.stat-num {
  font-size: 18px;
  font-weight: 700;
  color: #2563eb;
  min-width: 28px;
  text-align: right;
}

.stat-label {
  font-size: 12px;
  color: #64748b;
}

.outline-section {
  flex: 1;
}

/* CAMEL 双 Agent 评审状态样式（S11.沙箱-5+6 生产集成） */
.camel-section {
  background: linear-gradient(135deg, rgba(124, 58, 237, 0.06), rgba(124, 58, 237, 0.02));
  border-left: 3px solid #7c3aed;
}

.camel-score-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
  padding: 6px 8px;
  background: rgba(124, 58, 237, 0.06);
  border-radius: 8px;
}

.camel-score {
  font-size: 15px;
  font-weight: 700;
}

.score-pass { color: #16a34a; }
.score-fail { color: #dc2626; }

.camel-verdict {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 6px;
  border-radius: 4px;
}

.verdict-pass { background: rgba(22, 163, 74, 0.15); color: #16a34a; }
.verdict-fail { background: rgba(220, 38, 38, 0.12); color: #dc2626; }

.camel-issues {
  font-size: 11px;
  color: #7c3aed;
  margin-left: auto;
}

.camel-thinking {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
}

.camel-spinner {
  width: 14px;
  height: 14px;
  border: 2px solid rgba(124, 58, 237, 0.3);
  border-top-color: #7c3aed;
  border-radius: 50%;
  animation: camel-spin 0.8s linear infinite;
}

/* LLM Judge 质量评估样式（方向 A v3.0） */
.judge-section {
  background: linear-gradient(135deg, rgba(5, 150, 105, 0.06), rgba(5, 150, 105, 0.02));
  border-left: 3px solid #059669;
}

.judge-summary-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.judge-score {
  font-size: 18px;
  font-weight: 700;
}

.judge-verdict {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 4px;
}

.judge-reasoning {
  font-size: 11px;
  color: #64748b;
  line-height: 1.4;
  margin-left: 4px;
}

.judge-dimension-grid {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 8px;
}

.judge-dim {
  display: grid;
  grid-template-columns: 36px 1fr 20px;
  align-items: center;
  gap: 6px;
}

.dim-label {
  font-size: 11px;
  color: #64748b;
}

.dim-bar {
  height: 6px;
  background: #f1f5f9;
  border-radius: 3px;
  overflow: hidden;
}

.dim-fill {
  height: 100%;
  border-radius: 3px;
  transition: width 0.4s ease;
}

.fill-good { background: #16a34a; }
.fill-mid { background: #d97706; }
.fill-bad { background: #dc2626; }

.dim-score {
  font-size: 12px;
  font-weight: 700;
  text-align: right;
  color: #374151;
}

.judge-issues {
  margin-top: 6px;
  padding: 6px 8px;
  background: rgba(220, 38, 38, 0.05);
  border-radius: 6px;
}

.issues-label {
  font-size: 11px;
  font-weight: 600;
  color: #dc2626;
  display: block;
  margin-bottom: 4px;
}

.issues-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.issue-item {
  font-size: 11px;
  color: #7f1d1d;
  line-height: 1.4;
  padding-left: 8px;
  border-left: 2px solid #fca5a5;
}



.outline-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-top: 8px;
}

.outline-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 7px 8px;
  border-radius: 8px;
  cursor: pointer;
  transition: background 0.15s;
}

.outline-item:hover {
  background: #f3f4f6;
}

.sec-order {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: rgba(37, 99, 235, 0.1);
  color: #2563eb;
  font-size: 11px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  margin-top: 1px;
}

.sec-title {
  font-size: 12px;
  color: #374151;
  line-height: 1.4;
  word-break: break-word;
}
/* Detail drawer in the dark reading workspace. */
.status-panel { background: #202020; color: #ccc; border: 0; }
.section { border-bottom-color: #333; }
.section-title, .info-label, .stat-label { color: #929292; }
.info-value, .topic-text, .sec-title { color: #ccc; }
.activity-section { background: #252725; border-bottom-color: #363b36; }
.activity-status { color: #c1d1bc; }
.activity-elapsed, .sec-order { color: #999; }
.stat-card { background: #292929; border-color: #373737; box-shadow: none; }
.stat-num, .stat-num.cost { color: #ddd; }
.outline-item { background: transparent; border-bottom-color: #303030; }
.outline-item:hover { background: #292929; }
.sec-status { color: #8f9e8b; }
.status-completed { background: #2b372c; color: #aec3aa; }
.status-running { background: #2a3239; color: #b5c7d7; }
.status-failed { background: #3b292b; color: #dda8a8; }
.status-pending, .status-cancelled { background: #303030; color: #aaa; }
</style>
