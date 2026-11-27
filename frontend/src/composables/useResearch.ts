import { ref, onUnmounted, nextTick } from 'vue'
import type { SSEEvent, IntentAnalysis, TodoItem, Outline, ReportOutcome } from '@/types'

const API_BASE_URL = ''  // relative URL: dev proxy handles /api

type TimingOrigin = { sessionId: string; acceptedAtMs: number; timeOrigin: number }
type DeliveryOutcome = 'complete' | 'error' | 'disconnected' | 'ended_without_report'
type DeliveryTiming = {
  sessionId: string; sampleId: string; scope: 'accepted_to_dom' | 'connection_to_dom'
  status: 'running' | DeliveryOutcome; firstBodyMs: number | null; totalMs: number | null
}

export function useResearch() {
  const isLoading = ref(false)
  // Connecting is earlier than server execution. The first research status
  // arrives after the backend has persisted running, unlike EventSource.open.
  const hasServerActivity = ref(false)
  // Kept for older consumers: only the terminal 100 is known, not intermediate percentages.
  const progress = ref(0)
  const status = ref('')
  const reportOutcome = ref<ReportOutcome | null>(null)
  const elapsedSeconds = ref<number | null>(null)
  // Browser observation only; separate from backend latency and content quality.
  const deliveryTiming = ref<DeliveryTiming | null>(null)
  let settleActiveTiming: ((outcome: DeliveryOutcome) => void) | null = null
  const intent = ref<IntentAnalysis | null>(null)
  const todos = ref<TodoItem[]>([])
  const outline = ref<Outline | null>(null)
  const reportContent = ref('')
  // The stream is a preview. Only final_report is a saved, usable report.
  const reportDraft = ref('')
  const error = ref<string | null>(null)
  const logs = ref<string[]>([])
  const retryInfo = ref<{ attempt: number; maxRetries: number } | null>(null)
  // 实时 token 统计（累计值，每次 LLM 调用后更新）
  const tokenStats = ref({ inputTokens: 0, outputTokens: 0, costUsd: 0 })
  // CAMEL 双 Agent 评审状态（S11.沙箱-5+6 生产集成）
  const camelStatus = ref<{
    phase: string
    round: number
    maxRounds: number
    reviewerScore: number | null
    reviewerVerdict: string
    issuesCount: number
  } | null>(null)
  // LLM Judge 质量评估状态（方向 A v3.0）
  const judgeStatus = ref<{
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
  } | null>(null)

  let eventSource: EventSource | null = null
  let isCompleted = false  // 标记是否已完成
  let sseVersion = 0 // 递增版本号，旧 SSE 流的响应会被忽略
  let waitTimer: ReturnType<typeof setInterval> | null = null
  let connectionStartedAt: number | null = null

  const updateElapsed = () => {
    if (connectionStartedAt !== null) {
      elapsedSeconds.value = Math.max(0, Math.floor((Date.now() - connectionStartedAt) / 1000))
    }
  }
  const stopWaitTimer = () => {
    updateElapsed()
    if (waitTimer !== null) clearInterval(waitTimer)
    waitTimer = null
    connectionStartedAt = null
  }

  const startResearch = (topic: string, searchScope: string = 'all', sessionId?: string, sourceUrls: string[] = [], timingOrigin?: TimingOrigin) => {
    settleActiveTiming?.('disconnected')
    isLoading.value = true
    hasServerActivity.value = false
    error.value = null
    isCompleted = false
    progress.value = 0
    status.value = '正在连接研究服务'
    reportOutcome.value = null
    intent.value = null
    todos.value = []
    outline.value = null
    reportContent.value = ''
    reportDraft.value = ''
    logs.value = []
    tokenStats.value = { inputTokens: 0, outputTokens: 0, costUsd: 0 }
    retryInfo.value = null
    camelStatus.value = null
    judgeStatus.value = null

    // Every connection has an explicit ID. Session storage can belong to another
    // route, so it must never choose the research producer for this call.
    const effectiveSessionId = sessionId || crypto.randomUUID()

    // 递增版本号并关闭旧 SSE 流，防止上一个会话的 final_report 覆盖当前内容
    sseVersion++
    if (eventSource) {
      eventSource.close()
      eventSource = null
    }
    const activeVersion = sseVersion
    const monotonic = typeof performance !== 'undefined' ? performance : null
    const connectedAt = monotonic?.now() ?? null
    const originValid = connectedAt !== null && timingOrigin?.sessionId === effectiveSessionId
      && timingOrigin.timeOrigin === monotonic?.timeOrigin && Number.isFinite(timingOrigin.acceptedAtMs)
      && timingOrigin.acceptedAtMs >= 0 && timingOrigin.acceptedAtMs <= connectedAt
    const timingStart = originValid ? timingOrigin!.acceptedAtMs : connectedAt
    deliveryTiming.value = timingStart === null ? null : {
      sessionId: effectiveSessionId,
      sampleId: `${effectiveSessionId}:${monotonic!.timeOrigin}:${connectedAt}:${activeVersion}`,
      scope: originValid ? 'accepted_to_dom' : 'connection_to_dom',
      status: 'running', firstBodyMs: null, totalMs: null,
    }
    const saveTiming = () => {
      if (deliveryTiming.value && typeof sessionStorage !== 'undefined') {
        try {
          sessionStorage.setItem(`researchDeliveryTiming:${deliveryTiming.value.sampleId}`, JSON.stringify(deliveryTiming.value))
        } catch { /* Metrics storage must not fail an otherwise valid report. */ }
      }
    }
    const timingElapsed = () => timingStart === null ? null : Math.max(0, monotonic!.now() - timingStart)
    const settleTiming = (outcome: DeliveryOutcome) => {
      if (activeVersion !== sseVersion || deliveryTiming.value?.status !== 'running') return
      deliveryTiming.value.status = outcome
      deliveryTiming.value.totalMs = timingElapsed()
      saveTiming()
    }
    settleActiveTiming = settleTiming
    let firstBodyScheduled = false
    const observeFirstBody = () => {
      if (firstBodyScheduled || !deliveryTiming.value || deliveryTiming.value.firstBodyMs !== null) return
      firstBodyScheduled = true
      void nextTick(() => {
        if (activeVersion !== sseVersion || !deliveryTiming.value) return
        if (!(reportDraft.value || reportContent.value).trim()) {
          firstBodyScheduled = false
          return
        }
        deliveryTiming.value.firstBodyMs = timingElapsed()
        saveTiming()
      })
    }

    // This measures this page's connection wait, including connecting/replay.
    // It is not a server-side research duration or an estimate of work remaining.
    stopWaitTimer()
    elapsedSeconds.value = 0
    connectionStartedAt = Date.now()
    waitTimer = setInterval(updateElapsed, 1000)

    // The page already creates the session by POST. Let the server restore its
    // frozen inputs rather than putting a potentially long topic in a GET URL.
    const url = sessionId
      ? `${API_BASE_URL}/api/research/stream?session_id=${encodeURIComponent(effectiveSessionId)}`
      : `${API_BASE_URL}/api/research/stream?topic=${encodeURIComponent(topic)}&search_scope=${encodeURIComponent(searchScope)}&session_id=${encodeURIComponent(effectiveSessionId)}` + sourceUrls.map(url => `&source_urls=${encodeURIComponent(url)}`).join('')
    const source = new EventSource(url)
    eventSource = source
    let terminated = false
    let finalReceived = false
    let reportAttempt: number | null = null
    let reportDraftActive = false
    let lastDraftEventId = 0
    const clearReportDraft = () => {
      reportDraft.value = ''
      reportAttempt = null
      reportDraftActive = false
    }
    const closeSource = () => {
      terminated = true
      source.close()
      if (eventSource === source) eventSource = null
      stopWaitTimer()
    }

    source.onopen = () => {
      if (activeVersion !== sseVersion || terminated) return
      status.value = '已连接研究服务，等待研究事件'
      logs.value.push('已连接服务器')
    }

    source.onmessage = (event) => {
      try {
        const data: SSEEvent = JSON.parse(event.data)

        // 守卫：忽略过期 SSE 流的响应（activeVersion 闭包，跨会话导航时旧 SSE 的所有 mutation 事件被静默丢弃）
        if (activeVersion !== sseVersion || terminated) {
          return
        }

        // Replayed stream chunks must not be appended twice. Keep final_report
        // independent: a saved server snapshot may restart its event IDs.
        if (data.type === 'report_start' || data.type === 'report_chunk' || data.type === 'report_reset') {
          if (isCompleted || !isLoading.value) return
          const eventId = Number(event.lastEventId)
          if (Number.isSafeInteger(eventId) && eventId > 0) {
            if (eventId <= lastDraftEventId) return
            lastDraftEventId = eventId
          }
          if (!Number.isSafeInteger(data.attempt) || data.attempt < 1) return
        }

        switch (data.type) {
          case 'status':
            hasServerActivity.value = true
            status.value = data.message
            logs.value.push(data.message)
            break

          case 'intent':
            intent.value = data.data
            logs.value.push('意图解析完成')
            break

          case 'todo_list':
            todos.value = data.tasks
            if (data.tasks.length) logs.value.push(`已生成 ${data.tasks.length} 个研究任务`)
            break

          case 'task_status':
            const taskIndex = todos.value.findIndex(t => t.id === data.task_id)
            if (taskIndex !== -1) {
              todos.value[taskIndex].status = data.status as any
            }
            if (data.status === 'executing') {
              logs.value.push(`开始执行任务: ${data.title || data.task_id}`)
            } else if (data.status === 'completed') {
              logs.value.push(`任务完成: ${data.title || data.task_id}`)
            }
            break

          case 'outline':
            outline.value = data.data
            if (data.data.sections.length) logs.value.push('报告目录已更新')
            break

          case 'report_outcome':
            reportOutcome.value = data.status
            status.value = data.status === 'complete' ? '章节写作完成' : data.status === 'partial'
              ? '部分完成，请查看失败或证据不足的章节' : '证据不足，未形成研究结论'
            logs.value.push(status.value)
            break

          case 'section_status': {
            const section = outline.value?.sections.find(item => item.id === data.section_id)
            if (section) section.status = data.status
            status.value = data.status === 'generating' ? `正在写作：${data.title}`
              : `${data.title}：${data.status === 'completed' ? '已完成' : data.status === 'failed' ? '生成失败' : '证据不足'}`
            logs.value.push(status.value)
            break
          }

          case 'report_start':
            if (reportAttempt === null || data.attempt > reportAttempt) {
              reportAttempt = data.attempt
              reportDraftActive = true
              reportDraft.value = ''
            }
            break

          case 'report_chunk':
            if (reportDraftActive && data.attempt === reportAttempt) {
              reportDraft.value += data.content
              if (reportDraft.value.trim()) observeFirstBody()
            }
            break

          case 'report_reset':
            if (data.attempt === reportAttempt) {
              reportDraft.value = ''
              reportDraftActive = false
            }
            break

          case 'final_report':
            clearReportDraft()
            reportContent.value = data.report
            finalReceived = true
            if (typeof data.report === 'string' && data.report.trim()) {
              observeFirstBody()
              void nextTick(() => settleTiming('complete'))
            } else {
              settleTiming('ended_without_report')
            }
            progress.value = 100
            isLoading.value = false
            stopWaitTimer()
            isCompleted = true
            if (reportOutcome.value !== 'partial' && reportOutcome.value !== 'insufficient') {
              status.value = '报告已返回'
            }
            // [S11] CAMEL 审核结束后重置状态，防止 UI 卡在"正在审核中"
            camelStatus.value = null
            logs.value.push(reportOutcome.value === 'partial' || reportOutcome.value === 'insufficient'
              ? status.value : '研究完成')
            break

          case 'done':
            if (!finalReceived) settleTiming('ended_without_report')
            clearReportDraft()
            isLoading.value = false
            if (!isCompleted) status.value = '研究连接已结束'
            isCompleted = true
            // [S11] CAMEL 审核结束后重置状态
            camelStatus.value = null
            retryInfo.value = null
            closeSource()
            break

          case 'error':
            settleTiming('error')
            clearReportDraft()
            error.value = data.detail || data.message || '未知错误'
            status.value = error.value
            isLoading.value = false
            logs.value.push(`错误：${error.value}`)
            // [S11] 研究失败时也要重置 CAMEL 状态
            camelStatus.value = null
            retryInfo.value = null
            isCompleted = true
            closeSource()
            break

          case 'retry':
            retryInfo.value = {
              attempt: data.attempt,
              maxRetries: data.max_retries
            }
            status.value = data.message
            logs.value.push(`⚠️ ${data.message}: ${data.error}`)
            break

          case 'retry_success':
            retryInfo.value = null
            logs.value.push(`✅ ${data.message || '重试成功，继续处理...'}`)
            break

          case 'token_stats':
            tokenStats.value = {
              inputTokens: tokenStats.value.inputTokens + (data.input_tokens || 0),
              outputTokens: tokenStats.value.outputTokens + (data.output_tokens || 0),
              costUsd: tokenStats.value.costUsd + (data.cost_usd || 0),
            }
            break

          // CAMEL 双 Agent 评审事件处理（S11.沙箱-5+6 生产集成）
          case 'camel_progress':
            camelStatus.value = {
              phase: data.phase,
              round: data.round || 1,
              maxRounds: data.max_rounds || 1,
              reviewerScore: null,
              reviewerVerdict: '',
              issuesCount: 0,
            }
            logs.value.push(data.message)
            break

          case 'camel_review_result':
            if (camelStatus.value) {
              camelStatus.value.reviewerScore = data.score
              camelStatus.value.reviewerVerdict = data.verdict
              camelStatus.value.issuesCount = data.issue_count
            }
            logs.value.push(`🔍 第${data.round}轮 Reviewer 审稿完成: ${data.score}/5.0, ${data.issue_count} 条建议`)
            break

          case 'camel_review_complete':
            if (camelStatus.value) {
              camelStatus.value.phase = 'complete'
            }
            logs.value.push(`✅ 第${data.round}轮 Author 修订完成（verdict: ${data.reviewer_verdict}）`)
            break

          case 'l4_fallback':
            logs.value.push(`⚠️ AI 深度审稿遇到问题: ${data.reason || '请稍后重试'}`)
            break

          case 'camel_review_fallback':
            logs.value.push(`⚠️ ${data.message || 'AI 深度审稿暂时不可用'}`)
            break

          // LLM Judge 质量评估事件处理（方向 A v3.0）
          case 'judge_result':
            judgeStatus.value = {
              correctness: data.correctness,
              clarity: data.clarity,
              relevance: data.relevance,
              completeness: data.completeness,
              citation: data.citation,
              weightedTotal: data.weighted_total,
              verdict: data.verdict,
              issues: data.issues || [],
              reasoning: data.reasoning || '',
              judgeStatus: data.judge_status || 'unknown',
              promptVersion: data.prompt_version || '',
            }
            if (data.weighted_total !== null) {
              logs.value.push(
                `📋 质量评估完成: ${data.weighted_total}/5.0 — ${data.verdict}`
              )
            } else {
              logs.value.push(`⚠️ 质量评估失败: ${data.judge_status || 'unknown'}`)
            }
            break
        }
      } catch (e) {
        console.error('解析 SSE 事件失败:', e)
      }
    }

    source.onerror = () => {
      if (activeVersion !== sseVersion || terminated) return
      if (isCompleted) {
        closeSource()
        return
      }
      // Close a failed transport too: EventSource automatically reconnects GETs,
      // which must never silently turn a terminal failure into another run.
      error.value = '连接断开，请重新打开此会话以恢复进度'
      settleTiming('error')
      clearReportDraft()
      status.value = error.value
      isLoading.value = false
      camelStatus.value = null
      retryInfo.value = null
      logs.value.push(error.value)
      closeSource()
    }
  }

  const disconnect = () => {
    settleActiveTiming?.('disconnected')
    reportDraft.value = ''
    stopWaitTimer()
    if (isLoading.value) status.value = '本次连接已断开'
    sseVersion++
    if (eventSource) {
      eventSource.close()
      eventSource = null
    }
    isLoading.value = false
  }

  onUnmounted(() => {
    disconnect()
  })

  return {
    isLoading,
    hasServerActivity,
    progress,
    status,
    reportOutcome,
    elapsedSeconds,
    deliveryTiming,
    intent,
    todos,
    outline,
    reportContent,
    reportDraft,
    error,
    logs,
    retryInfo,
    tokenStats,
    camelStatus,
    judgeStatus,
    startResearch,
    disconnect
  }
}
