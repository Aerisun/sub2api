package service

import (
	"encoding/json"
	"errors"
	"math"
	"sort"
	"strings"

	"github.com/tidwall/gjson"
	"github.com/tidwall/sjson"
)

const (
	nvidiaEmbeddingHost              = "https://integrate.api.nvidia.com"
	nvidiaRerankHost                 = "https://ai.api.nvidia.com"
	nvidiaPoolHost                   = "http://127.0.0.1:8096"
	nvidiaEmbeddingModel             = "nvidia/nemotron-3.5-embed-8b"
	nvidiaRerankModel                = "nvidia/nemotron-3.5-rerank-8b"
	nvidiaRerankPath                 = "/v1/retrieval/" + nvidiaRerankModel + "/reranking"
	nvidiaDefaultEmbeddingDimensions = 2560
)

func nvidiaVectorModel(baseURL, model string, capability OpenAIEndpointCapability) string {
	base := strings.TrimSuffix(strings.TrimRight(baseURL, "/"), "/v1")
	switch capability {
	case OpenAIEndpointCapabilityEmbeddings:
		if (base == nvidiaEmbeddingHost || base == nvidiaPoolHost) && model == nvidiaEmbeddingModel {
			return nvidiaEmbeddingModel
		}
	case OpenAIEndpointCapabilityRerank:
		if (base == nvidiaRerankHost || base == nvidiaPoolHost) && model == nvidiaRerankModel {
			return nvidiaRerankModel
		}
	}
	return ""
}

type nvidiaPassage struct {
	Text string `json:"text"`
}

func prepareNVIDIAVectorBody(body []byte, model string) ([]byte, error) {
	if model == nvidiaRerankModel {
		documents := gjson.GetBytes(body, "documents").Array()
		request := struct {
			Model    string          `json:"model"`
			Query    nvidiaPassage   `json:"query"`
			Passages []nvidiaPassage `json:"passages"`
			Truncate string          `json:"truncate,omitempty"`
		}{
			Model: model, Query: nvidiaPassage{Text: gjson.GetBytes(body, "query").String()},
			Passages: make([]nvidiaPassage, len(documents)), Truncate: gjson.GetBytes(body, "truncate").String(),
		}
		for index, document := range documents {
			request.Passages[index].Text = document.String()
		}
		return json.Marshal(request)
	}

	result, err := sjson.SetBytes(body, "model", model)
	if err != nil {
		return nil, err
	}
	if gjson.GetBytes(body, "input_type").Type == gjson.Null {
		result, err = sjson.SetBytes(result, "input_type", "passage")
		if err != nil {
			return nil, err
		}
	}
	if gjson.GetBytes(body, "dimensions").Type == gjson.Null {
		return sjson.SetBytes(result, "dimensions", nvidiaDefaultEmbeddingDimensions)
	}
	return result, nil
}

func formatNVIDIAVectorResponse(response, request []byte, model, requestedModel string) ([]byte, error) {
	if model == nvidiaEmbeddingModel {
		if !gjson.ValidBytes(response) || !gjson.GetBytes(response, "data").IsArray() {
			return nil, errors.New("invalid embedding data")
		}
		return sjson.SetBytes(response, "model", requestedModel)
	}

	var native struct {
		Rankings []struct {
			Index *int     `json:"index"`
			Logit *float64 `json:"logit"`
		} `json:"rankings"`
		Usage json.RawMessage `json:"usage"`
	}
	if err := json.Unmarshal(response, &native); err != nil {
		return nil, err
	}
	count := len(gjson.GetBytes(request, "documents").Array())
	if count == 0 || len(native.Rankings) != count {
		return nil, errors.New("incomplete NVIDIA rankings")
	}
	seen := make([]bool, count)
	for _, rank := range native.Rankings {
		if rank.Index == nil || rank.Logit == nil || *rank.Index < 0 || *rank.Index >= count || seen[*rank.Index] {
			return nil, errors.New("invalid NVIDIA ranking entry")
		}
		seen[*rank.Index] = true
	}
	sort.Slice(native.Rankings, func(i, j int) bool {
		a, b := native.Rankings[i], native.Rankings[j]
		if *a.Logit == *b.Logit {
			return *a.Index < *b.Index
		}
		return *a.Logit > *b.Logit
	})
	if top := gjson.GetBytes(request, "top_n").Int(); top > 0 && top < int64(count) {
		count = int(top)
	}
	type result struct {
		Index          int     `json:"index"`
		RelevanceScore float64 `json:"relevance_score"`
	}
	results := make([]result, count)
	for i, rank := range native.Rankings[:count] {
		results[i] = result{Index: *rank.Index, RelevanceScore: 1 / (1 + math.Exp(-*rank.Logit))}
	}
	return json.Marshal(struct {
		Model   string          `json:"model"`
		Object  string          `json:"object"`
		Results []result        `json:"results"`
		Usage   json.RawMessage `json:"usage,omitempty"`
	}{Model: requestedModel, Object: "list", Results: results, Usage: native.Usage})
}
