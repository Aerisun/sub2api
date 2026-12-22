package service

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net/url"
	"slices"
	"strings"
	"sync"

	"github.com/dgraph-io/ristretto"
	"github.com/tidwall/gjson"
	"github.com/tidwall/sjson"
)

const (
	qwenEmbeddingModel      = "qwen3.7-text-embedding"
	qwenRerankModel         = "qwen3.7-text-rerank"
	qwenEmbeddingDimensions = 2560
	qwenCompatibleRerank    = "/compatible-api/v1/reranks"
	qwenNativeEmbedding     = "/api/v1/services/embeddings/text-embedding/text-embedding"
)

type qwenVectorRequest struct {
	target        string
	path          string
	body          []byte
	embedding     bool
	native        bool
	base64        bool
	dimensions    int
	count         int
	documentCount int
}

var qwenVectorCache = sync.OnceValue(func() *ristretto.Cache {
	cache, _ := ristretto.NewCache(&ristretto.Config{
		NumCounters: 4096, MaxCost: 32 << 20, BufferItems: 64,
	})
	return cache
})

func (r *qwenVectorRequest) cacheKey(apiKeyID int64, account *Account, originalModel string) string {
	// A cache hit must belong to this authorized key and provider/model revision.
	digest := sha256.Sum256(r.body)
	return fmt.Sprintf("%d/%d/%d/%s/%s/%t/%x", apiKeyID, account.ID, account.UpdatedAt.UnixNano(),
		originalModel, r.target, r.base64, digest)
}

func prepareQwenVectorRequest(base, model string, body []byte, capability OpenAIEndpointCapability) (*qwenVectorRequest, error) {
	u, err := url.Parse(base)
	if err != nil || u.Scheme != "https" || u.Host != "cn-beijing.maas.qianwenaiapi.com" ||
		strings.TrimRight(u.Path, "/") != "/compatible-mode/v1" {
		return nil, nil
	}
	root := u.Scheme + "://" + u.Host
	switch {
	case model == qwenEmbeddingModel && capability == OpenAIEndpointCapabilityEmbeddings:
		return prepareQwenEmbedding(root, model, body)
	case model == qwenRerankModel && capability == OpenAIEndpointCapabilityRerank:
		return prepareQwenRerank(root, model, body)
	default:
		return nil, nil
	}
}

func prepareQwenEmbedding(root, model string, body []byte) (*qwenVectorRequest, error) {
	fields := gjson.GetManyBytes(body, "input", "dimensions", "encoding_format", "input_type", "text_type", "instruct", "truncate")
	input, dimension, encoding, inputType, textType, instruction, truncate := fields[0], fields[1], fields[2], fields[3], fields[4], fields[5], fields[6]
	texts := make([]string, 0)
	if input.Type == gjson.String {
		texts = append(texts, input.String())
	} else if input.IsArray() {
		for _, item := range input.Array() {
			if item.Type != gjson.String {
				return nil, errors.New("input must contain only text strings")
			}
			texts = append(texts, item.String())
		}
	}
	if len(texts) == 0 || len(texts) > 20 {
		return nil, errors.New("input must contain 1 to 20 text strings")
	}
	for _, text := range texts {
		if strings.TrimSpace(text) == "" {
			return nil, errors.New("input must contain non-empty text")
		}
	}
	dimensions := qwenEmbeddingDimensions
	if dimension.Exists() && dimension.Type != gjson.Null {
		dimensions = int(dimension.Int())
		if dimension.Type != gjson.Number || dimension.Float() != float64(dimensions) ||
			!slices.Contains([]int{256, 512, 768, 1024, 1536, 2048, 2560}, dimensions) {
			return nil, errors.New("dimensions must be 256, 512, 768, 1024, 1536, 2048 or 2560")
		}
	}
	format := encoding.String()
	if format != "" && format != "float" && format != "base64" {
		return nil, errors.New("encoding_format must be float or base64")
	}
	if err := validateLegacyQwenTruncate(truncate); err != nil {
		return nil, err
	}
	role := textType.String()
	if role == "" {
		switch inputType.String() {
		case "", "passage", "document":
			role = "document"
		case "query":
			role = "query"
		default:
			return nil, errors.New("input_type must be query or passage")
		}
	}
	if role != "query" && role != "document" {
		return nil, errors.New("text_type must be query or document")
	}
	if instruction.String() != "" && role != "query" {
		return nil, errors.New("instruct requires query input")
	}
	r := &qwenVectorRequest{embedding: true, dimensions: dimensions, count: len(texts), base64: format == "base64"}
	var wire map[string]any
	if role == "query" {
		r.path, r.native = qwenNativeEmbedding, true
		params := map[string]any{"dimension": dimensions, "text_type": role}
		if instruction.String() != "" {
			params["instruct"] = instruction.String()
		}
		wire = map[string]any{"model": model, "input": map[string]any{"texts": texts}, "parameters": params}
	} else {
		r.path = "/compatible-mode/v1/embeddings"
		wire = map[string]any{"model": model, "input": texts, "dimensions": dimensions, "encoding_format": "float"}
	}
	r.target = root + r.path
	r.body, _ = json.Marshal(wire)
	return r, nil
}

func prepareQwenRerank(root, model string, body []byte) (*qwenVectorRequest, error) {
	if err := validateLegacyQwenTruncate(gjson.GetBytes(body, "truncate")); err != nil {
		return nil, err
	}
	documents := gjson.GetBytes(body, "documents")
	count := len(documents.Array())
	top := count
	if requested := gjson.GetBytes(body, "top_n"); requested.Exists() {
		top = int(requested.Int())
	}
	r := &qwenVectorRequest{path: qwenCompatibleRerank, count: top, documentCount: count}
	wire := map[string]any{
		"model": model, "query": gjson.GetBytes(body, "query").String(),
		"documents": json.RawMessage(documents.Raw), "top_n": top,
	}
	if instruct := gjson.GetBytes(body, "instruct"); instruct.Type == gjson.String {
		wire["instruct"] = instruct.String()
	} else if instruction := gjson.GetBytes(body, "instruction"); instruction.Type == gjson.String {
		wire["instruct"] = instruction.String()
	}
	if include := gjson.GetBytes(body, "return_documents"); include.Exists() && include.Type != gjson.Null {
		if include.Type != gjson.True && include.Type != gjson.False {
			return nil, errors.New("return_documents must be a boolean")
		}
		wire["return_documents"] = include.Bool()
	}
	r.target = root + r.path
	var err error
	r.body, err = json.Marshal(wire)
	return r, err
}

func validateLegacyQwenTruncate(value gjson.Result) error {
	// The Qwen endpoints apply their documented input limits. Accept the old
	// NVIDIA mode on in-range requests so clients can keep their parameters.
	switch strings.ToLower(value.String()) {
	case "", "none", "start", "end":
		return nil
	default:
		return errors.New("truncate must be NONE, START or END")
	}
}

func (r *qwenVectorRequest) formatResponse(raw []byte, model string) ([]byte, error) {
	usage := extractOpenAIEmbeddingsUsage(raw).InputTokens
	if !gjson.ValidBytes(raw) || usage <= 0 {
		return nil, errors.New("missing or invalid Qwen retrieval usage")
	}
	if !r.embedding {
		return r.formatRankings(raw, model)
	}
	dataPath, indexKey := "data", "index"
	if r.native {
		dataPath, indexKey = "output.embeddings", "text_index"
	}
	items := gjson.GetBytes(raw, dataPath).Array()
	if len(items) != r.count {
		return nil, errors.New("incomplete Qwen embeddings")
	}
	type item struct {
		Index     int    `json:"index"`
		Object    string `json:"object"`
		Embedding any    `json:"embedding"`
	}
	results := make([]*item, r.count)
	for _, row := range items {
		index, vector := row.Get(indexKey), row.Get("embedding")
		i := int(index.Int())
		values := vector.Array()
		if index.Type != gjson.Number || index.Float() != float64(i) ||
			i < 0 || i >= r.count || results[i] != nil || len(values) != r.dimensions {
			return nil, errors.New("invalid Qwen embedding shape")
		}
		embedding := any(json.RawMessage(vector.Raw))
		var encoded []byte
		if r.base64 {
			encoded = make([]byte, 4*r.dimensions)
		}
		for j, value := range values {
			f := value.Float()
			if value.Type != gjson.Number || math.IsInf(f, 0) || math.IsNaN(f) || math.Abs(f) > math.MaxFloat32 {
				return nil, errors.New("invalid Qwen embedding value")
			}
			if r.base64 {
				binary.LittleEndian.PutUint32(encoded[j*4:], math.Float32bits(float32(f)))
			}
		}
		if r.base64 {
			embedding = encoded // JSON marshals byte slices as base64 strings.
		}
		results[i] = &item{Index: i, Object: "embedding", Embedding: embedding}
	}
	return json.Marshal(map[string]any{
		"object": "list", "model": model, "data": results,
		"usage": map[string]int{"prompt_tokens": usage, "total_tokens": usage},
	})
}

func (r *qwenVectorRequest) formatRankings(raw []byte, model string) ([]byte, error) {
	items := gjson.GetBytes(raw, "results").Array()
	if len(items) != r.count {
		return nil, errors.New("incomplete Qwen rankings")
	}
	seen := make([]bool, r.documentCount)
	for _, item := range items {
		index, score := item.Get("index"), item.Get("relevance_score")
		i := int(index.Int())
		if index.Type != gjson.Number || index.Float() != float64(i) || i < 0 || i >= len(seen) ||
			seen[i] || score.Type != gjson.Number || score.Float() < 0 || score.Float() > 1 || math.IsNaN(score.Float()) {
			return nil, errors.New("invalid Qwen ranking entry")
		}
		seen[i] = true
	}
	return sjson.SetBytes(raw, "model", model)
}
