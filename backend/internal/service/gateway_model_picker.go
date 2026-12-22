package service

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"
)

const (
	ClaudeCodeModelCatalogHeader = "X-Sub2API-Model-Catalog"
	ClaudeCodeModelCatalogValue  = "claude-code"
	claudeCodeModelAliasPrefix   = "sub2api-anthropic-"
)

// Claude Code discovers IDs containing "claude" or "anthropic".
func ClaudeCodeDiscoveryModelID(modelID string) string {
	return claudeCodeModelAliasPrefix + modelID
}

func ClaudeCodeCanonicalModelID(modelID string) (string, bool) {
	canonical, ok := strings.CutPrefix(modelID, claudeCodeModelAliasPrefix)
	if !ok || canonical == "" {
		return modelID, false
	}
	canonical = normalizeClaudeCodeLongContextModel(canonical)
	if strings.EqualFold(canonical, claudeCodeLongContextModelSuffix) {
		return modelID, false
	}
	return canonical, true
}

// Claude Code's gateway discovery reads id, display_name and description.
// The [1m] selector explicitly declares a one-million-token window to the
// client. Other window sizes must be supplied through its user configuration.
type ClaudeCodeCatalogModel struct {
	ID            string `json:"id"`
	Type          string `json:"type"`
	DisplayName   string `json:"display_name"`
	Description   string `json:"description,omitempty"`
	CreatedAt     string `json:"created_at"`
	PublicModel   string `json:"public_model"`
	ContextWindow int64  `json:"context_window,omitempty"`
}

type ClaudeCodeModelSetting struct {
	AutoCompactWindow int64 `json:"autoCompactWindow"`
}

type ClaudeCodeClientProfile struct {
	MaxContextTokens           int64                             `json:"max_context_tokens,omitempty"`
	ModelSettings              map[string]ClaudeCodeModelSetting `json:"model_settings"`
	RequiresPerModelCompaction bool                              `json:"requires_per_model_compaction"`
	HasUnknownWindow           bool                              `json:"has_unknown_window"`
}

// BuildClaudeCodeCatalogForGroup shares the effective model list and context
// metadata with the Codex catalog. The client profile is used by our setup UI;
// it is not an Anthropic API extension that Claude Code relies on for discovery.
func (s *GatewayService) BuildClaudeCodeCatalogForGroup(ctx context.Context, group *Group, modelIDs []string) ([]ClaudeCodeCatalogModel, ClaudeCodeClientProfile, error) {
	manifest, err := s.BuildCodexModelsManifestForGroup(ctx, group, "", modelIDs)
	if err != nil {
		return nil, ClaudeCodeClientProfile{}, err
	}
	var codex struct {
		Models []struct {
			Slug             string `json:"slug"`
			ContextWindow    int64  `json:"context_window"`
			MaxContextWindow int64  `json:"max_context_window"`
		} `json:"models"`
	}
	if err := json.Unmarshal(manifest, &codex); err != nil {
		return nil, ClaudeCodeClientProfile{}, err
	}
	models := make([]ClaudeCodeCatalogModel, 0, len(codex.Models))
	profile := ClaudeCodeClientProfile{ModelSettings: make(map[string]ClaudeCodeModelSetting)}
	for _, item := range codex.Models {
		window := item.MaxContextWindow
		if window <= 0 {
			window = item.ContextWindow
		}
		// A generic compatibility descriptor has no verified native window.
		if item.ContextWindow == configuredCodexFallbackContext && window == configuredCodexFallbackContext {
			window = 0
		}
		baseID := ClaudeCodeDiscoveryModelID(item.Slug)
		model := ClaudeCodeCatalogModel{
			ID: baseID, Type: "model", DisplayName: GatewayPickerModelName(item.Slug),
			CreatedAt: "2024-01-01T00:00:00Z", PublicModel: item.Slug, ContextWindow: window,
		}
		if window == 1_000_000 {
			model.ID += claudeCodeLongContextModelSuffix
		}
		if window > 0 {
			model.Description = fmt.Sprintf("Context window: %d tokens", window)
			if window > profile.MaxContextTokens {
				profile.MaxContextTokens = window
			}
		} else {
			profile.HasUnknownWindow = true
		}
		// Preserve Claude's own effort and auto-compaction defaults for native
		// Claude models. Custom models need an explicit per-model threshold.
		if !isClaudeCodexModel(item.Slug) && window >= 100_000 {
			profile.ModelSettings[baseID] = ClaudeCodeModelSetting{AutoCompactWindow: window}
		}
		models = append(models, model)
	}
	for _, model := range models {
		if model.ContextWindow != profile.MaxContextTokens {
			profile.RequiresPerModelCompaction = true
			break
		}
	}
	profile.RequiresPerModelCompaction = profile.RequiresPerModelCompaction || profile.HasUnknownWindow
	return models, profile, nil
}

var gatewayPickerNames = map[string]string{
	"gpt-6.3-astra":            "GPT-6.3 Astra",
	"gpt-6.2-sol":              "GPT-6.2 Sol",
	"gpt-6.2-astra":            "GPT-6.2 Astra",
	"gpt-6.1-terra":            "GPT-6.1 Terra",
	"gpt-6.1-sol":              "GPT-6.1 Sol",
	"gpt-6-astra":              "GPT-6 Astra",
	"gpt-6-sol":                "GPT-6 Sol",
	"gpt-6-luna":               "GPT-6 Luna",
	"gpt-5.6-luna":             "GPT-5.6 Luna",
	"gpt-5.6-sol":              "GPT-5.6 Sol",
	"gpt-5.6-terra":            "GPT-5.6 Terra",
	"claude-fable-5-2":         "Claude Fable 5.2",
	"claude-opus-5-5":          "Claude Opus 5.5",
	"claude-sonnet-5-5":        "Claude Sonnet 5.5",
	"claude-sonnet-4-6":        "Claude Sonnet 4.6",
	"claude-haiku-5-5":         "Claude Haiku 5.5",
	"deepseek-v4.1-flash-1017": "DeepSeek V4.1 Flash 1017",
	"deepseek-v4.1-flash-1214": "DeepSeek V4.1 Flash 1214",
	"qwen3.8-flash":            "Qwen 3.8 Flash",
	"glm-5.3-flash":            "GLM 5.3 Flash",
	"minimax-m3.1-flash":       "MiniMax M3.1 Flash",
	"nemotron-3-ultra":         "Nemotron 3 Ultra",
	"nemotron-3.5-lightning":   "Nemotron 3.5 Lightning",
	"laguna-xs-2.1":            "Laguna XS 2.1",
	"step-5-preview":           "Step 5 Preview",

	"nemotron-3.5-super-vl": "Nemotron 3.5 Super VL",
}

func GatewayPickerModelName(modelID string) string {
	if name := gatewayPickerNames[strings.ToLower(codexProviderQualifiedModelID(modelID))]; name != "" {
		return name
	}
	return modelID
}
