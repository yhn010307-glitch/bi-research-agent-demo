<template>
  <div class="research-page" :class="{ 'chat-open': chatOpen }">
    <!-- 中间：研究报告 -->
    <div class="main-content">
      <div class="content-header">
        <div class="content-title" :title="researchTopic">
          <button class="reader-home" @click="goBack" :title="isLoading ? '返回首页；研究会在后台继续' : '返回研究概览'" aria-label="返回研究概览"><svg viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M7 4l-6 6 6 6M2 10h16"/></svg></button>
          <span class="reader-breadcrumb">研究 <span>/</span></span>
          <h2>{{ researchTopic || '研究报告' }}</h2>
        </div>
        <div class="reader-actions">
          <button class="reader-button activity-toggle" :aria-expanded="showLogs" @click="showLogs = !showLogs"><i v-if="isLoading" class="live-dot"></i>动态<span class="activity-count">{{ logs.length }}</span></button>
          <button class="reader-button" :aria-expanded="showInfo" @click="showInfo = !showInfo">目录与用量</button>
          <a v-if="reportContent && sessionId" class="reader-button download-button" :href="reportDownloadUrl" download title="下载 Markdown" aria-label="下载 Markdown"><svg viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M10 2v10m-4-4 4 4 4-4M4 13v4h12v-4"/></svg></a>
          <button class="reader-button qa-toggle" :class="{ selected: chatOpen }" :aria-pressed="chatOpen" @click="chatOpen = !chatOpen"><svg viewBox="0 0 20 20" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M3 3h14v11H7l-4 3z"/></svg>问答</button>
        </div>
      </div>

      <div v-show="showInfo" class="reader-info-popover"><div class="info-popover-header"><span>研究详情</span><button class="reader-button" aria-label="关闭研究详情" @click="showInfo = false">×</button></div><StatusPanel ref="statusPanelRef" :sessionId="sessionId" :tokenStats="tokenStats" :progress="progress" :isLoading="isLoading" :status="status" :reportOutcome="reportOutcome" :elapsedSeconds="elapsedSeconds" :camelStatus="camelStatus" :judgeStatus="judgeStatus" :outline="outline" /><TimingExport :sessionId="sessionId" /></div>

      <div class="logs-section" v-show="showLogs && logs.length">
        <ul class="logs-list">
          <li v-for="(log, index) in logs" :key="index" class="log-item">
            <span class="log-dot"></span>
            <span class="log-message">{{ log }}</span>
          </li>
        </ul>
      </div>

      <div class="content-body">
        <div v-if="error" class="error-card" role="alert">
          <p>{{ error }}</p>
        </div>

        <div v-else-if="isLoading && reportDraft" class="report-section report-draft" aria-label="正在生成的报告草稿">
          <div class="report-caption"><span>正在生成 · 尚未保存</span><span>{{ reportDraft.length.toLocaleString() }} 字符</span></div>
          <div class="markdown-content" v-html="renderedDraft"></div>
        </div>

        <div v-else-if="reportContent" class="report-section">
          <div class="report-caption"><span>RESEARCH REPORT</span><span>{{ reportContent.length.toLocaleString() }} 字符</span></div>

          <p v-if="fusionError || previewValidationError" class="error-card" role="alert">{{ fusionError || previewValidationError }}</p>

          <!-- 选中文字后弹出统一修订工具栏（v4.0 Intent-driven UX） -->
          <div
            v-if="showFusionToolbar"
            class="fusion-toolbar unified"
            :style="{ top: toolbarY + 'px', left: toolbarX + 'px' }"
          >
            <!-- 已选中文本预览 -->
            <div class="selected-context">
              <span class="selected-label">已选中:</span>
              <span class="selected-text">{{ truncateSelectedText }}</span>
            </div>

            <!-- 统一指令输入组 -->
            <div class="revision-input-group">
              <input
                v-model="userRevisionInstruction"
                type="text"
                class="revision-input"
                placeholder="输入修改指令，例：语气更学术 / 补充最新数据 / 缩写这段"
                @keyup.enter="handleUnifiedRevision"
                @keyup.esc="cancelSelection"
                :disabled="fusionProcessing"
              />
              <button
                class="revision-btn"
                @click="handleUnifiedRevision"
                :disabled="fusionProcessing || !userRevisionInstruction.trim()"
              >
                <svg v-if="fusionProcessing" class="spinner" viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2">
                  <circle cx="12" cy="12" r="10" stroke-dasharray="60" stroke-dashoffset="20"/>
                </svg>
                <svg v-else viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2">
                  <path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z"/>
                </svg>
                {{ fusionProcessing ? '修订中...' : 'AI 修订' }}
              </button>
            </div>
          </div>

          <!-- 提示选中文字 -->
          <div class="selection-hint" v-if="!showFusionToolbar && !fusionMode && !fusionWarn">
            <span class="hint-text">选中报告中的任意文字，上方将出现「AI 修订」指令框</span>
          </div>

          <!-- teacherC fix: 跨段选区警告 -->
          <div v-if="fusionWarn" class="fusion-warn-bar">
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/>
              <line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>
            </svg>
            <span>{{ fusionWarn }}</span>
          </div>

          <div
            ref="reportElement"
            class="markdown-content"
            :class="{ 'preview-mode': previewData?.status === 'pending' }"
            v-html="previewData?.status === 'pending' ? previewReportContent : renderedContent"
            @mouseup="handleTextSelection"
          ></div>

          <!-- 预览确认栏 -->
          <div v-if="previewData?.status === 'pending' && hydeStatus !== 'idle'" class="preview-confirm-bar">
            <span class="preview-hint">
              <svg v-if="hydeStatus === 'generating'" class="spinner" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2">
                <circle cx="12" cy="12" r="10" stroke-dasharray="60" stroke-dashoffset="20"/>
              </svg>
              <svg v-else-if="hydeStatus === 'done'" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/>
                <circle cx="12" cy="12" r="3"/>
              </svg>
              <svg v-else viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2">
                <circle cx="12" cy="12" r="10"/>
                <path d="M12 8v4M12 16h.01"/>
              </svg>
              <span v-if="hydeStatus === 'generating' && hydeSubStatus === 'locating'">正在定位章节内容...</span>
              <span v-else-if="hydeStatus === 'generating' && hydeSubStatus === 'rendering'">正在生成差异对比...</span>
              <span v-else-if="hydeStatus === 'generating'">正在生成融合预览，请稍等...</span>
              <span v-else-if="hydeStatus === 'error'">⚠️ 融合失败，请重新发起</span>
              <span v-else>划掉的内容将被替换，确认后生效</span>
            </span>
            <button class="preview-accept-btn" @click="acceptPreview" :disabled="fusionProcessing || hydeStatus === 'generating' || !!previewValidationError">
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.5">
                <path d="M20 6L9 17l-5-5"/>
              </svg>
              确认应用
            </button>
            <button class="preview-reject-btn" @click="rejectPreview">
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.5">
                <path d="M18 6L6 18M6 6l12 12"/>
              </svg>
              取消
            </button>
          </div>
        </div>

        <div v-else class="waiting-card">
          <svg class="waiting-icon" viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="1.2"><rect x="7" y="3" width="18" height="26" rx="3"/><path d="M12 10h8M12 16h8M12 22h4"/></svg>
          <p>{{ isLoading ? (status || '正在研究，请稍候...') : '暂无研究报告' }}</p>
          <span v-if="isLoading" class="waiting-note">可以返回其他研究，当前任务会继续进行。</span>
        </div>
      </div>
    </div>

    <!-- 右侧流式会话面板 -->
    <div v-if="reportContent || sessionId" v-show="chatOpen" class="right-panel">
      <button class="close-chat" aria-label="收起报告问答" @click="chatOpen = false"><svg viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.4"><path d="m5 5 10 10M15 5 5 15"/></svg></button>
      <StreamingChat
        :sessionId="sessionId"
        :sessionTopic="researchTopic"
        :fusionMode="fusionMode"
        :selectedText="selectedText"
        :fusionProcessing="fusionProcessing"
        @fusionConfirm="confirmFusion"
        @cancelFusion="handleCancelFusion"
        @upgradeToFusion="handleUpgradeToFusion"
        @usageChanged="refreshSessionStats"
        ref="chatPanelRef"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, nextTick, onMounted, onUnmounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { marked } from 'marked'
import { sanitizeMarkdownHtml } from '@/utils/markdown'
import { useResearch } from '@/composables/useResearch'
import StatusPanel from '@/components/StatusPanel.vue'
import TimingExport from '@/components/TimingExport.vue'
import StreamingChat from '@/components/StreamingChat.vue'

// ============================================================================
// 融合调试日志：写入 backend/logs/bi_fusion_debug_{date}.log
// ============================================================================
const _fusionLogBuffer: string[] = []

async function fusionLog(phase: string, message: string, detail: string = '') {
  const entry = `${new Date().toISOString().replace('T', ' ').slice(0, 19)} | FUSION | ${phase} | ${message}${detail ? ' | detail=' + detail.slice(0, 500) : ''}`
  _fusionLogBuffer.push(entry)
  await _flushFusionLogs()
}

async function _flushFusionLogs() {
  if (_fusionLogBuffer.length === 0) return
  const lines = _fusionLogBuffer.splice(0)
  try {
    await fetch('/api/fusion-log', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phase: 'BATCH', message: lines.join('\n') }),
    })
  } catch (_) { /* 日志失败不影响主流程 */ }
}

const route = useRoute()
const router = useRouter()
const emit = defineEmits<{ (event: 'session-updated'): void }>()

const researchTopic = ref('')
const searchScope = ref('all')
const showLogs = ref(false)
const showInfo = ref(false)
const chatOpen = ref(typeof window === 'undefined' || !window.matchMedia ? true : window.matchMedia('(min-width: 1101px)').matches)

const {
  isLoading,
  hasServerActivity,
  progress,
  status,
  reportOutcome,
  elapsedSeconds,
  outline,
  reportContent,
  reportDraft,
  error,
  logs,
  tokenStats,
  camelStatus,
  judgeStatus,
  startResearch
} = useResearch()

// Refresh the shared history only at a start/terminal or saved-report boundary.
// Vue batches synchronous state changes, so one final report needs one read.
watch([isLoading, reportOutcome, error, reportContent, hasServerActivity], ([loading, , , , active], previous) => {
  if ((loading && (!previous?.[0] || (active && !previous?.[4]))) || !loading) emit('session-updated')
})

// Stage 8: 三区域布局 - 会话 ID 和聊天面板引用
// 优先从 URL 路由参数读取，fallback 到 sessionStorage
const sessionId = computed(() => {
  const routeId = route.params.id as string
  if (routeId) return routeId
  const stored = sessionStorage.getItem('currentResearch')
  if (stored) {
    try {
      const data = JSON.parse(stored)
      return data.sessionId || data.id || ''
    } catch {
      return ''
    }
  }
  return ''
})
const chatPanelRef = ref<InstanceType<typeof StreamingChat> | null>(null)
// Like GPT Researcher's report paths, download the saved server artifact via
// HTTP. Revision previews and unsaved stream chunks never become this source.
const reportDownloadUrl = computed(() => sessionId.value
  ? `/api/research/report/${encodeURIComponent(sessionId.value)}/download` : '')
const statusPanelRef = ref<InstanceType<typeof StatusPanel> | null>(null)
function refreshSessionStats() {
  void statusPanelRef.value?.refreshSession()
}

const renderedContent = computed(() => {
  if (!reportContent.value) return ''
  return sanitizeMarkdownHtml(marked.parse(reportContent.value, { renderer }) as string)
})

const renderedDraft = computed(() => {
  if (!reportDraft.value) return ''
  return sanitizeMarkdownHtml(marked.parse(reportDraft.value, { renderer }) as string)
})

const goBack = () => {
  router.push('/')
}

// 撤销历史
const revisionHistory = ref<string[]>([])
const MAX_HISTORY = 20

function pushHistory() {
  if (reportContent.value) {
    revisionHistory.value.push(reportContent.value)
    if (revisionHistory.value.length > MAX_HISTORY) {
      revisionHistory.value.shift()
    }
  }
}

async function undoRevision() {
  const previous = revisionHistory.value[revisionHistory.value.length - 1]
  if (!previous) return
  const saved = await persistReport(previous)
  if (saved === null) return
  revisionHistory.value.pop()
  reportContent.value = saved
}

// 调用后端 HyDE API 生成重构后的内容
async function callHydeApi(
  mode: 'replace' | 'fusion',
  userQuestion: string,
  originalParagraph: string
): Promise<string> {
  const endpoint =
    mode === 'replace'
      ? '/api/section/paragraph-replace'
      : '/api/section/paragraph-fusion'

  fusionLog('HYDE', 'START', `mode=${mode} | endpoint=${endpoint} | inst_len=${userQuestion.length} | para_len=${originalParagraph.length}`)

  const reportLang = detectLanguage(reportContent.value)
  const chat = chatPanelRef.value
  const history =
    chat && typeof (chat as any).getMessages === 'function'
      ? (chat as any).getMessages().map((m: any) => ({ role: m.role, content: m.content }))
      : []

  fusionLog('HYDE', 'REQUEST', `lang=${reportLang} | history_msgs=${history.length}`)

  const res = await fetch(endpoint, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      user_question: userQuestion,
      original_paragraph: originalParagraph,
      report_language: reportLang,
      conversation_history: history,
      session_id: sessionId.value,
    }),
  }).finally(refreshSessionStats)

  fusionLog('HYDE', 'RESPONSE', `status=${res.status}`)
  if (!res.ok) {
    fusionLog('HYDE', 'ERROR', `HTTP ${res.status}`)
    throw new Error(`HyDE API error: ${res.status}`)
  }
  const data = await res.json()
  const revisedContent = data.revised_content as string
  fusionLog('HYDE', 'OK', `revised_len=${revisedContent.length} | preview=${revisedContent.slice(0, 80)}`)
  return revisedContent
}

// 融合功能
const showFusionToolbar = ref(false)
const toolbarX = ref(0)
const toolbarY = ref(0)
const selectedText = ref('')
const reportElement = ref<HTMLElement | null>(null)
// Keep the selected original text and its document snapshot when toolbar/chat takes focus.
const pendingTarget = ref('')
const pendingReportSnapshot = ref<string | null>(null)
let revisionVersion = 0
const fusionMode = ref<'replace' | 'fusion' | null>(null)  // null=普通会话, 'replace'=HyDE替换, 'fusion'=HyDE融合
const fusionError = ref('')
const fusionWarn = ref('')  // 前端校验警告（跨段选区拦截）
const fusionProcessing = ref(false)  // 融合处理中（HyDE API 调用中）
// 统一修订指令（v4.0 Intent-driven UX）
const userRevisionInstruction = ref('')

const truncateSelectedText = computed(() => {
  const text = selectedText.value || pendingTarget.value
  if (!text) return ''
  return text.length > 30 ? text.slice(0, 30) + '...' : text
})

// 统一修订：用户输入指令 → 调用 /api/section/revise-unified → 复用已有 Diff 预览管线
async function handleUnifiedRevision() {
  const instruction = userRevisionInstruction.value.trim()
  if (!instruction || fusionProcessing.value) return

  const target = pendingTarget.value || selectedText.value
  if (!target) {
    fusionError.value = '请先在报告中选中要修改的文字'
    return
  }

  const locateResult = locateInReport(target)
  if (!locateResult) return
  const snapshot = reportContent.value
  const version = ++revisionVersion

  // 锁定选中文本，清空工具栏
  pendingTarget.value = target
  showFusionToolbar.value = false
  fusionMode.value = null  // 统一模式，不需要区分 replace/fusion
  userRevisionInstruction.value = ''
  window.getSelection()?.removeAllRanges()

  fusionProcessing.value = true
  hydeStatus.value = 'generating'
  hydeSubStatus.value = 'locating'
  fusionError.value = ''
  previewData.value = {
    target,
    revised: '',
    status: 'pending',
    foundText: locateResult.foundText,
    reportContentSnapshot: snapshot,
  }
  scrollToDiffBlock()

  try {
    const res = await fetch('/api/section/revise-unified', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        user_instruction: instruction,
        target_paragraph: target,
        context_before: '',
        session_id: sessionId.value,
      }),
    })
    fusionLog('UNIFIED', 'RESPONSE', `status=${res.status}`)
    if (!res.ok) throw new Error(`API ${res.status}`)

    const data = await res.json()
    if (version !== revisionVersion) return
    if (snapshot !== reportContent.value) throw new Error('报告内容已变化，请重新选择原文后再试')
    const revisedContent = data.revised_content as string
    fusionLog('UNIFIED', 'OK', `revised_len=${revisedContent.length}`)

    hydeSubStatus.value = 'rendering'
    previewData.value = {
      target,
      revised: revisedContent,
      status: 'pending',
      foundText: locateResult.foundText,
      reportContentSnapshot: snapshot,
    }
    hydeStatus.value = 'done'
    hydeSubStatus.value = null
    scrollToDiffBlock()
  } catch (e: any) {
    if (version !== revisionVersion) return
    hydeStatus.value = 'error'
    hydeSubStatus.value = null
    fusionError.value = '修订失败：' + (e.message || '未知错误')
    fusionLog('UNIFIED', 'ERROR', String(e))
    previewData.value = null
  } finally {
    if (version === revisionVersion) fusionProcessing.value = false
    refreshSessionStats()
  }
}

function cancelSelection() {
  showFusionToolbar.value = false
  selectedText.value = ''
  pendingTarget.value = ''
  pendingReportSnapshot.value = null
  userRevisionInstruction.value = ''
  fusionWarn.value = ''
}

function handleTextSelection() {
  const selection = window.getSelection()
  const text = selection?.toString() || ''
  if (!selection || selection.rangeCount !== 1 || !text.trim()) {
    cancelSelection()
    return
  }
  const range = selection.getRangeAt(0)
  const container = reportElement.value
  if (!container || !container.contains(range.startContainer) || !container.contains(range.endContainer)) {
    cancelSelection()
    return
  }
  if (fusionProcessing.value || previewData.value) {
    cancelSelection()
    fusionWarn.value = '请先确认或取消当前修订，再选择新的原文'
    return
  }
  if (!searchInReport(text, reportContent.value)) {
    cancelSelection()
    fusionWarn.value = locationFailure(text, reportContent.value)
    return
  }

  const rect = range.getBoundingClientRect()
  const scrollTop = window.scrollY || document.documentElement.scrollTop
  const scrollLeft = window.scrollX || document.documentElement.scrollLeft

  const tbWidth = 200
  let x = rect.left + scrollLeft + rect.width / 2 - tbWidth / 2
  let y = rect.bottom + scrollTop + 8

  x = Math.max(scrollLeft + 8, Math.min(x, scrollLeft + window.innerWidth - tbWidth - 8))
  if (y > scrollTop + window.innerHeight - 60) {
    y = rect.top + scrollTop - 48
  }

  selectedText.value = text
  toolbarX.value = x
  toolbarY.value = y
  showFusionToolbar.value = true
  fusionError.value = ''
  fusionWarn.value = ''

  pendingTarget.value = text
  pendingReportSnapshot.value = reportContent.value

  fusionLog('SELECT', 'TEXT', `len=${text.length}`)
}


// 语言检测
function detectLanguage(text: string): 'zh' | 'en' {
  const cjk = (text.match(/[\u4e00-\u9fff\u3040-\u309f\u30a0-\u30ff]/g) || []).length
  const alpha = (text.match(/[a-zA-Z]/g) || []).length
  return cjk > alpha ? 'zh' : 'en'
}


// marked renderer 配置
const renderer = new marked.Renderer()
renderer.html = (t: string) => t  // 保留 inline HTML 原样输出

type HydeStatus = 'idle' | 'generating' | 'done' | 'error' | 'timeout'
const hydeStatus = ref<HydeStatus>('idle')
type HydeSubStatus = 'locating' | 'rendering' | null
const hydeSubStatus = ref<HydeSubStatus>(null)

// 预览态（含定位结果，避免重复搜索）
const previewData = ref<{
  target: string
  revised: string
  status: 'pending' | 'applied'
  foundText?: string
  reportContentSnapshot?: string  // Exact document used to locate the original selection.
} | null>(null)

type ReportMatch = { startIndex: number; endIndex: number; foundText: string }

// A rendered selection is usable only when it maps to one exact source span.
// Rich text/source range mapping is not implemented: do not guess around markup.
function searchInReport(target: string, source: string): ReportMatch | null {
  if (!target.trim()) return null
  const startIndex = source.indexOf(target)
  if (startIndex === -1 || source.indexOf(target, startIndex + 1) !== -1) return null
  return { startIndex, endIndex: startIndex + target.length, foundText: target }
}

function locationFailure(target: string, source: string): string {
  return target && source.includes(target)
    ? '选中文字在报告中重复，无法确定修改位置，请调整选区后再试'
    : '选区无法与 Markdown 原文精确对应，格式或跨段选区暂不能自动映射，请调整选区后再试'
}

function rejectRevision(message: string) {
  fusionError.value = message
  previewData.value = null
  hydeStatus.value = 'error'
  hydeSubStatus.value = null
}

function locateInReport(target: string): ReportMatch | null {
  if (pendingReportSnapshot.value === null || pendingReportSnapshot.value !== reportContent.value) {
    rejectRevision('报告内容已变化或选区未记录，请重新选择报告原文后再试')
    return null
  }
  const match = searchInReport(target, reportContent.value)
  if (!match) rejectRevision(locationFailure(target, reportContent.value))
  return match
}

const previewValidationError = computed(() => {
  const pd = previewData.value
  if (!pd) return ''
  if (pd.reportContentSnapshot === undefined || pd.reportContentSnapshot !== reportContent.value) {
    return '报告内容已变化，请取消预览并重新选择原文后再试'
  }
  if (!pd.foundText || pd.foundText !== pd.target || !searchInReport(pd.foundText, reportContent.value)) {
    return locationFailure(pd.foundText || '', reportContent.value)
  }
  return ''
})


// 预览渲染：直接用 previewData 里存好的行号，不再重复搜索
// 修复 v2：改用字符级 startIdx/endIdx 精确替换，彻底消灭"原文重影"bug
const previewReportContent = computed(() => {
  if (!previewData.value || previewData.value.status !== 'pending') return ''

  const revised = previewData.value.revised
  const fullReport = reportContent.value

  // 占位阶段：HyDE 还在生成，不做 diff
  if (hydeStatus.value === 'generating' || fusionProcessing.value || previewValidationError.value) {
    fusionLog('PREVIEW', 'PLACEHOLDER', 'hyde generating, return original')
    return sanitizeMarkdownHtml(marked.parse(fullReport, { renderer }) as string)
  }

  // 没有定位结果：直接返回原报告
  const match = searchInReport(previewData.value.foundText || '', fullReport)
  if (!match) {
    return sanitizeMarkdownHtml(marked.parse(fullReport, { renderer }) as string)
  }

  const { foundText, startIndex: startIdx, endIndex: endIdx } = match

  // 把 foundText 和 revised 分别用 marked 渲染成干净 HTML
  const cleanRenderer = new marked.Renderer()
  cleanRenderer.html = (t: string) => t
  const oldHtml = marked.parse(foundText, { renderer: cleanRenderer }) as string
  const revisedBody = revised.trim()
  const newHtml = marked.parse(revisedBody, { renderer: cleanRenderer }) as string

  // 构建区块级（Block-level）Diff HTML，彻底放弃行内词语级 Diff
  // marked 在解析包含完整 HTML 块的字符串时会原样输出，不破坏结构
  const diffBlock = `<div class="diff-outer-container">
  <div class="diff-block-section diff-old-section">
    <div class="diff-badge old-badge">修改前</div>
    <div class="diff-content-wrapper">${oldHtml}</div>
  </div>
  <div class="diff-block-section diff-new-section">
    <div class="diff-badge new-badge">修改后</div>
    <div class="diff-content-wrapper">${newHtml}</div>
  </div>
</div>`

  // 字符级替换：精确截取并替换，原文被完整消耗，不会残留在报告里
  // 【关键修复】：前后强制加 '\n\n'，让 marked 把它当作独立 HTML 块处理，不破坏结构
  const previewSource = fullReport.slice(0, startIdx) + '\n\n' + diffBlock + '\n\n' + fullReport.slice(endIdx)

  fusionLog('PREVIEW', 'DONE', `replace=[${startIdx}:${endIdx}] foundText_len=${foundText.length} | revised_len=${revised.length}`)
  return sanitizeMarkdownHtml(marked.parse(previewSource, { renderer }) as string)
})

// 确认融合：用户点「应用到报告」→ 调 HyDE API 生成重构内容 → 预览
const confirmFusion = async (rawUserMessage: string) => {
  if (fusionProcessing.value) return
  if (!rawUserMessage && !selectedText.value) {
    fusionError.value = '缺少修正指令或未选中段落'
    return
  }

  // 优先用 pendingTarget（toolbar 点击时锁定的选中文本）
  const target = pendingTarget.value || selectedText.value
  if (!target) {
    rejectRevision('请先在报告正文中选中要修改的原文')
    return
  }
  const locateResult = locateInReport(target)
  if (!locateResult) return
  const snapshot = reportContent.value
  const version = ++revisionVersion
  fusionLog('FUSION', 'STEP2_LOCATE_OK', `foundText=${locateResult.foundText.slice(0, 60)}`)

  // 提取用户最新指令
  const userInstruction = rawUserMessage
    .replace(/^\[.*?\]\s*/, '')
    .replace(/^\[.*?\]\s*/g, '')
    .trim()
  fusionLog('FUSION', 'STEP3_INSTR', `inst_len=${userInstruction.length} | preview=${userInstruction.slice(0, 80)}`)

  // 调 HyDE API
  const mode = fusionMode.value || 'replace'
  fusionProcessing.value = true
  hydeStatus.value = 'generating'
  hydeSubStatus.value = 'locating'
  try {
    fusionError.value = ''
    previewData.value = {
      target,
      revised: '',
      status: 'pending',
      foundText: locateResult.foundText,
      reportContentSnapshot: snapshot,
    }
    scrollToDiffBlock()
    fusionLog('FUSION', 'STEP4_HYDE_START', `mode=${mode}`)
    const revised = await callHydeApi(mode, userInstruction, target)
    if (version !== revisionVersion) return
    if (snapshot !== reportContent.value) throw new Error('报告内容已变化，请重新选择原文后再试')
    hydeSubStatus.value = 'rendering'
    fusionLog('FUSION', 'STEP5_HYDE_OK', `revised_len=${revised.length} | preview=${revised.slice(0, 80)}`)
    previewData.value = {
      target,
      revised,
      status: 'pending',
      foundText: locateResult.foundText,
      reportContentSnapshot: snapshot,
    }
    hydeStatus.value = 'done'
    hydeSubStatus.value = null
    scrollToDiffBlock()
  } catch (e: any) {
    if (version !== revisionVersion) return
    hydeStatus.value = 'error'
    hydeSubStatus.value = null
    fusionError.value = '融合失败：' + (e.message || '未知错误')
    fusionLog('FUSION', 'STEP5_ERROR', String(e))
    previewData.value = null
    fusionMode.value = null
  } finally {
    if (version === revisionVersion) fusionProcessing.value = false
  }
}

async function applyRevision() {
  const pd = previewData.value
  if (!pd) {
    fusionLog('APPLY', 'SKIP', 'previewData is null')
    return
  }
  const revised = pd.revised
  if (hydeStatus.value === 'generating' || fusionProcessing.value) {
    fusionError.value = '融合预览尚未生成完成，请稍等...'
    fusionLog('APPLY', 'REJECTED', 'placeholder not ready')
    return
  }

  if (previewValidationError.value) {
    fusionError.value = previewValidationError.value
    return
  }
  const match = searchInReport(pd.foundText || '', reportContent.value)
  if (!match) {
    fusionError.value = locationFailure(pd.foundText || '', reportContent.value)
    return
  }
  const { foundText, startIndex: startIdx, endIndex: endIdx } = match

  fusionLog('APPLY', 'BEFORE', `replace=[${startIdx}:${endIdx}] | foundText_len=${foundText.length} | revised_len=${revised.length}`)

  // 直接在 markdown 字符串上做字符级替换
  const updated = reportContent.value.slice(0, startIdx) + revised + reportContent.value.slice(endIdx)
  const saved = await persistReport(updated)
  if (saved === null) return
  pushHistory()
  reportContent.value = saved

  fusionLog('APPLY', 'DONE', `report_len=${reportContent.value.length}`)
  selectedText.value = ''
  pendingTarget.value = ''
  pendingReportSnapshot.value = null
  previewData.value = null
  hydeStatus.value = 'idle'
  fusionMode.value = null
}

// 预览 diff 块出现后自动滚动到该位置
function scrollToDiffBlock() {
  nextTick(() => {
    const el = document.getElementById('fusion-preview-anchor')
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'start' })
    }
  })
}

// 持久化报告到数据库（每次确认修订或取消时都写回）
async function persistReport(content = reportContent.value): Promise<string | null> {
  try {
    const response = await fetch('/api/report/update', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        session_id: sessionId.value,
        content,
      }),
    })
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    // Display/download the exact canonical text and outline accepted by the server.
    const result = typeof response.json === 'function' ? await response.json() : {}
    const saved = typeof result.content === 'string' ? result.content : content
    if (result.outline && Array.isArray(result.outline.sections)) outline.value = result.outline
    if ('report_outcome' in result) reportOutcome.value = result.report_outcome ?? null
    // The backend invalidates scores for changed text. Reflect that exact
    // result in this live page as well as after a later database reload.
    if (saved !== reportContent.value) judgeStatus.value = null
    fusionError.value = ''
    return saved
  } catch (e) {
    fusionError.value = `报告保存失败，修改尚未应用：${e instanceof Error ? e.message : String(e)}`
    logs.value.push(fusionError.value)
    return null
  } finally {
    refreshSessionStats()
  }
}

function acceptPreview() {
  fusionLog('APPLY', 'CLICK_ACCEPT', `hydeStatus=${hydeStatus.value}`)
  if (!previewData.value) return
  if (hydeStatus.value === 'generating') {
    fusionError.value = '融合预览尚未生成完成，请稍等...'
    fusionLog('APPLY', 'REJECTED_GENERATING', 'user clicked accept while HyDE still generating')
    return
  }
  if (hydeStatus.value === 'error') {
    fusionError.value = '融合失败，请重新发起融合'
    fusionLog('APPLY', 'REJECTED_ERROR', `hydeStatus=${hydeStatus.value}`)
    return
  }
  void applyRevision()
}

function rejectPreview() {
  revisionVersion++
  fusionProcessing.value = false
  previewData.value = null
  cancelSelection()
  hydeStatus.value = 'idle'
}

const handleCancelFusion = () => {
  revisionVersion++
  fusionMode.value = null
  selectedText.value = ''
  pendingTarget.value = ''
  pendingReportSnapshot.value = null
  fusionError.value = ''
  fusionProcessing.value = false
  previewData.value = null
  hydeStatus.value = 'idle'
  userRevisionInstruction.value = ''
  showFusionToolbar.value = false
}

// 升级融合：用户点「升级融合」→ 调 HyDE API 直接生成重构内容 → 预览
const handleUpgradeToFusion = async (mode: 'replace' | 'fusion', aiContent: string) => {
  if (!aiContent || fusionProcessing.value) return
  const target = pendingTarget.value || selectedText.value
  if (!target) {
    rejectRevision('请先在报告正文中选中要修改的原文，再使用升级替换或升级融合')
    return
  }
  const locateResult = locateInReport(target)
  if (!locateResult) return
  const snapshot = reportContent.value
  const version = ++revisionVersion

  // 从聊天历史提取用户指令
  const chat = chatPanelRef.value
  const history =
    chat && typeof (chat as any).getMessages === 'function'
      ? (chat as any).getMessages()
      : []
  const userMsgs = history.filter((m: any) => m.role === 'user')
  const lastUserMsg = userMsgs.length > 0
    ? userMsgs[userMsgs.length - 1].content.replace(/^\[.*?\]\s*/, '').trim()
    : aiContent
  fusionLog('UPGRADE', 'STEP1_HIST', `user_msg=${lastUserMsg.slice(0, 60)}`)

  fusionLog('UPGRADE', 'STEP3_LOCATE', `found=${locateResult.foundText.slice(0, 60)}`)

  try {
    fusionError.value = ''
    fusionProcessing.value = true
    hydeStatus.value = 'generating'
    hydeSubStatus.value = 'locating'
    previewData.value = {
      target: locateResult.foundText,
      revised: '',
      status: 'pending',
      foundText: locateResult.foundText,
      reportContentSnapshot: snapshot,
    }
    scrollToDiffBlock()

    const revised = await callHydeApi(mode, lastUserMsg, locateResult.foundText)
    if (version !== revisionVersion) return
    if (snapshot !== reportContent.value) throw new Error('报告内容已变化，请重新选择原文后再试')
    hydeSubStatus.value = 'rendering'
    fusionLog('UPGRADE', 'STEP4_HYDE_OK', `revised_len=${revised.length}`)
    previewData.value = {
      target: locateResult.foundText,
      revised,
      status: 'pending',
      foundText: locateResult.foundText,
      reportContentSnapshot: snapshot,
    }
    hydeStatus.value = 'done'
    hydeSubStatus.value = null
    fusionMode.value = null
    scrollToDiffBlock()
  } catch (e: any) {
    if (version !== revisionVersion) return
    hydeStatus.value = 'error'
    hydeSubStatus.value = null
    fusionError.value = '升级融合失败：' + (e.message || '未知错误')
    fusionLog('UPGRADE', 'STEP4_ERR', String(e))
    previewData.value = null
    fusionMode.value = null
  } finally {
    if (version === revisionVersion) fusionProcessing.value = false
  }
}

async function loadExistingReport(sessionId: string) {
  try {
    isLoading.value = true
    logs.value = ['正在加载研究报告...']
    const res = await fetch(`/sessions/${sessionId}`)
    if (!res.ok) throw new Error('加载失败')
    const data = await res.json()
    if ('report_outcome' in data) reportOutcome.value = data.report_outcome ?? null
    if (data.report?.content) {
      reportContent.value = data.report.content
    }
    if (data.session?.topic) {
      researchTopic.value = data.session.topic
      searchScope.value = data.session.search_scope || 'all'
    }
    if (['failed', 'cancelled'].includes(data.session?.status)) {
      error.value = data.session.error_message || '研究已失败或取消，请创建新会话重试'
    }
    if (data.report?.outline) {
      outline.value = data.report.outline
    }
    if (!data.report?.outline) {
      const wmRes = await fetch('/memory/working/get', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sessionId, category: 'outline' })
      })
      if (wmRes.ok) {
        const wmData = await wmRes.json()
        if (wmData.memories?.length) {
          try {
            outline.value = JSON.parse(wmData.memories[0].content)
          } catch { /* ignore */ }
        }
      }
    }
    logs.value = ['报告加载完成']
    if (data.review?.message) {
      status.value = data.review.message
      logs.value.push(data.review.message)
    }
  } catch (e: any) {
    error.value = '加载研究报告失败：' + (e.message || '未知错误')
    logs.value = ['加载失败']
  } finally {
    isLoading.value = false
  }
}

let viewActive = true
function normalizeSourceUrls(value: unknown): string[] {
  return (Array.isArray(value) ? value : typeof value === 'string' ? [value] : [])
    .filter((url): url is string => typeof url === 'string').map(url => url.trim()).filter(Boolean)
}
onMounted(async () => {
  window.addEventListener('keydown', handleKeydown)

  const topicFromUrl = route.query.topic as string
  const scopeFromUrl = route.query.scope as string
  const routeId = route.params.id as string

  if (!routeId) return

  // 加载会话信息，判断状态
  const saved = sessionStorage.getItem('currentResearch')
  let savedData = null
  try {
    const parsed = saved ? JSON.parse(saved) : null
    if ((parsed?.sessionId || parsed?.id) === routeId) savedData = parsed
  } catch { /* A malformed or unrelated saved session cannot select this run. */ }

  // 从 URL params 读取 sessionId，加载已有会话
  researchTopic.value = topicFromUrl ? topicFromUrl
    : (savedData?.topic || '研究报告')
  searchScope.value = scopeFromUrl || savedData?.searchScope || 'all'
  let sourceUrls = route.query.source_urls !== undefined
    ? normalizeSourceUrls(route.query.source_urls) : normalizeSourceUrls(savedData?.sourceUrls)

  // 先尝试从 DB 加载已有会话
  let sessionStatus = ''
  try {
    const res = await fetch(`/sessions/${routeId}`)
    if (!viewActive) return
    if (!res.ok) {
      error.value = res.status === 404 ? '会话不存在，请返回首页创建研究' : `获取会话失败：HTTP ${res.status}`
      return
    }
    if (res.ok) {
      const data = await res.json()
      if (!viewActive) return
      sessionStatus = data.session?.status || ''
      if ('source_urls' in data) sourceUrls = normalizeSourceUrls(data.source_urls)
      if ('report_outcome' in data) reportOutcome.value = data.report_outcome ?? null
      if (data.session?.topic) {
        researchTopic.value = data.session.topic
        searchScope.value = data.session.search_scope || 'all'
      }
      if (data.report?.content && sessionStatus === 'completed') {
        reportContent.value = data.report.content
        outline.value = data.report?.outline || null
        isLoading.value = false
        logs.value = ['报告加载完成']
        if (data.review?.message) {
          status.value = data.review.message
          logs.value.push(data.review.message)
        }
        console.log('[Research] DB report loaded len=' + data.report.content.length)
        fusionLog('INIT', 'DB_LOADED', `routeId=${routeId} | report_len=${data.report.content.length} | first_60=${data.report.content.slice(0, 60)}`)
        return
      }
    }
  } catch (e) {
    if (!viewActive) return
    error.value = `获取会话失败：${e instanceof Error ? e.message : String(e)}`
    return
  }

  // 会话存在但未完成或无报告：继续 SSE 流（传入 routeId 以确保 SSE 连接到正确的会话）
  if (sessionStatus === 'running' || sessionStatus === 'created' || !sessionStatus) {
    let timingOrigin = savedData?.deliveryTimingOrigin
    // Consume only once: a later reopen must measure connection/replay wait.
    if (timingOrigin) {
      delete savedData.deliveryTimingOrigin
      try {
        sessionStorage.setItem('currentResearch', JSON.stringify(savedData))
      } catch {
        // Without one-time consumption, do not label a later reopen as new.
        timingOrigin = undefined
      }
    }
    if (timingOrigin) {
      startResearch(researchTopic.value, searchScope.value, routeId, sourceUrls, timingOrigin)
    } else {
      startResearch(researchTopic.value, searchScope.value, routeId, sourceUrls)
    }
  } else {
    // 其他状态（completed but no content, failed, etc）：加载已有
    await loadExistingReport(routeId)
  }
})

onUnmounted(() => {
  viewActive = false
  revisionVersion++
  window.removeEventListener('keydown', handleKeydown)
})

function handleKeydown(e: KeyboardEvent) {
  if ((e.ctrlKey || e.metaKey) && e.key === 'z' && !e.shiftKey) {
    e.preventDefault()
    undoRevision()
  }
}
</script>

<style scoped>
/* ===================== 三栏布局 ===================== */
.research-page {
  display: flex;
  height: 100vh;
  background: #f8fafc;
  overflow: hidden;
}

.left-panel {
  width: 220px;
  min-width: 200px;
  max-width: 260px;
  display: flex;
  flex-direction: column;
  background: #ffffff;
  border-right: 1px solid #e5e7eb;
  overflow: hidden;
}

.panel-header {
  padding: 12px 12px 0;
}

.back-btn {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 12px;
  background: transparent;
  border: 1px solid rgba(148, 163, 184, 0.3);
  border-radius: 10px;
  color: #64748b;
  font-size: 13px;
  font-weight: 500;
  width: fit-content;
  transition: all 0.2s;
}

.back-btn:hover:not(:disabled) {
  background: rgba(59, 130, 246, 0.08);
  border-color: #3b82f6;
  color: #3b82f6;
}

.back-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.main-content {
  flex: 1;
  padding: 20px 24px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

.right-panel {
  width: 360px;
  min-width: 300px;
  max-width: 420px;
  height: 100%;
  background: #fafbfc;
  border-left: 1px solid #e5e7eb;
  overflow: hidden;
}

/* ===================== 通用组件样式 ===================== */

.status-badge {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  background: rgba(191, 219, 254, 0.28);
  border-radius: 999px;
  font-size: 13px;
  font-weight: 600;
  color: #1f2937;
  border: 1px solid rgba(59, 130, 246, 0.35);
}

.status-badge.active {
  background: rgba(129, 140, 248, 0.2);
  border-color: rgba(129, 140, 248, 0.4);
}

.status-badge .dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #2563eb;
  animation: pulse 1.8s ease-in-out infinite;
}

.status-badge.active .dot {
  animation: pulse 1.8s ease-in-out infinite;
}

@keyframes pulse {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: 0.5; transform: scale(1.3); }
}

@keyframes spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

.status-text {
  margin: 8px 0 0;
  font-size: 13px;
  color: #64748b;
}

/* 重试状态指示器 */
.retry-indicator {
  background: linear-gradient(135deg, rgba(251, 191, 36, 0.15), rgba(245, 158, 11, 0.1));
  border: 1px solid rgba(245, 158, 11, 0.4);
  border-radius: 16px;
  padding: 16px;
  animation: pulse-warning 2s ease-in-out infinite;
}

@keyframes pulse-warning {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.85; }
}

.retry-badge {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  background: rgba(245, 158, 11, 0.2);
  border-radius: 999px;
  font-size: 13px;
  font-weight: 600;
  color: #92400e;
  margin-bottom: 8px;
}

.retry-icon {
  animation: spin 1.5s linear infinite;
}

.retry-text {
  margin: 0;
  font-size: 13px;
  color: #78350f;
}

.todo-list {
  background: rgba(248, 250, 252, 0.8);
  border-radius: 16px;
  padding: 16px;
}

.todo-list h3 {
  margin: 0 0 12px;
  font-size: 14px;
  font-weight: 600;
  color: #1f2937;
}

.todo-list ul {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.todo-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  background: rgba(255, 255, 255, 0.8);
  border-radius: 10px;
  border: 1px solid transparent;
  transition: all 0.2s;
}

.todo-item.active {
  border-color: rgba(129, 140, 248, 0.5);
  background: rgba(224, 231, 255, 0.5);
}

.todo-item.completed {
  border-color: rgba(56, 189, 248, 0.35);
  background: rgba(191, 219, 254, 0.28);
}

.todo-id {
  width: 20px;
  height: 20px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(148, 163, 184, 0.2);
  border-radius: 50%;
  font-size: 11px;
  font-weight: 600;
  color: #475569;
}

.todo-item.completed .todo-id {
  background: rgba(34, 197, 94, 0.2);
  color: #15803d;
}

.todo-title {
  flex: 1;
  font-size: 13px;
  color: #1f2937;
}

.todo-status {
  font-size: 11px;
  padding: 4px 8px;
  border-radius: 999px;
  background: rgba(148, 163, 184, 0.2);
  color: #475569;
}

.todo-item.completed .todo-status {
  background: rgba(34, 197, 94, 0.2);
  color: #15803d;
}

.todo-item.active .todo-status {
  background: rgba(129, 140, 248, 0.24);
  color: #312e81;
}

.sidebar-footer {
  margin-top: auto;
  padding-top: 16px;
  border-top: 1px solid rgba(148, 163, 184, 0.2);
}

.new-research-btn {
  width: 100%;
  padding: 14px 20px;
  background: linear-gradient(135deg, #3b82f6, #8b5cf6);
  border: none;
  border-radius: 12px;
  color: white;
  font-size: 15px;
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  transition: all 0.3s;
}

.new-research-btn:hover {
  transform: translateY(-2px);
  box-shadow: 0 6px 20px rgba(59, 130, 246, 0.4);
}

.content-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.content-title {
  display: flex;
  align-items: center;
  gap: 12px;
}

.content-title h2 {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #1f2937;
}

.log-count {
  font-size: 13px;
  color: #64748b;
  background: rgba(148, 163, 184, 0.2);
  padding: 4px 10px;
  border-radius: 999px;
}

.toggle-logs-btn {
  padding: 8px 16px;
  background: rgba(148, 163, 184, 0.12);
  border: 1px solid rgba(148, 163, 184, 0.28);
  border-radius: 12px;
  color: #475569;
  font-size: 14px;
  transition: all 0.2s;
}

.toggle-logs-btn:hover {
  background: rgba(148, 163, 184, 0.2);
}

.logs-section {
  background: rgba(255, 255, 255, 0.95);
  border-radius: 16px;
  padding: 16px;
  max-height: 200px;
  overflow-y: auto;
}

.logs-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  position: relative;
  padding-left: 16px;
}

.logs-list::before {
  content: '';
  position: absolute;
  left: 0;
  top: 8px;
  bottom: 8px;
  width: 2px;
  background: linear-gradient(180deg, rgba(59, 130, 246, 0.35), rgba(129, 140, 248, 0.15));
}

.log-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  font-size: 14px;
  color: #1e293b;
}

.log-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: linear-gradient(135deg, #38bdf8, #7c3aed);
  margin-top: 6px;
  flex-shrink: 0;
}

.content-body {
  flex: 1;
}

.error-card {
  background: rgba(254, 226, 226, 0.9);
  border: 1px solid rgba(239, 68, 68, 0.3);
  border-radius: 16px;
  padding: 24px;
  color: #dc2626;
}

.waiting-card {
  background: rgba(255, 255, 255, 0.95);
  border-radius: 16px;
  padding: 48px;
  text-align: center;
  color: #64748b;
}

.report-section {
  background: rgba(255, 255, 255, 0.95);
  border-radius: 16px;
  padding: 24px;
}

.report-section h3 {
  margin: 0 0 16px;
  font-size: 18px;
  font-weight: 600;
  color: #1f2937;
}

.markdown-content {
  line-height: 1.8;
  color: #1f2937;
  overflow-wrap: break-word;
  word-break: break-word;
}

.markdown-content :deep(h1) { font-size: 24px; margin: 24px 0 16px; }
.markdown-content :deep(h2) { font-size: 20px; margin: 20px 0 12px; }
.markdown-content :deep(h3) { font-size: 16px; margin: 16px 0 10px; }
.markdown-content :deep(p) { margin: 12px 0; }
.markdown-content :deep(ul), .markdown-content :deep(ol) { margin: 12px 0; padding-left: 24px; }
.markdown-content :deep(li) { margin: 6px 0; }
.markdown-content :deep(code) { background: rgba(148, 163, 184, 0.2); padding: 2px 6px; border-radius: 4px; font-size: 13px; }
.markdown-content :deep(pre) { background: #1f2937; color: #e2e8f0; padding: 16px; border-radius: 12px; overflow-x: auto; }
.markdown-content :deep(pre) { word-break: normal; overflow-wrap: normal; }
.markdown-content :deep(table) { display: block; width: max-content; max-width: 100%; overflow: auto; border-collapse: collapse; }
.markdown-content :deep(th), .markdown-content :deep(td) { padding: 6px 13px; border: 1px solid #cbd5e1; }

/* ===================== 区块级 Diff 预览样式 (修复穿透版 v3) ===================== */
/* 修复: 1. 补 \n\n 分隔符 2. 加 :deep() 穿透 3. 还原删除线视觉效果 */

.markdown-content :deep(.diff-outer-container) {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin: 20px 0;
  padding: 16px;
  background: #f8fafc;
  border: 1px solid #cbd5e1;
  border-radius: 12px;
  box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.05);
}

.markdown-content :deep(.diff-block-section) {
  position: relative;
  padding: 16px;
  border-radius: 8px;
  border-left: 4px solid;
}

.markdown-content :deep(.diff-old-section) {
  background-color: #fef2f2;
  border-color: #ef4444;
}

.markdown-content :deep(.diff-new-section) {
  background-color: #f0fdf4;
  border-color: #22c55e;
}

.markdown-content :deep(.diff-badge) {
  position: absolute;
  top: -10px;
  left: 12px;
  padding: 2px 8px;
  font-size: 12px;
  font-weight: 700;
  border-radius: 4px;
  color: white;
  box-shadow: 0 2px 4px rgba(0,0,0,0.1);
}

.markdown-content :deep(.old-badge) { background-color: #ef4444; }
.markdown-content :deep(.new-badge) { background-color: #22c55e; }

/* 修改前原文：红底 + 贯穿删除线 */
.markdown-content :deep(.diff-old-section .diff-content-wrapper) {
  color: #7f1d1d;
}
.markdown-content :deep(.diff-old-section .diff-content-wrapper p) {
  text-decoration: line-through;
  text-decoration-color: rgba(239, 68, 68, 0.5);
}

/* 修改后新文：绿底 */
.markdown-content :deep(.diff-new-section .diff-content-wrapper) {
  color: #14532d;
}

/* 保护边距 */
.markdown-content :deep(.diff-content-wrapper p:first-child) { margin-top: 0; }
.markdown-content :deep(.diff-content-wrapper p:last-child) { margin-bottom: 0; }

/* 旧的行级 diff 样式保留（兼容其他地方可能用到） */
.diff-outer {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 12px 0;
  padding: 12px;
  border-radius: 8px;
  border: 2px solid #e5e7eb;
  background: #fafafa;
  border-left: 5px solid #ef4444;
  box-shadow: 0 2px 8px rgba(239,68,68,0.12);
}
.diff-block {
  padding: 8px 12px;
  border-radius: 6px;
  border: 1.5px solid;
  position: relative;
  font-size: 0.92em;
  line-height: 1.7;
}
.diff-old { border-color: #fca5a5; background: #fff5f5; }
.diff-new { border-color: #86efac; background: #f0fdf4; }
.diff-label {
  display: inline-block;
  font-size: 16px;
  font-weight: 900;
  padding: 2px 0;
  margin-right: 8px;
  margin-bottom: 4px;
  vertical-align: middle;
  border-bottom: 2px solid;
}
.diff-old .diff-label { color: #dc2626; border-color: #dc2626; }
.diff-new .diff-label { color: #15803d; border-color: #15803d; }

.report-actions {
  display: flex;
  gap: 12px;
  margin-top: 24px;
  padding-top: 16px;
  border-top: 1px solid rgba(148, 163, 184, 0.2);
}

.action-btn {
  padding: 12px 24px;
  border-radius: 12px;
  font-size: 14px;
  font-weight: 600;
  transition: all 0.2s;
}

.action-btn.primary {
  background: linear-gradient(135deg, #2563eb, #7c3aed);
  color: white;
}

.action-btn.primary:hover {
  transform: translateY(-2px);
  box-shadow: 0 8px 20px rgba(37, 99, 235, 0.3);
}

.action-btn.secondary {
  background: rgba(148, 163, 184, 0.12);
  border: 1px solid rgba(148, 163, 184, 0.28);
  color: #475569;
}

.report-toolbar {
  display: flex;
  gap: 12px;
  margin-bottom: 16px;
}

/* 提示选中文字按钮 */
.selection-hint {
  margin-bottom: 16px;
}

.hint-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  background: rgba(59, 130, 246, 0.08);
  border: 1px dashed rgba(59, 130, 246, 0.4);
  border-radius: 8px;
  color: #3b82f6;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.2s;
}

.hint-btn:hover {
  background: rgba(59, 130, 246, 0.15);
  border-style: solid;
}

/* 提示选中文字 */
.selection-hint {
  margin-bottom: 16px;
}

.hint-text {
  font-size: 12px;
  color: #9ca3af;
  font-style: italic;
}

/* teacherC fix: 跨段选区警告条 */
.fusion-warn-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 16px;
  padding: 8px 14px;
  background: rgba(251, 191, 36, 0.12);
  border: 1px solid rgba(251, 191, 36, 0.35);
  border-radius: 8px;
  font-size: 13px;
  color: #f59e0b;
}

/* 浮动融合工具栏 */
.fusion-toolbar {
  position: fixed;
  display: flex;
  align-items: center;
  background: #1f2937;
  border-radius: 10px;
  padding: 5px 8px;
  gap: 2px;
  z-index: 9999;
  box-shadow: 0 4px 20px rgba(0, 0, 0, 0.25);
  animation: toolbarPop 0.15s ease-out;
}

/* 统一修订工具栏 v4.0（Intent-driven）——轻量浮窗设计 */
.fusion-toolbar.unified {
  flex-direction: column;
  align-items: stretch;
  background: #ffffff;
  border: 1.5px solid #e5e7eb;
  border-radius: 12px;
  padding: 10px 12px;
  min-width: 320px;
  max-width: 480px;
  gap: 8px;
  box-shadow: 0 8px 32px rgba(0, 0, 0, 0.12), 0 2px 8px rgba(0, 0, 0, 0.06);
}

/* 已选中文本预览行 */
.selected-context {
  display: flex;
  align-items: baseline;
  gap: 6px;
  padding: 4px 2px;
  border-bottom: 1px solid #f3f4f6;
}

.selected-label {
  font-size: 11px;
  font-weight: 600;
  color: #9ca3af;
  white-space: nowrap;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.selected-text {
  font-size: 12px;
  color: #6b7280;
  line-height: 1.5;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 指令输入组 */
.revision-input-group {
  display: flex;
  gap: 8px;
  align-items: center;
}

.revision-input {
  flex: 1;
  padding: 7px 10px;
  border: 1.5px solid #d1d5db;
  border-radius: 8px;
  font-size: 13px;
  color: #1f2937;
  background: #fafafa;
  outline: none;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.revision-input:focus {
  border-color: #6366f1;
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.1);
  background: white;
}

.revision-input::placeholder {
  color: #9ca3af;
  font-size: 12px;
}

.revision-input:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.revision-btn {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 7px 14px;
  border: none;
  border-radius: 8px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  background: linear-gradient(135deg, #6366f1, #8b5cf6);
  color: white;
  white-space: nowrap;
  transition: opacity 0.15s, transform 0.15s;
  box-shadow: 0 2px 8px rgba(99, 102, 241, 0.35);
}

.revision-btn:hover:not(:disabled) {
  opacity: 0.9;
  transform: translateY(-1px);
}

.revision-btn:active:not(:disabled) {
  transform: translateY(0);
}

.revision-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
  transform: none;
  box-shadow: none;
}

.revision-btn .spinner {
  animation: spin 1s linear infinite;
}

@keyframes toolbarPop {
  from { opacity: 0; transform: scale(0.9) translateY(4px); }
  to { opacity: 1; transform: scale(1) translateY(0); }
}

.fusion-btn {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 6px 12px;
  border: none;
  border-radius: 7px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s;
  white-space: nowrap;
  color: white;
  background: transparent;
}

.fusion-btn:hover {
  background: rgba(255, 255, 255, 0.15);
}

.fusion-divider {
  width: 1px;
  height: 18px;
  background: rgba(255, 255, 255, 0.2);
  margin: 0 4px;
}

/* 朴素 diff 区块：划掉原文 + 新内容直接跟在后面 */
.diff-block {
  border: 1.5px solid #d1d5db;
  border-radius: 6px;
  overflow: hidden;
  margin: 16px 0;
  background: #fafafa;
}

.diff-block-header {
  padding: 6px 12px;
  background: #f3f4f6;
  border-bottom: 1px solid #e5e7eb;
  font-size: 12px;
  font-weight: 600;
  color: #6b7280;
}

.diff-block-body {
  padding: 12px 16px;
  line-height: 2;
  font-size: 14px;
  color: #374151;
}

.diff-block-body del {
  text-decoration: line-through;
  color: #9ca3af;
  background: rgba(0,0,0,0.03);
}

.diff-block-body .ins {
  font-weight: 600;
  color: #111827;
}

/* 预览确认栏 */
.preview-confirm-bar {
  position: fixed;
  bottom: 24px;
  left: 50%;
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  gap: 12px;
  background: white;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  padding: 10px 16px;
  box-shadow: 0 4px 24px rgba(0, 0, 0, 0.15);
  z-index: 999;
  animation: slideUp 0.2s ease-out;
}

@keyframes slideUp {
  from { opacity: 0; transform: translateX(-50%) translateY(8px); }
  to { opacity: 1; transform: translateX(-50%) translateY(0); }
}

.preview-hint {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: #6b7280;
  font-weight: 500;
}

.preview-added-indicator {
  display: inline-block;
  width: 12px;
  height: 12px;
  background: rgba(34, 197, 94, 0.3);
  border: 1px solid #22c55e;
  border-radius: 3px;
}

.preview-removed-indicator {
  display: inline-block;
  width: 12px;
  height: 12px;
  background: rgba(239, 68, 68, 0.15);
  border: 1px solid #ef4444;
  border-radius: 3px;
}

.preview-accept-btn {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 7px 14px;
  background: #16a34a;
  color: white;
  border: none;
  border-radius: 8px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s;
}

.preview-accept-btn:hover { background: #15803d; }

.preview-reject-btn {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 7px 14px;
  background: #f3f4f6;
  color: #6b7280;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s;
}

.preview-reject-btn:hover { background: #e5e7eb; color: #374151; }

/* 作文批改风格 diff 样式 */
del,
.diff-del {
  text-decoration: line-through;
  color: #ef4444;
  background: #fef2f2;
  border-radius: 2px;
  padding: 0 1px;
}
.diff-ins {
  background: #dcfce7;
  color: #166534;
  border-radius: 2px;
  padding: 0 1px;
  font-weight: 500;
}
/* Reading workspace: shared navigation lives in App.vue. */
.research-page { position: relative; flex: 1; min-height: 0; height: 100%; background: var(--work-bg); color: var(--work-text); }
.main-content { position: relative; padding: 0; gap: 0; overflow: hidden; }
.content-header { min-height: 58px; height: 58px; flex-shrink: 0; padding: 0 21px; border-bottom: 1px solid var(--work-border); gap: 12px; }
.content-title { gap: 11px; min-width: 0; flex: 1; }
.content-title h2 { color: #d6d6d6; font-size: 12px; font-weight: 500; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; min-width: 0; }
.reader-home { background: transparent; color: #888; display: grid; place-items: center; padding: 5px; border-radius: 5px; flex-shrink: 0; }
.reader-home:hover { background: #2b2b2b; color: #eee; }
.reader-breadcrumb { white-space: nowrap; font-size: 11px; color: #888; }
.reader-breadcrumb span { color: #555; margin-left: 9px; }
.reader-actions { display: flex; align-items: center; gap: 5px; flex-shrink: 0; }
.reader-button { display: inline-flex; justify-content: center; align-items: center; gap: 6px; font-size: 11px; color: #a3a3a3; border-radius: 6px; background: transparent; padding: 7px 9px; white-space: nowrap; }
.reader-button:hover, .reader-button.selected { background: #2b2b2b; color: #e7e7e7; }
.download-button { text-decoration: none; }
.activity-count { color: #696969; font-size: 10px; }
.live-dot { width: 5px; height: 5px; background: #a9bca4; border-radius: 50%; animation: pulse 1.8s infinite; }
.reader-info-popover { position: absolute; right: 20px; top: 65px; width: 310px; height: min(650px, calc(100% - 80px)); z-index: 35; background: #202020; border: 1px solid #3c3c3c; border-radius: 10px; overflow: hidden; display: flex; flex-direction: column; box-shadow: 0 12px 40px #0006; }
.info-popover-header { display: flex; align-items: center; justify-content: space-between; min-height: 45px; padding: 0 15px; font-size: 12px; border-bottom: 1px solid #333; }
.reader-info-popover :deep(.status-panel) { min-height: 0; flex: 1; }
.logs-section { background: #1e1e1e; border-radius: 0; border-bottom: 1px solid #303030; padding: 16px 28px; margin: 0; max-height: 180px; flex-shrink: 0; }
.logs-list { gap: 8px; }
.logs-list::before { background: #3c3c3c; }
.log-item { color: #aaa; font-size: 11px; }
.log-dot { background: #777; width: 5px; height: 5px; margin-top: 7px; }
.content-body { min-height: 0; flex: 1; overflow-y: auto; padding: 0; }
.report-section { max-width: 900px; margin: 0 auto; padding: 29px 42px 90px; background: transparent; border-radius: 0; }
.report-caption { display: flex; justify-content: space-between; font-size: 9px; letter-spacing: .12em; color: #707070; margin-bottom: 25px; }
.report-caption span + span { letter-spacing: 0; color: #606060; font-variant-numeric: tabular-nums; }
.selection-hint { background: transparent; border: 0; padding: 0; color: #6f6f6f; margin-bottom: 20px; font-size: 10px; }
.selection-hint .hint-text { color: #777; font-size: 10px; }
.markdown-content { color: #c9c9c9; font-size: 14px; line-height: 1.95; }
.markdown-content :deep(h1) { font-size: 27px; font-weight: 550; color: #f1f1f1; line-height: 1.5; margin: 0 0 28px; letter-spacing: -.02em; }
.markdown-content :deep(h2) { font-size: 19px; font-weight: 550; color: #e9e9e9; margin: 32px 0 14px; padding-bottom: 10px; border-bottom: 1px solid #303030; line-height: 1.5; }
.markdown-content :deep(h3) { font-size: 15px; color: #dedede; margin: 24px 0 12px; font-weight: 600; }
.markdown-content :deep(p) { margin: 15px 0; }
.markdown-content :deep(strong) { color: #e7e7e7; font-weight: 600; }
.markdown-content :deep(a) { color: #a5bdd1; text-decoration: underline; text-underline-offset: 3px; text-decoration-color: #596975; }
.markdown-content :deep(code) { color: #d5d5d5; background: #2b2b2b; font-size: .87em; border: 1px solid #373737; padding: 1px 4px; border-radius: 4px; }
.markdown-content :deep(pre) { background: #212121; color: #c9c9c9; border: 1px solid #333; border-radius: 8px; padding: 16px; line-height: 1.7; }
.markdown-content :deep(pre code) { border: 0; background: none; padding: 0; }
.markdown-content :deep(th), .markdown-content :deep(td) { border-color: #3b3b3b; padding: 9px 12px; font-size: 12px; }
.markdown-content :deep(th) { background: #232323; color: #ddd; font-weight: 500; }
.markdown-content :deep(blockquote) { border-left: 2px solid #565656; margin: 18px 0; padding-left: 16px; color: #999; }
.markdown-content :deep(hr) { border: 0; border-top: 1px solid #333; margin: 28px 0; }
.markdown-content :deep(img) { max-width: 100%; height: auto; }
.markdown-content :deep(.diff-outer-container) { background: #242424; border-color: #444; box-shadow: none; }
.markdown-content :deep(.diff-old-section) { background: #382629; color: #edb5b5; }
.markdown-content :deep(.diff-new-section) { background: #25342a; color: #bed7c4; }
.markdown-content :deep(.diff-old-section .diff-content-wrapper) { color: #ddb7b7; }
.markdown-content :deep(.diff-new-section .diff-content-wrapper) { color: #b9d2bf; }
.right-panel { position: relative; width: 340px; min-width: 340px; max-width: 340px; border-left: 1px solid var(--work-border); background: #1c1c1c; }
.close-chat { position: absolute; right: 12px; top: 17px; z-index: 3; background: transparent; color: #858585; padding: 3px; border-radius: 5px; display: grid; place-items: center; }
.close-chat:hover { background: #333; color: #ddd; }
.right-panel :deep(.chat-header) { padding-right: 42px; }
.waiting-card { min-height: 340px; height: 65%; display: flex; justify-content: center; align-items: center; flex-direction: column; padding: 40px; gap: 17px; background: transparent; border: 0; color: #a3a3a3; }
.waiting-icon { width: 35px; height: 35px; color: #606060; }
.waiting-note { font-size: 11px; color: #727272; }
.error-card { background: #332427; color: #e7a6a6; border: 1px solid #5a373b; border-radius: 8px; margin: 24px; font-size: 12px; }
.report-section .error-card { margin: 12px 0; }
.fusion-toolbar { background: #292929; color: #ddd; border-color: #555; box-shadow: 0 8px 30px #0008; }
.fusion-toolbar .selected-context, .fusion-toolbar .revision-input-group { background: #222; border-color: #444; color: #bbb; }
.fusion-toolbar .revision-input { color: #ddd; background: #222; }
.fusion-warn-bar { background: #332d21; border-color: #655534; color: #d6c49e; }
.preview-confirm-bar { background: #272727; border-color: #444; color: #ccc; }
@media (max-width: 1100px) {
  .right-panel { position: absolute; z-index: 30; right: 0; top: 58px; height: calc(100% - 58px); width: min(380px, 100%); min-width: 0; max-width: 100%; box-shadow: -15px 0 40px #0007; }
  .report-section { max-width: 820px; }
}
@media (max-width: 600px) {
  .content-header { padding: 0 10px; gap: 5px; min-height: 52px; height: 52px; }
  .content-title { gap: 5px; }
  .reader-breadcrumb, .activity-count, .download-button { display: none; }
  .reader-actions { gap: 1px; }
  .reader-button { font-size: 10px; padding: 7px; }
  .content-title h2 { font-size: 11px; }
  .report-section { padding: 24px 20px 65px; }
  .markdown-content { font-size: 13px; }
  .markdown-content :deep(h1) { font-size: 23px; }
  .right-panel { top: 52px; height: calc(100% - 52px); width: 100%; }
  .reader-info-popover { right: 8px; top: 58px; width: min(310px, calc(100% - 16px)); }
}
</style>
