package service

import "strings"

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
	return canonical, true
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
