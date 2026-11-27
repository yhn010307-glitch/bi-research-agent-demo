<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { ReportOutcome } from '@/types'

interface WorkspaceSession {
  id: string
  topic: string
  status: string
  report_outcome?: ReportOutcome | null
  created_at?: string | null
  updated_at?: string | null
}

withDefaults(defineProps<{ collapsed?: boolean }>(), { collapsed: false })
const emit = defineEmits<{
  (event: 'toggle'): void
  (event: 'close-nav'): void
}>()

const router = useRouter()
const route = useRoute()
const sessions = ref<WorkspaceSession[]>([])
const search = ref('')
const loading = ref(false)
const error = ref('')
let requestVersion = 0
let controller: AbortController | null = null

function timestamp(session: WorkspaceSession) {
  const value = Date.parse(session.updated_at || session.created_at || '')
  return Number.isFinite(value) ? value : 0
}

const visibleSessions = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  return sessions.value
    .filter((session) => !query || session.topic.toLocaleLowerCase().includes(query))
    .slice()
    .sort((a, b) => timestamp(b) - timestamp(a))
})

function sessionState(session: WorkspaceSession) {
  // A stored outcome describes report generation, not a quality acceptance score.
  if (session.status === 'failed') return { label: '失败', tone: 'failed' }
  if (session.status === 'cancelled') return { label: '已取消', tone: 'muted' }
  if (session.report_outcome === 'insufficient') return { label: '证据不足', tone: 'warning' }
  if (session.report_outcome === 'partial') return { label: '部分完成', tone: 'warning' }
  if (session.status === 'running') return { label: '进行中', tone: 'running' }
  if (session.status === 'completed') return { label: '已完成', tone: 'completed' }
  if (session.status === 'created') return { label: '待开始', tone: 'muted' }
  return { label: '状态未知', tone: 'muted' }
}

function formatDate(session: WorkspaceSession) {
  const value = timestamp(session)
  if (!value) return ''
  const date = new Date(value)
  return `${date.getMonth() + 1}/${date.getDate()}`
}

async function loadSessions() {
  const version = ++requestVersion
  controller?.abort()
  const current = new AbortController()
  controller = current
  loading.value = true
  error.value = ''
  try {
    const response = await fetch('/sessions', { signal: current.signal })
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    const rows: unknown = await response.json()
    if (!Array.isArray(rows) || rows.some((row) => !row || typeof row.id !== 'string' ||
      typeof row.topic !== 'string' || typeof row.status !== 'string')) {
      throw new Error('研究记录格式异常')
    }
    if (version === requestVersion) sessions.value = rows
  } catch (cause) {
    if (version !== requestVersion || current.signal.aborted) return
    error.value = `研究记录加载失败：${cause instanceof Error ? cause.message : '连接异常'}`
  } finally {
    if (version === requestVersion) {
      loading.value = false
      controller = null
    }
  }
}

function openSession(session: WorkspaceSession) {
  router.push(`/research/${encodeURIComponent(session.id)}`)
  emit('close-nav')
}

function newResearch() {
  router.push('/?new=1')
  emit('close-nav')
}

defineExpose({ refreshSessions: loadSessions })

onMounted(loadSessions)
watch(() => route.fullPath, loadSessions)
onUnmounted(() => {
  requestVersion++
  controller?.abort()
})
</script>

<template>
  <aside class="workspace-sidebar" :class="{ collapsed }" aria-label="研究工作区导航">
    <div class="workspace-brand">
      <button class="brand-link" title="研究首页" aria-label="研究首页" @click="router.push('/'); emit('close-nav')">
        <span class="brand-symbol" aria-hidden="true">B<span>I</span></span>
        <span v-if="!collapsed" class="brand-name">Research <span>工作区</span></span>
      </button>
      <button v-if="!collapsed" class="icon-button collapse-button" title="收起侧栏" aria-label="收起侧栏" @click="emit('toggle')">
        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><rect x="2.5" y="3.5" width="15" height="13" rx="2"/><path d="M7 4v12m6-9-3 3 3 3"/></svg>
      </button>
    </div>

    <button v-if="collapsed" class="icon-button expand-button" title="展开侧栏" aria-label="展开侧栏" @click="emit('toggle')">
      <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><rect x="2.5" y="3.5" width="15" height="13" rx="2"/><path d="M7 4v12m4-9 3 3-3 3"/></svg>
    </button>
    <button class="new-research" :class="{ compact: collapsed }" title="新建研究" @click="newResearch">
      <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M11.5 4H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2V8.5M10 10l6-6a1.4 1.4 0 0 1 2 2l-6 6-3 1 1-3Z"/></svg>
      <span v-if="!collapsed">新建研究</span>
    </button>

    <template v-if="!collapsed">
      <label class="session-search">
        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5"/><path d="m12.2 12.2 4.3 4.3"/></svg>
        <input v-model="search" type="search" placeholder="搜索研究记录" aria-label="搜索研究记录" />
      </label>
      <div class="records-heading">
        <span>研究记录</span>
        <span class="record-count">{{ visibleSessions.length }}</span>
        <button class="icon-button refresh-button" aria-label="刷新研究记录" title="刷新研究记录" :disabled="loading" @click="loadSessions">
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><path d="M16 7a6 6 0 1 0 .2 5M16 3v4h-4"/></svg>
        </button>
      </div>
      <div class="records-scroll" :aria-busy="loading">
        <p v-if="loading && !sessions.length" class="nav-message" role="status">正在加载研究记录…</p>
        <div v-if="error" class="nav-error" role="alert">
          <p>{{ error }}</p>
          <button :disabled="loading" @click="loadSessions">重试</button>
        </div>
        <p v-if="!loading && !error && !sessions.length" class="nav-message">暂无研究记录<br /><span>新建一个主题，开始研究。</span></p>
        <p v-else-if="!loading && !error && !visibleSessions.length" class="nav-message">没有找到匹配的研究。</p>
        <nav v-if="visibleSessions.length" aria-label="研究记录">
          <button
            v-for="session in visibleSessions"
            :key="session.id"
            class="session-row"
            :class="{ active: route.params.id === session.id }"
            :aria-current="route.params.id === session.id ? 'page' : undefined"
            :title="`${session.topic} · ${sessionState(session).label}`"
            @click="openSession(session)"
          >
            <span class="status-dot" :class="sessionState(session).tone" aria-hidden="true"></span>
            <span class="session-row-main">
              <span class="session-title">{{ session.topic || '未命名研究' }}</span>
              <span class="session-meta"><span>{{ sessionState(session).label }}</span><time>{{ formatDate(session) }}</time></span>
            </span>
          </button>
        </nav>
      </div>
      <footer class="workspace-footer"><span class="local-indicator" aria-hidden="true"></span>本地工作区</footer>
    </template>
  </aside>
</template>

<style scoped>
.workspace-sidebar { width: 248px; height: 100%; min-height: 0; flex-shrink: 0; display: flex; flex-direction: column; padding: 14px 10px 0; box-sizing: border-box; background: var(--work-sidebar, #202020); color: var(--work-text, #e5e5e5); border-right: 1px solid var(--work-border, #333); }
.workspace-sidebar.collapsed { width: 64px; align-items: center; padding-inline: 8px; }
.workspace-brand { display: flex; align-items: center; justify-content: space-between; min-height: 36px; margin-bottom: 24px; gap: 8px; }
.brand-link { display: flex; align-items: center; gap: 10px; min-width: 0; border: 0; padding: 0 4px; background: transparent; color: inherit; cursor: pointer; }
.brand-symbol { display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 28px; border: 1px solid #555; border-radius: 8px; font-size: 14px; font-weight: 750; letter-spacing: -1px; }
.brand-symbol span { color: #9fbbac; }
.brand-name { display: flex; align-items: baseline; gap: 7px; font-size: 14px; font-weight: 600; }
.brand-name > span { font-size: 10px; color: var(--work-muted, #909090); font-weight: 400; }
.icon-button { width: 28px; height: 28px; display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; border: 0; border-radius: 6px; color: var(--work-muted, #909090); background: transparent; cursor: pointer; padding: 5px; }
.icon-button:hover { color: var(--work-text, #e5e5e5); background: var(--work-raised, #282828); }
.icon-button:disabled { cursor: wait; opacity: .45; }
.icon-button svg, .new-research svg { width: 18px; height: 18px; flex-shrink: 0; }
.expand-button { margin-bottom: 12px; }
.new-research { display: flex; align-items: center; gap: 10px; width: 100%; min-height: 39px; border: 1px solid #444; border-radius: 7px; padding: 8px 11px; margin-bottom: 16px; color: inherit; background: #2a2a2a; font: inherit; font-size: 13px; cursor: pointer; text-align: left; }
.new-research:hover { background: #333; border-color: #5a5a5a; }
.new-research.compact { padding: 10px; justify-content: center; width: 40px; }
.session-search { display: flex; align-items: center; gap: 7px; padding: 7px 9px; border: 1px solid transparent; border-radius: 6px; background: #1a1a1a; margin-bottom: 19px; color: var(--work-muted, #909090); }
.session-search:focus-within { border-color: #6b8075; }
.session-search svg { width: 15px; height: 15px; flex-shrink: 0; }
.session-search input { width: 100%; min-width: 0; border: 0; padding: 0; outline: 0; color: inherit; background: transparent; font: inherit; font-size: 12px; }
.session-search input::placeholder { color: #858585; }
.records-heading { display: flex; align-items: center; gap: 8px; padding: 0 4px 6px 10px; color: var(--work-muted, #909090); font-size: 11px; }
.record-count { font-size: 10px; }
.refresh-button { margin-left: auto; width: 24px; height: 24px; }
.records-scroll { overflow: auto; min-height: 0; flex: 1; scrollbar-width: thin; scrollbar-color: #484848 transparent; }
.session-row { display: flex; gap: 9px; align-items: flex-start; width: 100%; margin: 2px 0; padding: 10px; border: 0; border-radius: 7px; text-align: left; background: transparent; color: #bdbdbd; cursor: pointer; font: inherit; }
.session-row:hover { background: #292929; color: var(--work-text, #e5e5e5); }
.session-row.active { background: #303030; color: #f1f1f1; }
.session-row-main { flex: 1; min-width: 0; }
.session-title { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; font-size: 12px; line-height: 1.55; }
.session-meta { display: flex; justify-content: space-between; gap: 8px; margin-top: 4px; color: #969696; font-size: 10px; line-height: 1.3; }
.status-dot { width: 5px; height: 5px; border-radius: 50%; margin-top: 7px; flex-shrink: 0; background: #737373; }
.status-dot.running { background: #b2d1bd; box-shadow: 0 0 0 3px #b2d1bd13; }
.status-dot.completed { background: #839c90; }
.status-dot.failed { background: #db8b84; }
.status-dot.warning { background: #c4a274; }
.nav-message { padding: 12px 10px; color: var(--work-muted, #909090); font-size: 12px; line-height: 1.8; }
.nav-message span { color: #747474; font-size: 11px; }
.nav-error { margin: 5px 2px 12px; padding: 10px; border: 1px solid #68453f; border-radius: 6px; color: #d9aaa3; font-size: 11px; overflow-wrap: anywhere; }
.nav-error p { margin: 0 0 8px; }
.nav-error button { border: 1px solid #76514a; border-radius: 4px; background: transparent; color: inherit; padding: 3px 9px; cursor: pointer; }
.workspace-footer { display: flex; align-items: center; gap: 8px; margin-top: 12px; padding: 15px 10px; border-top: 1px solid var(--work-border, #333); color: var(--work-muted, #909090); font-size: 11px; }
.local-indicator { width: 5px; height: 5px; border-radius: 50%; background: #a9b2ab; }
button:focus-visible { outline: 2px solid #9daf9f; outline-offset: 2px; }
@media (prefers-reduced-motion: reduce) { * { scroll-behavior: auto; } }
</style>
