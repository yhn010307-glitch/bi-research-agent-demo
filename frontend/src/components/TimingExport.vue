<template>
  <div class="timing-export">
    <button class="timing-export-button" :disabled="!sessionId" @click="downloadTiming">下载运行记录</button>
    <p role="status">{{ message || '导出当前标签页保存的本次研究耗时。' }}</p>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'

const props = defineProps<{ sessionId: string }>()
const message = ref('')

function downloadTiming() {
  if (!props.sessionId) return
  const records: { key: string; raw: string | null }[] = []
  const samples: Record<string, unknown>[] = []
  const errors: { key: string; reason: string }[] = []
  try {
    // Same tab/origin only. Do not read currentResearch, other sessions or keys.
    const prefix = `researchDeliveryTiming:${props.sessionId}:`
    for (let i = 0; i < sessionStorage.length; i++) {
      const key = sessionStorage.key(i)
      if (!key?.startsWith(prefix)) continue
      const raw = sessionStorage.getItem(key)
      records.push({ key, raw })
      try {
        const sample = JSON.parse(raw ?? '')
        if (!sample || sample.sessionId !== props.sessionId || key !== `researchDeliveryTiming:${sample.sampleId}`) {
          throw new Error('Mismatched timing identity')
        }
        samples.push(sample)
      } catch {
        errors.push({ key, reason: 'Invalid JSON or timing identity; original value retained' })
      }
    }
    const payload = { format: 'research_delivery_timing_v1', sessionId: props.sessionId, samples, records, errors }
    const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2) + '\n'], { type: 'application/json;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = url
    link.download = `research-timing-${encodeURIComponent(props.sessionId)}.json`
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 0)
    message.value = samples.length ? `已导出 ${samples.length} 条记录；解析异常 ${errors.length} 条。`
      : `当前标签页没有可解析的本次研究计时；解析异常 ${errors.length} 条。`
  } catch {
    message.value = '无法读取或下载本地运行记录。'
  }
}
</script>

<style scoped>
.timing-export { padding: 12px 16px; border-top: 1px solid var(--border-color, #343434); }
.timing-export-button { border: 1px solid #555; border-radius: 6px; padding: 6px 10px; background: transparent; color: inherit; cursor: pointer; }
.timing-export-button:disabled { opacity: .5; cursor: default; }
p { font-size: 12px; color: #999; margin: 8px 0 0; }
</style>
