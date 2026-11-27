<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import type { ReportOutcome } from '@/types'

const router = useRouter()

const props = defineProps<{
  id: string
  topic: string
  status: string
  reportOutcome?: ReportOutcome | null
  createdAt: string | null
  updatedAt: string | null
  stats: {
    episodic_count: number
    working_count: number
    report_chars: number
    qa_count: number
    last_message: string | null
    last_message_role: string | null
  }
}>()

const emit = defineEmits<{
  (e: 'continue', id: string): void
  (e: 'delete', id: string): void
}>()

const deleteSession = (e: MouseEvent) => {
  e.stopPropagation()
  if (confirm('确定要删除这个会话吗？删除后无法恢复。')) {
    emit('delete', props.id)
  }
}

const statusLabel = computed(() => {
  const map: Record<string, string> = {
    created: '待开始',
    running: '进行中',
    completed: '已完成',
    failed: '失败',
    cancelled: '已取消',
  }
  if (props.status === 'failed' || props.status === 'cancelled') return map[props.status]
  if (props.reportOutcome === 'insufficient') return '证据不足'
  if (props.reportOutcome === 'partial') return '部分完成'
  return map[props.status] || props.status
})

const statusClass = computed(() => {
  const map: Record<string, string> = {
    created: 'status-pending',
    running: 'status-running',
    completed: 'status-completed',
    failed: 'status-failed',
    cancelled: 'status-cancelled',
  }
  if (props.status === 'failed' || props.status === 'cancelled') return map[props.status]
  if (props.reportOutcome === 'insufficient' || props.reportOutcome === 'partial') return 'status-failed'
  return map[props.status] || 'status-pending'
})

const formatDate = (dateStr: string | null) => {
  if (!dateStr) return ''
  const d = new Date(dateStr)
  const yyyy = d.getFullYear()
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  return `${yyyy}-${mm}-${dd}`
}

const topicDisplay = computed(() =>
  props.topic.length > 60 ? props.topic.slice(0, 60) + '...' : props.topic
)

const reportSize = computed(() => {
  const chars = props.stats.report_chars
  if (chars === 0) return ''
  if (chars < 1000) return `${chars}字`
  return `${(chars / 1000).toFixed(1)}k字`
})

const handleContinue = () => {
  router.push(`/research/${props.id}`)
}
</script>

<template>
  <div class="session-card" @click="handleContinue">
    <div class="card-header">
      <span class="status-badge" :class="statusClass">{{ statusLabel }}</span>
      <div class="header-actions">
        <span class="date-badge">{{ formatDate(updatedAt || createdAt) }}</span>
        <button class="delete-btn" @click="deleteSession" title="删除会话">
          <svg viewBox="0 0 16 16" width="13" height="13" fill="currentColor">
            <path d="M11 3h1v1h3v1h-1v8a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5H1V4h3V3h1v1h6V3zM6 5v7h1V5H6zm3 0v7h1V5H9z"/>
          </svg>
        </button>
      </div>
    </div>

    <h3 class="topic">{{ topicDisplay }}</h3>

    <div class="stats-row">
      <span v-if="reportSize" class="stat-item" title="报告字数">
        <svg viewBox="0 0 16 16" width="12" height="12" fill="currentColor">
          <path d="M4 0a4 4 0 0 1 4 4v8a4 4 0 0 1-4 4H2a4 4 0 0 1-4-4V4a4 4 0 0 1 4-4h2m0-1H2a5 5 0 0 0-5 5v8a5 5 0 0 0 5 5h2a5 5 0 0 0 5-5V4a5 5 0 0 0-5-5H4m1 1v1.5L8 3v1L5.5 6.5V8H4"/>
        </svg>
        {{ reportSize }}
      </span>
      <span v-if="stats.episodic_count > 0" class="stat-item" title="情景记忆">
        <svg viewBox="0 0 16 16" width="12" height="12" fill="currentColor">
          <path d="M8 1a7 7 0 0 1 7 7v5a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a7 7 0 0 1 7-7m0 1a6 6 0 0 0-6 6v5h12V8a6 6 0 0 0-6-6"/>
        </svg>
        {{ stats.episodic_count }}记忆
      </span>
      <span v-if="stats.qa_count > 0" class="stat-item" title="问答对">
        <svg viewBox="0 0 16 16" width="12" height="12" fill="currentColor">
          <path d="M8 1a7 7 0 0 0-7 7v3l2-2H3a5 5 0 0 1 5-5m7 7a7 7 0 0 1-7-7V3a5 5 0 0 1 5 5h2a2 2 0 0 1 2 2v3l-2-2"/>
        </svg>
        {{ stats.qa_count }}问答
      </span>
      <span v-if="stats.working_count > 0" class="stat-item" title="工作记忆">
        <svg viewBox="0 0 16 16" width="12" height="12" fill="currentColor">
          <path d="M7 0H1v16h14V6l-3-3V0H7M6 1h5v4.5L13.5 8H14v7H0V1h6"/>
        </svg>
        {{ stats.working_count }}工作
      </span>
    </div>

    <div v-if="stats.last_message" class="last-message">
      <span class="role-tag">{{ stats.last_message_role === 'user' ? '我' : 'AI' }}：</span>
      {{ stats.last_message.slice(0, 80) }}{{ stats.last_message.length > 80 ? '...' : '' }}
    </div>

    <div class="card-footer">
      <button class="continue-btn">
        <svg viewBox="0 0 16 16" width="14" height="14" fill="currentColor">
          <path d="M6 2v5l4-4-4-4V2m5 12V7l4 4-4 4V9H1V7h10"/>
        </svg>
        继续研究
      </button>
    </div>
  </div>
</template>

<style scoped>
.session-card {
  background: rgba(255, 255, 255, 0.95);
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 16px;
  padding: 18px;
  cursor: pointer;
  transition: transform 0.2s, box-shadow 0.2s, border-color 0.2s;
  backdrop-filter: blur(8px);
}

.session-card:hover {
  transform: translateY(-2px);
  box-shadow: 0 12px 28px rgba(15, 23, 42, 0.1);
  border-color: rgba(59, 130, 246, 0.4);
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.delete-btn {
  width: 26px;
  height: 26px;
  border-radius: 6px;
  border: 1px solid rgba(148, 163, 184, 0.3);
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.2s;
  padding: 0;
}

.delete-btn:hover {
  background: rgba(220, 38, 38, 0.1);
  border-color: rgba(220, 38, 38, 0.4);
  color: #dc2626;
}

.status-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 8px;
}

.status-pending { background: rgba(148, 163, 184, 0.2); color: #64748b; }
.status-running { background: rgba(34, 197, 94, 0.15); color: #16a34a; }
.status-completed { background: rgba(37, 99, 235, 0.12); color: #2563eb; }
.status-failed { background: rgba(220, 38, 38, 0.12); color: #dc2626; }
.status-cancelled { background: rgba(148, 163, 184, 0.15); color: #94a3b8; }

.date {
  font-size: 12px;
  color: #94a3b8;
}

.date-badge {
  font-size: 11px;
  font-weight: 600;
  color: #475569;
  background: rgba(148, 163, 184, 0.15);
  padding: 2px 8px;
  border-radius: 6px;
  letter-spacing: 0.03em;
  border: 1px solid rgba(148, 163, 184, 0.2);
}

.topic {
  margin: 0 0 10px;
  font-size: 15px;
  font-weight: 600;
  color: #1f2937;
  line-height: 1.4;
}

.stats-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 10px;
}

.stat-item {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: #64748b;
  background: rgba(248, 250, 252, 0.9);
  padding: 3px 8px;
  border-radius: 8px;
}

.last-message {
  font-size: 12px;
  color: #64748b;
  line-height: 1.5;
  margin-bottom: 10px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.role-tag {
  font-weight: 600;
  color: #475569;
}

.card-footer {
  display: flex;
  justify-content: flex-end;
}

.continue-btn {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 14px;
  border-radius: 10px;
  border: none;
  background: linear-gradient(135deg, #2563eb, #7c3aed);
  color: white;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: opacity 0.2s, transform 0.2s;
}

.continue-btn:hover {
  opacity: 0.9;
  transform: translateY(-1px);
}
</style>
