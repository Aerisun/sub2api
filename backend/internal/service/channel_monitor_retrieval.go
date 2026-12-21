package service

import (
	"encoding/json"
	"math"

	"github.com/tidwall/gjson"
)

var providerOpenAIEmbeddingAdapter = providerAdapter{
	buildPath: func(string) string { return "/v1/embeddings" },
	buildBody: func(model, prompt string) ([]byte, error) {
		return json.Marshal(map[string]any{"model": model, "input": prompt})
	},
	buildHeaders: providerOpenAIChatAdapter.buildHeaders,
}

var providerOpenAIRerankAdapter = providerAdapter{
	buildPath: func(string) string { return "/v1/rerank" },
	buildBody: func(model, prompt string) ([]byte, error) {
		return json.Marshal(map[string]any{
			"model": model, "query": prompt, "documents": []string{"广州塔", "杭州西湖"}, "top_n": 1,
		})
	},
	buildHeaders: providerOpenAIChatAdapter.buildHeaders,
}

func isRetrievalMonitorMode(mode string) bool {
	return mode == MonitorAPIModeEmbeddings || mode == MonitorAPIModeRerank
}

func validateRetrievalProbe(mode string, body []byte, opts *CheckOptions) bool {
	if !gjson.ValidBytes(body) {
		return false
	}
	replace := bodyOverrideMode(opts) == MonitorBodyOverrideModeReplace
	if mode == MonitorAPIModeEmbeddings {
		items := gjson.GetBytes(body, "data").Array()
		if len(items) == 0 || (!replace && len(items) != 1) {
			return false
		}
		vector := items[0].Get("embedding").Array()
		if len(vector) == 0 {
			return false
		}
		if opts != nil {
			if expected := positiveNumberFromAny(opts.BodyOverride["dimensions"]); expected > 0 && len(vector) != expected {
				return false
			}
		}
		nonzero := false
		for _, value := range vector {
			f := value.Float()
			if value.Type != gjson.Number || math.IsNaN(f) || math.IsInf(f, 0) {
				return false
			}
			nonzero = nonzero || f != 0
		}
		return nonzero
	}
	result := gjson.GetBytes(body, "results").Array()
	if len(result) == 0 || (!replace && len(result) != 1) {
		return false
	}
	index, score := result[0].Get("index"), result[0].Get("relevance_score")
	return score.Type == gjson.Number && !math.IsNaN(score.Float()) && !math.IsInf(score.Float(), 0) &&
		index.Type == gjson.Number && index.Int() >= 0 && (replace || index.Float() == 1)
}

func positiveNumberFromAny(value any) int {
	switch n := value.(type) {
	case float64:
		return int(n)
	case int:
		return n
	default:
		return 0
	}
}
