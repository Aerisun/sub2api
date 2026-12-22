import { readFileSync } from 'node:fs'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import aerisunModels from '@/config/aerisunModels.json'
import claudeModelWindows from '@/config/claudeModelWindows.json'
import { fallbackClaudeContextProfile } from '@/utils/claudeModelConfig'

const guideFetch = vi.fn()

beforeAll(() => {
  vi.stubGlobal('fetch', guideFetch.mockRejectedValue(new Error('offline')))
  vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: false, addEventListener: vi.fn() })))
  localStorage.clear()
  document.documentElement.innerHTML = readFileSync('public/api-guide.html', 'utf8')
  window.eval(readFileSync('public/api-docs.js', 'utf8'))
  window.eval(readFileSync('public/api-guide-builder.js', 'utf8'))
  document.dispatchEvent(new Event('DOMContentLoaded'))
})

afterAll(() => {
  localStorage.clear()
  vi.unstubAllGlobals()
})

describe('API guide client configurations', () => {
  it('loads once offline and keeps the guide model list in sync with the shared catalog', () => {
    const buttons = document.querySelectorAll('[data-model-id]')
    expect(document.querySelectorAll('.docs-builder')).toHaveLength(1)
    expect(document.getElementById('models-count')?.textContent).toBe(buttons.length + ' 个模型')
    const chat = [...document.querySelectorAll<HTMLElement>('[data-model-kind="chat"]')].map(el => el.dataset.modelId)
    expect(chat).toEqual(Object.keys(aerisunModels))
    for (const button of document.querySelectorAll<HTMLElement>('[data-claude-context-window]')) {
      expect(Number(button.dataset.claudeContextWindow)).toBe(claudeModelWindows[button.dataset.modelId as keyof typeof claudeModelWindows])
    }
    expect(chat.some(id => id?.startsWith('gemini-'))).toBe(false)
    expect(chat).not.toContain('minimax-m3.1-flash')
    expect(chat).not.toContain('qwen3.8-max')
    expect(document.querySelector('[href="#opencode"], [href="#ccswitch"], #opencode, #ccswitch')).toBeNull()
    const search = document.querySelector<HTMLInputElement>('#models-search')!
    search.value = 'GEMINI'
    search.dispatchEvent(new Event('input'))
    expect(document.getElementById('models-count')?.textContent).toBe('0 个模型')
    search.value = ''
    search.dispatchEvent(new Event('input'))
    document.getElementById('direct-tab-windows')!.click()
    expect(document.getElementById('direct-panel-windows')!.hidden).toBe(false)
    expect(document.getElementById('direct-panel-linux')!.hidden).toBe(true)
  })

  it('configures Codex model discovery and Aerisun search', () => {
    const config = document.getElementById('codex-code')!.textContent!
    expect(config).toMatch(/\[features\]\s+api_key_model_discovery = true/)
    expect(config).toContain('model_catalog_url = "https://aerisun.top/sub2api/backend-api/codex/models"')
    expect(config).toContain('approval_policy = "never"')
    expect(config).toContain('sandbox_mode = "danger-full-access"')
    expect(config).toContain('web_search = "live"')
    expect(config).toContain('[mcp_servers.aerisun_search]')
    expect(config).toContain('url = "https://aerisun.top/sub2api/v1/tools/mcp"')
    expect(config).toContain('enabled_tools = ["web_search"]')
    expect(config).not.toMatch(/^\s*model\s*=|model_catalog_json/m)
  })

  it('includes the connection and permissions in a single VS Code settings file', () => {
    const code = document.getElementById('claude-settings-code')!
    const config = JSON.parse(code.textContent!)
    expect(config).toEqual({
      env: {
        ANTHROPIC_BASE_URL: 'https://aerisun.top/sub2api',
        ANTHROPIC_AUTH_TOKEN: 'sk-REPLACE_WITH_YOUR_API_KEY',
        ANTHROPIC_API_KEY: '',
        CLAUDE_CODE_OAUTH_TOKEN: '',
        ANTHROPIC_MODEL: '',
        ANTHROPIC_DEFAULT_MODEL: '',
        ANTHROPIC_CUSTOM_HEADERS: 'X-Sub2API-Model-Catalog: claude-code',
        CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY: '1',
        CLAUDE_CODE_GATEWAY_MODEL_DISCOVERY_TIMEOUT_MS: '8000',
        CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT: '0',
        CLAUDE_CODE_MAX_CONTEXT_TOKENS: '1000000',
        CLAUDE_CODE_DISABLE_1M_CONTEXT: '0',
        CLAUDE_CODE_EFFORT_LEVEL: '',
        DISABLE_PROMPT_CACHING: '0',
        CLAUDE_CODE_SUBAGENT_MODEL: 'inherit',
        CLAUDE_CODE_SUBAGENT_MODEL_FORCE: '1'
      },
      effortLevel: 'medium',
      availableModels: ['sub2api-anthropic'],
      modelPicker: {replaceBuiltInOptions: false, options: []},
      permissions: {defaultMode: 'bypassPermissions'},
      skipDangerousModePermissionPrompt: true,
      modelSettings: fallbackClaudeContextProfile(Object.keys(aerisunModels)).model_settings
    })
    const extension = document.getElementById('vscode-code')!
    const buttons = document.querySelectorAll<HTMLButtonElement>('#vscode .docs-copy')
    expect(buttons).toHaveLength(1)
    expect(buttons[0].dataset.target).toBe(extension.id)
    expect(JSON.parse(extension.textContent!)).toEqual({
      'claudeCode.disableLoginPrompt': true,
      'claudeCode.allowDangerouslySkipPermissions': true,
      'claudeCode.initialPermissionMode': 'bypassPermissions',
      'claudeCode.environmentVariables': Object.entries(config.env).map(([name, value]) => ({
        name, value: name === 'CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT' ? '1' : value
      }))
    })
  })

  it('shows only the key selector in each client setup section', () => {
    const sections = [...document.querySelectorAll('.docs-guide-section')]
    let activeSection = 0
    const layout = sections.map((section, index) => vi.spyOn(section, 'getBoundingClientRect')
      .mockImplementation(() => new DOMRect(0, index <= activeSection ? 60 : 250, 300, 300)))
    try {
      for (const id of ['claude', 'vscode', 'codex']) {
        activeSection = sections.findIndex(section => section.id === id)
        window.dispatchEvent(new Event('hashchange'))
        const controls = document.querySelectorAll('#guide-settings .docs-builder-field:not([hidden]) label')
        expect([...controls].map(label => (label as HTMLLabelElement).htmlFor)).toEqual(['guide-key'])
      }
      activeSection = sections.findIndex(section => section.id === 'direct')
      window.dispatchEvent(new Event('hashchange'))
      expect(document.querySelector('#guide-settings .docs-builder-field:not([hidden]) label[for="guide-model"]')).not.toBeNull()
    } finally {
      layout.forEach(spy => spy.mockRestore())
    }
  })

  it('copies each client configuration with the key selected in the sidebar', async () => {
    guideFetch.mockImplementation(async (url: string, options?: RequestInit) => ({
      ok: true,
      json: async () => url === './v1/models' ? {
        sub2api_client_profile: (options?.headers as Record<string, string>).Authorization.endsWith('standard') ? {
          max_context_tokens: 872000, model_settings: {'sub2api-anthropic-gpt-6.3-astra': { autoCompactWindow: 872000 }},
          has_unknown_window: false, requires_per_model_compaction: false
        } : {
          max_context_tokens: 1000000, model_settings: {'sub2api-anthropic-deepseek-v4.1-flash-1214': { autoCompactWindow: 1000000 }},
          has_unknown_window: false, requires_per_model_compaction: false
        }
      } : ({
        code: 0,
        data: url.includes('/keys?') ? {
          total: 2,
          items: [
            {id: 1, name: '大一统', status: 'active', key: 'sk-guide-test-standard', group_id: 9},
            {id: 2, name: 'VIP', status: 'active', key: 'sk-guide-test-vip', group_id: 103}
          ]
        } : []
      })
    }))
    const writeText = vi.fn().mockResolvedValue(undefined)
    const clipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard')
    Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {writeText}})
    try {
      localStorage.setItem('auth_token', 'guide-test-session')
      window.dispatchEvent(new StorageEvent('storage', {key: 'auth_token', newValue: 'guide-test-session'}))
      const picker = document.querySelector<HTMLSelectElement>('#guide-key')!
      await vi.waitFor(() => expect(picker.disabled).toBe(false))

      for (const [id, expectedKey, expectedWindow, expectedModel] of [
        ['1', 'sk-guide-test-standard', '872000', 'gpt-6.3-astra'],
        ['2', 'sk-guide-test-vip', '1000000', 'deepseek-v4.1-flash-1214']
      ]) {
        picker.value = id
        picker.dispatchEvent(new Event('change', {bubbles: true}))
        await vi.waitFor(() => expect(JSON.parse(document.getElementById('claude-settings-code')!.textContent!).modelSettings)
          .toEqual({['sub2api-anthropic-' + expectedModel]: {autoCompactWindow: Number(expectedWindow)}}))
        const claude = document.getElementById('claude-settings-code')!.textContent!
        const vscode = document.getElementById('vscode-code')!.textContent!
        const codex = document.getElementById('codex-code')!.textContent!
        expect(JSON.parse(claude).env.ANTHROPIC_AUTH_TOKEN).toBe(expectedKey)
        expect(JSON.parse(claude).env.CLAUDE_CODE_MAX_CONTEXT_TOKENS).toBe(expectedWindow)
        expect(JSON.parse(vscode)['claudeCode.environmentVariables']).toContainEqual({
          name: 'ANTHROPIC_AUTH_TOKEN', value: expectedKey
        })
        expect(JSON.parse(vscode)['claudeCode.environmentVariables']).toContainEqual({
          name: 'CLAUDE_CODE_MAX_CONTEXT_TOKENS', value: expectedWindow
        })
        expect(codex).toContain('experimental_bearer_token = "' + expectedKey + '"')
        expect(codex).toContain('http_headers = { Authorization = "Bearer ' + expectedKey + '" }')
        for (const [selector, value] of [
          ['#claude .docs-copy', claude],
          ['#vscode .docs-copy', vscode],
          ['#codex .docs-copy', codex]
        ]) {
          document.querySelector<HTMLButtonElement>(selector)!.click()
          expect(writeText).toHaveBeenLastCalledWith(value)
          expect(value).not.toContain('REPLACE_WITH_YOUR_API_KEY')
        }
      }
    } finally {
      if (clipboard) Object.defineProperty(navigator, 'clipboard', clipboard)
      else Reflect.deleteProperty(navigator, 'clipboard')
    }
  })
})
