import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import type { MonitorCacheCheck, UserMonitorView } from '@/api/channelMonitor'
import MonitorCacheStatus from '../monitor/MonitorCacheStatus.vue'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key: string) => key, locale: { value: 'zh' } }) }))
const hit: MonitorCacheCheck = { status: 'hit', read_tokens: 1200, checked_at: '2026-12-22T01:00:00Z' }
function render(checks: UserMonitorView['cache_checks'], detail = false, api_mode: UserMonitorView['api_mode'] = 'responses') {
  return mount(MonitorCacheStatus, { props: { item: { cache_checks: checks, api_mode } as UserMonitorView, detail } })
}
describe('channel monitor cache results', () => {
  it('distinguishes a failed tool return from a cache miss and old observations', () => {
    const view = render({ codex: { ...hit, tool_ok: false }, claude_code: { ...hit, tool_ok: true, status: 'miss', read_tokens: 0 }, claude_vscode: hit }, true)
    expect(view.get('[data-cache="codex"]').attributes('data-status')).toBe('error')
    expect(view.get('[data-cache="codex"]').text()).toContain('toolFailed')
    expect(view.get('[data-cache="claude_code"]').text()).toContain('toolOK')
    expect(view.get('[data-cache="claude_code"]').attributes('data-status')).toBe('miss')
    expect(view.get('[data-cache="claude_vscode"]').text()).not.toContain('toolOK')
  })
  it('requires independent hits from both Claude clients', () => {
    const checks = { codex: hit, claude_code: hit }
    expect(render(checks).get('[data-cache="codex"]').attributes('data-status')).toBe('hit')
    expect(render(checks).get('[data-cache="claude"]').attributes('data-status')).toBe('pending')
    for (const status of ['hit', 'miss', 'error'] as const) {
      const view = render({ ...checks, claude_vscode: { ...hit, status } })
      expect(view.get('[data-cache="claude"]').attributes('data-status')).toBe(status)
    }
    expect(render(checks, true).findAll('[data-cache]')).toHaveLength(3)
  })
  it('accepts result-cache evidence only on retrieval routes', () => {
    const result = { ...hit, read_tokens: 0 }
    expect(render({ codex: result }).get('[data-cache="codex"]').attributes('data-status')).toBe('miss')
    for (const mode of ['embeddings', 'rerank'] as const) {
      const view = render({ retrieval: result }, false, mode)
      expect(view.findAll('[data-cache]')).toHaveLength(1)
      expect(view.get('[data-cache="retrieval"]').attributes('data-status')).toBe('hit')
    }
  })
})
