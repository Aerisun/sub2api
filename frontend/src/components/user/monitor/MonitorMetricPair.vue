<template>
  <div class="metric-container mt-5">
    <div class="grid grid-cols-2 gap-2" :class="{ 'with-cache': $slots.default }">
      <div
        class="rounded-xl p-3 bg-gray-50/80 dark:bg-dark-900/40 border border-gray-100 dark:border-dark-700/50"
      >
        <div
          class="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-gray-400"
        >
          <Icon :name="primaryIcon" size="xs" />
          <span>{{ primaryLabel }}</span>
        </div>
        <div class="mt-1.5 text-lg font-bold font-mono tabular-nums text-gray-900 dark:text-gray-100">
          {{ primaryValue }}<span class="text-xs font-normal text-gray-400 ml-0.5">{{ primaryUnit }}</span>
        </div>
      </div>
      <div
        class="rounded-xl p-3 bg-gray-50/80 dark:bg-dark-900/40 border border-gray-100 dark:border-dark-700/50"
      >
        <div
          class="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-gray-400"
        >
          <Icon :name="secondaryIcon" size="xs" />
          <span>{{ secondaryLabel }}</span>
        </div>
        <div class="mt-1.5 text-lg font-bold font-mono tabular-nums text-gray-900 dark:text-gray-100">
          {{ secondaryValue }}<span class="text-xs font-normal text-gray-400 ml-0.5">{{ secondaryUnit }}</span>
        </div>
      </div>
      <slot />
    </div>
  </div>
</template>

<script setup lang="ts">
import Icon from '@/components/icons/Icon.vue'

defineProps<{
  primaryLabel: string
  primaryValue: string
  primaryUnit: string
  primaryIcon: 'bolt' | 'globe' | 'clock' | 'link'
  secondaryLabel: string
  secondaryValue: string
  secondaryUnit: string
  secondaryIcon: 'bolt' | 'globe' | 'clock' | 'link'
}>()
</script>

<style scoped>
.metric-container { container-type: inline-size; width: 100%; }
.with-cache { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) minmax(104px, 1.12fr); }
.with-cache > div { padding-inline: clamp(6px, 2.5cqw, 12px); }
.with-cache > div > div { white-space: nowrap; }
@container (max-width: 330px) {
  .with-cache { gap: 5px; }
  .with-cache > div > div:first-child { gap: 3px; letter-spacing: normal; font-size: 10px; }
  .with-cache > div > div:last-child { font-size: 15px; }
}
@container (max-width: 285px) {
  .with-cache { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .with-cache > :last-child:nth-child(3) { grid-column: 1 / -1; }
}
</style>
