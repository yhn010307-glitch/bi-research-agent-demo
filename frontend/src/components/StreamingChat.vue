<script setup lang="ts">
import { ref, reactive, nextTick, onMounted, onUnmounted, watch } from 'vue'
import { marked } from 'marked'
import { sanitizeMarkdownHtml } from '@/utils/markdown'

interface Message {
  id: string
  role: 'user' | 'assistant'
  content: string
  streaming?: boolean
  stopped?: boolean
}

const props = defineProps<{
  sessionId: string
  sessionTopic?: string
  // Keep the former parent interface compatible. Report edits live in the reader.
  fusionMode?: 'replace' | 'fusion' | null
  selectedText?: string
  fusionProcessing?: boolean
}>()

const emit = defineEmits<{
  fusionConfirm: [revisedText: string]
  cancelFusion: []
  usageChanged: []
  upgradeToFusion: [mode: 'replace' | 'fusion', contextText: string]
}>()

const messages = ref<Message[]>([])
const inputText = ref('')
const isLoading = ref(false)
const historyError = ref('')
const messagesContainer = ref<HTMLElement | null>(null)
const inputElement = ref<HTMLTextAreaElement | null>(null)
const exampleQuestions = [
  { label: '解释术语', question: '请用通俗的话解释报告中的主要术语。' },
  { label: '理解方法', question: '报告中的方法是怎么工作的？请一步一步解释。' },
  { label: '梳理结论', question: '报告的核心结论是什么？哪些证据支持它？' },
]
let activeStream: EventSource | null = null
let requestVersion = 0

function disconnect() {
  requestVersion++
  activeStream?.close()
  activeStream = null
  isLoading.value = false
  for (const message of messages.value) message.streaming = false
}

function stopReceiving() {
  if (!isLoading.value) return
  const pending = messages.value.find(message => message.streaming)
  if (pending) pending.stopped = true
  disconnect()
  emit('usageChanged')
}

async function loadHistory() {
  if (!props.sessionId) return
  const historySessionId = props.sessionId
  const version = requestVersion
  historyError.value = ''
  try {
    const res = await fetch(`/memory/history/${encodeURIComponent(historySessionId)}`)
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data = await res.json()
    if (historySessionId !== props.sessionId || version !== requestVersion) return
    if (Array.isArray(data.messages)) {
      messages.value = data.messages.map((message: any) => ({
        id: String(message.id),
        role: message.role as 'user' | 'assistant',
        content: message.content,
      }))
      nextTick(scrollToBottom)
    }
  } catch (error) {
    if (historySessionId !== props.sessionId || version !== requestVersion) return
    historyError.value = '历史问答暂时加载失败，可重新加载。'
    console.error('Failed to load chat history:', error)
  }
}

function useExample(question: string) {
  if (isLoading.value || !props.sessionId) return
  inputText.value = question
  nextTick(() => inputElement.value?.focus())
}

async function sendMessage() {
  if (!inputText.value.trim() || isLoading.value || !props.sessionId) return

  const version = ++requestVersion
  const userText = inputText.value.trim()
  inputText.value = ''
  historyError.value = ''
  messages.value.push({ id: `user-${Date.now()}`, role: 'user', content: userText })

  const assistantMsg = reactive<Message>({
    id: `assistant-${Date.now()}`, role: 'assistant', content: '', streaming: true,
  })
  messages.value.push(assistantMsg)
  isLoading.value = true
  nextTick(scrollToBottom)

  try {
    const url = `/memory/chat/stream?session_id=${encodeURIComponent(props.sessionId)}&message=${encodeURIComponent(userText)}`
    const sse = new EventSource(url)
    activeStream = sse

    const finish = () => {
      assistantMsg.streaming = false
      isLoading.value = false
      sse.close()
      if (activeStream === sse) activeStream = null
      emit('usageChanged')
      nextTick(scrollToBottom)
    }

    sse.onmessage = (event) => {
      if (version !== requestVersion || !assistantMsg.streaming) return
      try {
        const data = JSON.parse(event.data)
        if (data.type === 'token') {
          assistantMsg.content += data.content
          nextTick(scrollToBottom)
        } else if (data.type === 'done') {
          finish()
        } else if (data.type === 'error') {
          assistantMsg.content = `错误：${data.message || data.detail || '未知错误'}`
          finish()
        }
      } catch (error) {
        console.error('SSE parse error:', error)
      }
    }

    sse.onerror = () => {
      if (version !== requestVersion || !assistantMsg.streaming) return
      assistantMsg.content = assistantMsg.content
        ? `${assistantMsg.content}\n\n连接中断，以上回答可能不完整。`
        : '连接中断，请重新发送问题。'
      finish()
    }
  } catch (error) {
    assistantMsg.content = '发送失败，请重新发送问题。'
    assistantMsg.streaming = false
    isLoading.value = false
    activeStream = null
    emit('usageChanged')
  }
}

function scrollToBottom() {
  if (messagesContainer.value) messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    void sendMessage()
  }
}

function renderContent(message: Message): string {
  let html = marked(message.content) as string
  if (message.streaming && message.content) html += '<span class="typing-cursor">▍</span>'
  return sanitizeMarkdownHtml(html)
}

onMounted(() => { void loadHistory() })
onUnmounted(disconnect)
watch(() => props.sessionId, () => {
  disconnect()
  messages.value = []
  inputText.value = ''
  historyError.value = ''
  void loadHistory()
})

// Retain the parent reader's existing history interface; these methods do not edit reports.
function prependContext(contextText: string) {
  messages.value = [{ id: `context-${Date.now()}`, role: 'assistant', content: contextText }]
  nextTick(scrollToBottom)
}

function getMessages(): Message[] {
  return messages.value
}

function restoreMessages(history: Message[]) {
  messages.value = history
  nextTick(scrollToBottom)
}

defineExpose({ prependContext, getMessages, restoreMessages })
</script>

<template>
  <section class="streaming-chat" aria-label="报告问答">
    <header class="chat-header">
      <div class="header-title">
        <svg aria-hidden="true" viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.6">
          <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
        </svg>
        <h2>报告问答</h2>
      </div>
      <span class="context-badge">当前报告</span>
    </header>
    <div class="chat-context">
      <p>对不懂的内容提问，回答不会改动正文。</p>
      <p v-if="sessionTopic" class="session-topic" :title="sessionTopic">{{ sessionTopic }}</p>
    </div>

    <div v-if="historyError" class="history-error" role="status">
      <span>{{ historyError }}</span>
      <button type="button" @click="loadHistory" :disabled="isLoading">重新加载</button>
    </div>

    <div ref="messagesContainer" class="messages-container" role="log" aria-label="报告问答消息" aria-live="polite">
      <div v-if="messages.length === 0" class="empty-hint">
        <div class="empty-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="25" height="25" fill="none" stroke="currentColor" stroke-width="1.4">
            <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v17H6.5A2.5 2.5 0 0 1 4 17.5zM4 17.5A2.5 2.5 0 0 1 6.5 15H20M8 7h8M8 10h5" />
          </svg>
        </div>
        <h3>读到不懂的地方？</h3>
        <p>可以问概念、方法，也可以追问结论依据。</p>
        <div class="example-questions">
          <button v-for="example in exampleQuestions" :key="example.label" type="button" :disabled="isLoading || !sessionId" @click="useExample(example.question)">
            <span>{{ example.label }}</span>
            <svg aria-hidden="true" viewBox="0 0 20 20" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M5 15 15 5M5 5h10v10" /></svg>
          </button>
        </div>
      </div>

      <article v-for="message in messages" :key="message.id" :class="['message', message.role]">
        <div class="message-author">{{ message.role === 'user' ? '你' : '报告助手' }}</div>
        <div v-if="message.content" class="bubble" v-html="renderContent(message)"></div>
        <div v-else-if="message.streaming" class="waiting-message"><span class="waiting-dot"></span>正在思考…</div>
        <p v-if="message.stopped" class="stopped-message">已停止接收，回答可能不完整。</p>
      </article>
    </div>

    <footer class="composer-area">
      <div class="input-area">
        <textarea ref="inputElement" v-model="inputText" aria-label="向报告助手提问" placeholder="询问这份报告的内容…" :disabled="isLoading || !sessionId" rows="3" @keydown="handleKeydown"></textarea>
        <div class="composer-actions">
          <span class="keyboard-hint">Enter 发送 · Shift + Enter 换行</span>
          <button v-if="isLoading" type="button" class="send-btn stop-btn" aria-label="停止接收回答" title="仅停止本页面接收，不保证停止服务端生成或计费" @click="stopReceiving">
            <svg aria-hidden="true" viewBox="0 0 20 20" width="15" height="15" fill="currentColor"><rect x="5" y="5" width="10" height="10" rx="1.5" /></svg>
          </button>
          <button v-else type="button" class="send-btn" aria-label="发送问题" :disabled="!inputText.trim() || !sessionId" @click="sendMessage">
            <svg aria-hidden="true" viewBox="0 0 20 20" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M10 16V4M5 9l5-5 5 5" /></svg>
          </button>
        </div>
      </div>
      <p class="composer-note">围绕当前报告提问，随时回看讨论。</p>
    </footer>
  </section>
</template>

<style scoped>
.streaming-chat {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  min-width: 0;
  overflow: hidden;
  background: var(--work-surface, #202020);
  color: var(--work-text, #e5e5e5);
}
.chat-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 20px 20px 13px; }
.header-title { display: flex; align-items: center; gap: 9px; min-width: 0; }
.header-title h2 { margin: 0; font-size: 14px; font-weight: 600; }
.header-title svg { color: #b3b3b3; flex-shrink: 0; }
.context-badge { font-size: 10px; color: #b7b7b7; border: 1px solid var(--work-border, #333); border-radius: 5px; padding: 3px 6px; white-space: nowrap; }
.chat-context { padding: 0 20px 16px; border-bottom: 1px solid var(--work-border, #333); }
.chat-context p { margin: 0; font-size: 12px; line-height: 1.7; color: var(--work-muted, #909090); }
.chat-context .session-topic { margin-top: 6px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 11px; }
.messages-container { flex: 1; min-height: 0; overflow-y: auto; overflow-x: hidden; padding: 24px 20px; scrollbar-width: thin; scrollbar-color: #444 transparent; }
.empty-hint { display: flex; flex-direction: column; align-items: flex-start; justify-content: center; min-height: 65%; }
.empty-icon { display: flex; align-items: center; justify-content: center; width: 43px; height: 43px; border: 1px solid var(--work-border, #333); border-radius: 12px; color: #bdbdbd; margin-bottom: 19px; }
.empty-hint h3 { font-size: 16px; line-height: 1.5; font-weight: 500; margin: 0 0 8px; }
.empty-hint > p { font-size: 12px; line-height: 1.8; color: var(--work-muted, #909090); margin: 0 0 22px; }
.example-questions { display: flex; flex-direction: column; gap: 8px; width: 100%; }
.example-questions button { display: flex; align-items: center; justify-content: space-between; gap: 12px; border: 1px solid var(--work-border, #333); border-radius: 8px; padding: 12px; color: #bdbdbd; background: transparent; font: inherit; font-size: 12px; text-align: left; cursor: pointer; }
.example-questions button:hover:not(:disabled) { color: var(--work-text, #e5e5e5); background: var(--work-elevated, #282828); border-color: #4a4a4a; }
.example-questions button svg { color: #777; }
.message { min-width: 0; margin-bottom: 28px; }
.message:last-child { margin-bottom: 0; }
.message-author { font-size: 11px; font-weight: 500; color: #999; margin-bottom: 9px; }
.message.user .message-author { text-align: right; }
.bubble { min-width: 0; font-size: 13px; line-height: 1.85; overflow-wrap: anywhere; }
.message.user .bubble { margin-left: 24px; border: 1px solid #383838; border-radius: 12px 12px 3px 12px; padding: 11px 13px; background: var(--work-elevated, #282828); }
.bubble :deep(p) { margin: 0 0 12px; }
.bubble :deep(p:last-child) { margin-bottom: 0; }
.bubble :deep(h1), .bubble :deep(h2), .bubble :deep(h3) { font-size: 14px; line-height: 1.6; margin: 20px 0 8px; }
.bubble :deep(a) { color: #c6d8e8; text-underline-offset: 3px; }
.bubble :deep(ul), .bubble :deep(ol) { padding-left: 20px; margin: 10px 0; }
.bubble :deep(code) { font-size: 11px; padding: 2px 5px; border-radius: 4px; background: #303030; }
.bubble :deep(pre) { max-width: 100%; overflow-x: auto; padding: 13px; border: 1px solid #393939; border-radius: 8px; background: #191919; white-space: pre; }
.bubble :deep(pre code) { padding: 0; background: transparent; }
.bubble :deep(table) { display: block; max-width: 100%; overflow-x: auto; border-collapse: collapse; font-size: 12px; }
.bubble :deep(td), .bubble :deep(th) { border: 1px solid #444; padding: 7px; }
.bubble :deep(blockquote) { border-left: 2px solid #555; padding-left: 12px; margin: 14px 0; color: #aaa; }
.bubble :deep(img) { max-width: 100%; height: auto; }
.bubble :deep(.typing-cursor) { display: inline-block; color: #bfbfbf; animation: blink 1s ease-in-out infinite; }
.waiting-message { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--work-muted, #909090); }
.waiting-dot { width: 6px; height: 6px; border-radius: 50%; background: #aaa; animation: blink 1s ease-in-out infinite; }
.stopped-message { color: #aaa; font-size: 11px; margin: 10px 0 0; }
.composer-area { padding: 12px 14px 14px; }
.input-area { border: 1px solid #404040; border-radius: 13px; background: var(--work-elevated, #282828); padding: 12px; }
.input-area:focus-within { border-color: #666; }
.input-area textarea { display: block; width: 100%; box-sizing: border-box; max-height: 180px; min-height: 60px; padding: 0; border: 0; outline: none; background: transparent; color: var(--work-text, #e5e5e5); resize: vertical; font-family: inherit; font-size: 13px; line-height: 1.7; }
.input-area textarea::placeholder { color: #858585; }
.input-area textarea:disabled { cursor: not-allowed; opacity: .65; }
.composer-actions { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding-top: 9px; }
.keyboard-hint { font-size: 9px; line-height: 1.5; color: #828282; }
.send-btn { width: 29px; height: 29px; display: flex; align-items: center; justify-content: center; flex-shrink: 0; border: 0; border-radius: 8px; background: var(--work-accent, #eee); color: #222; cursor: pointer; }
.send-btn:hover:not(:disabled) { background: #fff; }
.send-btn:disabled { background: #454545; color: #818181; cursor: not-allowed; }
.stop-btn { background: #414141; color: #eee; }
.stop-btn:hover:not(:disabled) { background: #505050; }
.composer-note { margin: 9px 0 0; font-size: 10px; line-height: 1.5; text-align: center; color: #858585; }
.history-error { display: flex; align-items: center; gap: 8px; padding: 10px 20px; color: #ceb79b; background: #2b2620; font-size: 11px; line-height: 1.6; }
.history-error button { border: 0; padding: 0; color: inherit; background: transparent; font: inherit; text-decoration: underline; white-space: nowrap; cursor: pointer; }
button:focus-visible { outline: 2px solid #aaa; outline-offset: 3px; }
button:disabled { cursor: not-allowed; opacity: .55; }
@keyframes blink { 0%, 100% { opacity: 1; } 50% { opacity: .25; } }
@media (prefers-reduced-motion: reduce) { .waiting-dot, .bubble :deep(.typing-cursor) { animation: none; } }
</style>
