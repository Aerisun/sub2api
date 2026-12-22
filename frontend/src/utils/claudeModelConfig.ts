import modelWindows from '@/config/claudeModelWindows.json'

export const claudeAliasPrefix = 'sub2api-anthropic-'

interface ClaudeModelSetting {
  autoCompactWindow: number
}

export interface ClaudeContextProfile {
  max_context_tokens?: number
  model_settings: Record<string, ClaudeModelSetting>
  requires_per_model_compaction: boolean
  has_unknown_window: boolean
}

export function fallbackClaudeContextProfile(models: string[]): ClaudeContextProfile {
  const windows = modelWindows as Record<string, number | undefined>
  const limits = models.map(model => windows[model.toLowerCase()] ?? 0)
  const maximum = Math.max(0, ...limits)
  const unknown = limits.some(window => window === 0)
  const settings: ClaudeContextProfile['model_settings'] = {}
  for (const [index, model] of models.entries()) {
    const window = limits[index]
    if (!model.toLowerCase().startsWith('claude-') && window >= 100000) {
      settings[claudeAliasPrefix + model] = { autoCompactWindow: window }
    }
  }
  return {
    max_context_tokens: maximum || undefined,
    model_settings: settings,
    requires_per_model_compaction: limits.some(window => window !== maximum),
    has_unknown_window: unknown
  }
}

export function claudeContextEnvironment(profile: ClaudeContextProfile, hasModelSettings: boolean): Record<string, string> {
  const allowReactiveCompaction = profile.has_unknown_window || !profile.max_context_tokens ||
    (!hasModelSettings && profile.requires_per_model_compaction)
  return {
    CLAUDE_CODE_MAX_CONTEXT_TOKENS: profile.max_context_tokens ? String(profile.max_context_tokens) : '',
    CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT: allowReactiveCompaction ? '1' : '0',
    CLAUDE_CODE_DISABLE_1M_CONTEXT: '0'
  }
}

export async function fetchClaudeContextProfile(baseUrl: string, apiKey: string, signal: AbortSignal): Promise<ClaudeContextProfile | null> {
  const base = new URL(baseUrl || window.location.origin, window.location.href)
  if (base.origin !== window.location.origin) return null
  const endpoint = base.href.replace(/\/v1\/?$/, '').replace(/\/+$/, '') + '/v1/models'
  const response = await fetch(endpoint, {
    headers: { Authorization: `Bearer ${apiKey}`, 'X-Sub2API-Model-Catalog': 'claude-code' },
    cache: 'no-store', redirect: 'error', signal
  })
  if (!response.ok) return null
  const data = await response.json()
  const profile = data?.sub2api_client_profile as ClaudeContextProfile | undefined
  if (!profile || typeof profile.has_unknown_window !== 'boolean' ||
      typeof profile.requires_per_model_compaction !== 'boolean' || !profile.model_settings ||
      (profile.max_context_tokens !== undefined && (!Number.isSafeInteger(profile.max_context_tokens) || profile.max_context_tokens <= 0))) {
    return null
  }
  const modelSettings = Object.fromEntries(Object.entries(profile.model_settings).filter(([alias, settings]) =>
    alias.startsWith(claudeAliasPrefix) && Number.isSafeInteger(settings?.autoCompactWindow) && settings.autoCompactWindow >= 100000))
  return { ...profile, model_settings: modelSettings }
}
