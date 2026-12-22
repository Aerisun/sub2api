package apicompat

import (
	"encoding/json"

	"github.com/tidwall/gjson"
)

// DeepSeek-compatible responses can report cache hits at the usage root.
// Normalize this field for both the Responses and Messages converters.
func (u *ChatUsage) UnmarshalJSON(data []byte) error {
	type usageAlias ChatUsage
	if err := json.Unmarshal(data, (*usageAlias)(u)); err != nil {
		return err
	}
	if gjson.GetBytes(data, "prompt_tokens_details.cached_tokens").Exists() {
		return nil
	}
	if hits := gjson.GetBytes(data, "prompt_cache_hit_tokens"); hits.Exists() {
		if u.PromptTokensDetails == nil {
			u.PromptTokensDetails = &ChatTokenDetails{}
		}
		u.PromptTokensDetails.CachedTokens = max(int(hits.Int()), 0)
	}
	return nil
}

// ChatTokenDetails is shared with completion details, which must not acquire
// an input-only cached_tokens field. Keep an explicit zero on the prompt side
// when a breakdown was supplied, while preserving an absent breakdown as absent.
func (u ChatUsage) MarshalJSON() ([]byte, error) {
	type usageAlias ChatUsage
	type promptDetails struct {
		*ChatTokenDetails
		CachedTokens int `json:"cached_tokens"`
	}
	var prompt *promptDetails
	if u.PromptTokensDetails != nil {
		prompt = &promptDetails{u.PromptTokensDetails, u.PromptTokensDetails.CachedTokens}
	}
	return json.Marshal(struct {
		usageAlias
		PromptTokensDetails *promptDetails `json:"prompt_tokens_details,omitempty"`
	}{usageAlias(u), prompt})
}
