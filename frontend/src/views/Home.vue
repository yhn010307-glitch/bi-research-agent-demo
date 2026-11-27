<template>
  <div class="home-workspace">
    <header class="workspace-topbar"><span>工作区 <span class="breadcrumb-separator">/</span> 研究概览</span><span class="workspace-label"><i></i> 本地工作区</span></header>
    <div class="home-scroll">
      <div class="home-content">
        <div class="welcome-mark" aria-hidden="true"><svg viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="1.4"><rect x="5" y="3" width="18" height="22" rx="3"/><path d="M10 9h8M10 14h8M10 19h4"/></svg></div>
        <p class="eyebrow">BI RESEARCH</p>
        <h1>从一个问题，开始研究。</h1>
        <p class="welcome-copy">查阅文献、阅读报告，再把不懂的地方问清楚。</p>
        <form class="research-composer" @submit.prevent="handleStartResearch">
          <label class="sr-only" for="research-topic">研究主题</label>
          <textarea id="research-topic" ref="topicInput" v-model="researchTopic" placeholder="你想研究什么？例如：阿尔茨海默病的最新治疗进展" rows="4" :aria-invalid="topicLength > TOPIC_MAX_LENGTH" required></textarea>
          <details class="source-options">
            <summary>指定来源（可选）</summary>
            <label class="sr-only" for="research-source-urls">指定来源 URL</label>
            <textarea id="research-source-urls" v-model="sourceUrlsText" class="source-urls" placeholder="每行一个 URL" rows="3"></textarea>
          </details>
          <div class="composer-footer">
            <label class="scope-select"><svg viewBox="0 0 20 20" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.4"><circle cx="10" cy="10" r="7"/><path d="M3 10h14M10 3c4 4 4 10 0 14-4-4-4-10 0-14Z"/></svg><span class="sr-only">搜索范围</span><select v-model="searchScope" aria-label="搜索范围"><option value="all">BI 期刊与网络</option><option value="bi_only">仅 BI 期刊库</option><option value="web_only">仅网络搜索</option></select></label>
            <div class="composer-end"><span class="character-count">{{ topicLength }}/{{ TOPIC_MAX_LENGTH }}</span><button class="start-button" type="submit" :disabled="!topicLength || topicLength > TOPIC_MAX_LENGTH || isStarting"><span>{{ isStarting ? '创建中' : '开始研究' }}</span><svg viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M4 10h12M11 5l5 5-5 5"/></svg></button></div>
          </div>
          <p v-if="topicLength > TOPIC_MAX_LENGTH" class="form-error" role="alert">研究主题最多 {{ TOPIC_MAX_LENGTH }} 个字符，请缩短后提交。</p>
          <p v-else-if="error" class="form-error" role="alert">{{ error }}</p>
        </form>
        <div class="suggestions"><span>试着研究</span><button v-for="topic in suggestions" :key="topic" @click="researchTopic = topic; topicInput?.focus()">{{ topic }} <span aria-hidden="true">↗</span></button></div>
        <section class="recent-section" aria-labelledby="recent-heading">
          <div class="recent-heading"><h2 id="recent-heading">最近研究</h2><span>{{ sessions.length }} 个会话</span></div>
          <p v-if="sessionsLoading" class="list-message">正在读取研究记录…</p>
          <div v-else-if="sessionsError" class="list-message list-error" role="alert">{{ sessionsError }} <button @click="loadSessions">重试</button></div>
          <p v-else-if="!sessions.length" class="list-message">还没有研究记录。你的报告会保存在这里。</p>
          <div v-else class="recent-list"><button v-for="session in sessions.slice(0, 6)" :key="session.id" class="recent-row" @click="router.push('/research/' + session.id)"><span class="document-icon" aria-hidden="true"><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.2"><path d="M5 2.5h7l3 3v12H5zM12 2.5V6h3M8 10h4M8 13h4"/></svg></span><span class="recent-topic">{{ session.topic }}</span><span class="recent-status" :class="session.status">{{ outcomeLabel(session) }}</span><time>{{ formatDate(session.updated_at || session.created_at) }}</time><span class="row-arrow" aria-hidden="true">↗</span></button></div>
        </section>
        <p class="home-footnote">研究耗时取决于检索与模型响应。生成后可在报告右侧继续提问。</p>
      </div>
    </div>
  </div>
</template>
<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
const router = useRouter()
const route = useRoute()
const researchTopic = ref('')
// Match the existing API's Python string length after whitespace stripping.
// Native maxlength counts UTF-16 units and would reject valid emoji topics.
const TOPIC_MAX_LENGTH = 4000
const topicLength = computed(() => Array.from(researchTopic.value.trim()).length)
const searchScope = ref('all')
const sourceUrlsText = ref('')
const isStarting = ref(false)
const error = ref('')
const topicInput = ref<HTMLTextAreaElement | null>(null)
const suggestions = ['神经炎症与阿尔茨海默病', '脑影像研究方法的最新进展']
interface ResearchSession { id: string; topic: string; status: string; report_outcome?: string | null; updated_at?: string; created_at?: string }
const sessions = ref<ResearchSession[]>([])
const sessionsLoading = ref(false)
const sessionsError = ref('')
let controller: AbortController | null = null
let active = true
async function loadSessions() {
  controller?.abort()
  const request = new AbortController()
  controller = request
  sessionsLoading.value = true
  sessionsError.value = ''
  try {
    const response = await fetch('/sessions', { signal: request.signal })
    if (!response.ok) throw new Error('HTTP ' + response.status)
    const data = await response.json()
    if (!Array.isArray(data)) throw new Error('Invalid session list')
    if (active && controller === request) sessions.value = data
  } catch (failure: any) {
    if (active && controller === request && failure.name !== 'AbortError') sessionsError.value = '暂时无法读取研究记录'
  } finally { if (active && controller === request) sessionsLoading.value = false }
}
function outcomeLabel(session: ResearchSession) {
  if (session.status === 'failed') return '失败'
  if (session.status === 'cancelled') return '已取消'
  if (session.report_outcome === 'insufficient') return '证据不足'
  if (session.report_outcome === 'partial') return '部分完成'
  return ({ created: '待开始', running: '进行中', completed: '已完成' } as Record<string, string>)[session.status] || session.status
}
function formatDate(value?: string) {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' })
}
async function handleStartResearch() {
  if (!topicLength.value || topicLength.value > TOPIC_MAX_LENGTH || isStarting.value) return
  isStarting.value = true
  error.value = ''
  const sessionId = crypto.randomUUID()
  const topic = researchTopic.value.trim()
  const scope = searchScope.value
  const sourceUrls = sourceUrlsText.value.split(/\r?\n/).map(url => url.trim()).filter(Boolean)
  try {
    const response = await fetch('/api/research/session', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session_id: sessionId, topic, search_scope: scope, ...(sourceUrls.length ? { source_urls: sourceUrls } : {}) }) })
    if (!response.ok) throw new Error('HTTP ' + response.status)
    if (!active) return
    const deliveryTimingOrigin = typeof performance !== 'undefined'
      ? { sessionId, acceptedAtMs: performance.now(), timeOrigin: performance.timeOrigin } : undefined
    sessionStorage.setItem('currentResearch', JSON.stringify({ id: sessionId, sessionId, topic, searchScope: scope, ...(sourceUrls.length ? { sourceUrls } : {}), createdAt: new Date().toISOString(), deliveryTimingOrigin }))
    await router.push('/research/' + sessionId)
  } catch (failure: any) { if (active) error.value = '创建会话失败：' + (failure.message || '请重试') }
  finally { if (active) isStarting.value = false }
}
watch(() => route.query.new, () => { void nextTick(() => topicInput.value?.focus()) })
onMounted(() => { void loadSessions(); if (route.query.new) void nextTick(() => topicInput.value?.focus()) })
onUnmounted(() => { active = false; controller?.abort() })
</script>
<style scoped>
.home-workspace { height: 100%; min-height: 0; display: flex; flex-direction: column; background: var(--work-bg); }
.workspace-topbar { min-height: 58px; display: flex; justify-content: space-between; align-items: center; padding: 0 28px; border-bottom: 1px solid var(--work-border); color: #c3c3c3; font-size: 12px; }
.breadcrumb-separator { color: #626262; margin: 0 12px; }
.workspace-label { color: var(--work-muted); display: flex; align-items: center; gap: 7px; font-size: 11px; }
.workspace-label i { width: 5px; height: 5px; background: #8b9a8a; border-radius: 50%; }
.home-scroll { flex: 1; overflow-y: auto; min-height: 0; }
.home-content { max-width: 820px; padding: 62px 34px 36px; margin: 0 auto; }
.welcome-mark { width: 38px; height: 38px; color: #c5c5c5; margin-bottom: 23px; }
.welcome-mark svg { width: 100%; height: 100%; }
.eyebrow { font-size: 10px; letter-spacing: .2em; color: var(--work-muted); margin-bottom: 10px; }
h1 { font-size: clamp(25px, 3vw, 34px); font-weight: 500; letter-spacing: -.035em; color: #f0f0f0; }
.welcome-copy { color: var(--work-muted); font-size: 13px; margin-top: 12px; margin-bottom: 30px; }
.research-composer { background: #252525; border: 1px solid #3b3b3b; border-radius: 15px; overflow: hidden; transition: border-color .15s; }
.research-composer:focus-within { border-color: #666; }
textarea { display: block; resize: vertical; min-height: 108px; max-height: 300px; width: 100%; background: transparent; border: 0; color: #ededed; padding: 20px 21px 8px; font-size: 14px; line-height: 1.7; }
textarea::placeholder { color: #818181; }
textarea:focus-visible { outline: none; }
.source-options { margin: 0 20px; border-top: 1px solid #353535; color: #999; font-size: 11px; }
.source-options summary { padding: 10px 0; cursor: pointer; }
.source-options .source-urls { min-height: 68px; padding: 0 0 9px; font-size: 12px; }
.composer-footer { display: flex; justify-content: space-between; align-items: center; padding: 12px 14px 14px 19px; gap: 10px; }
.scope-select { display: flex; align-items: center; gap: 6px; color: #aaa; }
.scope-select select { background: transparent; color: #bbb; border: 0; font-size: 11px; padding: 4px 0; max-width: 160px; }
.scope-select option { background: #252525; }
.composer-end { display: flex; align-items: center; gap: 15px; }
.character-count { color: #686868; font-size: 10px; font-variant-numeric: tabular-nums; }
.start-button { display: flex; align-items: center; gap: 10px; background: #e7e7e7; color: #202020; border-radius: 8px; font-size: 12px; font-weight: 600; padding: 9px 12px; }
.start-button:hover:not(:disabled) { background: #fff; }
.start-button:disabled { opacity: .35; }
.form-error { color: #f4a1a1; margin: 0 20px 15px; font-size: 12px; }
.suggestions { margin-top: 13px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap; font-size: 10px; color: #737373; }
.suggestions button { font-size: 10px; padding: 5px 9px; border: 1px solid #353535; border-radius: 6px; color: #a2a2a2; background: transparent; }
.suggestions button:hover { background: #262626; color: #ddd; }
.suggestions button span { margin-left: 5px; color: #666; }
.recent-section { margin-top: 45px; }
.recent-heading { display: flex; align-items: center; justify-content: space-between; margin-bottom: 13px; }
.recent-heading h2 { font-size: 12px; font-weight: 500; color: #c7c7c7; }
.recent-heading > span { color: #696969; font-size: 10px; }
.recent-list { border-top: 1px solid #303030; }
.recent-row { display: flex; align-items: center; gap: 12px; width: 100%; background: transparent; color: #c4c4c4; text-align: left; min-height: 54px; border-bottom: 1px solid #2b2b2b; padding: 10px 8px; }
.recent-row:hover { background: #222; border-radius: 6px; }
.document-icon { width: 18px; height: 18px; color: #777; flex-shrink: 0; }
.document-icon svg { width: 100%; height: 100%; }
.recent-topic { flex: 1; min-width: 0; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; font-size: 12px; }
.recent-status { font-size: 10px; color: #858585; flex-shrink: 0; }
.recent-status.running { color: #a5b5a2; }
.recent-status.failed { color: #d59595; }
.recent-row time { color: #686868; font-size: 10px; margin-left: 9px; }
.row-arrow { color: #626262; }
.list-message { padding: 23px 0; font-size: 12px; color: #777; }
.list-error { color: #d59595; }
.list-error button { background: transparent; color: #ccc; margin-left: 10px; text-decoration: underline; }
.home-footnote { margin-top: 30px; font-size: 10px; color: #666; text-align: center; }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border: 0; }
@media (max-width: 600px) { .home-content { padding: 36px 20px; } .workspace-topbar { padding: 0 20px; } .workspace-label { display: none; } .composer-footer { padding-left: 12px; } .character-count { display: none; } .recent-status { display: none; } }
</style>
