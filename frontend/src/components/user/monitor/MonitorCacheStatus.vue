<template>
  <section
    class="cache-checks flex min-w-0 flex-col justify-evenly rounded-xl border border-gray-100 bg-gray-50/80 px-2.5 dark:border-dark-700/50 dark:bg-dark-900/40"
    :class="detail ? 'py-3 text-xs' : 'py-1 text-[11px]'"
  >
    <div
      v-for="row in rows"
      :key="row.name"
      class="flex items-center justify-between gap-1 font-medium text-gray-600 dark:text-gray-300"
      :class="detail ? 'flex-wrap py-1' : 'whitespace-nowrap'"
      :title="row.description"
      :aria-label="row.description"
      :data-cache="row.name"
      :data-status="row.status"
    >
      <span>{{ t('monitorCommon.cache.' + row.name) }}</span>
      <span v-if="detail" class="text-gray-500 dark:text-gray-400">{{ row.summary }}</span>
      <span v-if="row.status === 'pending'" aria-hidden="true" class="w-4 text-center text-gray-400">—</span>
      <Icon
        v-else
        :name="row.status === 'hit' ? 'check' : row.status === 'miss' ? 'x' : 'exclamationCircle'"
        :class="colors[row.status]"
        class="shrink-0"
        :stroke-width="2.5"
        size="sm"
        aria-hidden="true"
      />
    </div>
    <p v-if="detail" class="mt-2 text-gray-500 dark:text-gray-400">{{ t('monitorCommon.cache.cadence') }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { CacheClient, MonitorCacheCheck, UserMonitorView } from '@/api/channelMonitor'
import Icon from '@/components/icons/Icon.vue'

const props = defineProps<{ item: UserMonitorView; detail?: boolean }>()
const { t, locale } = useI18n()
type CheckState = MonitorCacheCheck['status'] | 'pending'
const colors = {
  hit: 'text-emerald-600 dark:text-emerald-400',
  miss: 'text-amber-600 dark:text-amber-400',
  error: 'text-red-500 dark:text-red-400',
}

function state(client: CacheClient, check?: MonitorCacheCheck): CheckState {
  if (!check) return 'pending'
  if (check.tool_ok === false) return 'error'
  if (check.status === 'hit' && client !== 'retrieval' && !(check.read_tokens > 0)) return 'miss'
  return check.status
}

function describe(client: CacheClient) {
  const check = props.item.cache_checks?.[client]
  const status = state(client, check)
  const parts = [t('monitorCommon.cache.' + status)]
  if (check) {
    if (typeof check.tool_ok === 'boolean') parts.push(t('monitorCommon.cache.' + (check.tool_ok ? 'toolOK' : 'toolFailed')))
    if (check.read_tokens > 0) {
      parts.push(t('monitorCommon.cache.read', { count: check.read_tokens.toLocaleString(locale.value) }))
    }
    if (check.reason?.startsWith('http_')) parts.push('HTTP ' + check.reason.slice(5))
    parts.push(new Date(check.checked_at).toLocaleString(locale.value, { dateStyle: 'short', timeStyle: 'short' }))
  }
  const summary = parts.join(' · ')
  return { name: client, status, summary, description: t('monitorCommon.cache.' + client) + ' · ' + summary }
}

const rows = computed(() => {
  if (props.item.api_mode === 'embeddings' || props.item.api_mode === 'rerank') return [describe('retrieval')]
  const codex = describe('codex')
  const claude = [describe('claude_code'), describe('claude_vscode')]
  if (props.detail) return [codex, ...claude]
  const status: CheckState = (['error', 'miss', 'pending'] as const).find(s => claude.some(row => row.status === s)) ?? 'hit'
  return [codex, { name: 'claude', status, summary: '', description: claude.map(row => row.description).join('\n') } as const]
})
</script>

<style scoped>
@container (max-width: 330px) {
  .cache-checks { padding-inline: 6px; font-size: 10px; }
}
</style>
