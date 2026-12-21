package service

import (
	"encoding/binary"
	"encoding/json"
	"math"
	"strings"
	"testing"

	"github.com/stretchr/testify/require"
	"github.com/tidwall/gjson"
)

const qwenRetrievalTestBase = "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1"

func TestQwenEmbeddingPreservesRequestOptions(t *testing.T) {
	request, err := prepareQwenVectorRequest(qwenRetrievalTestBase, qwenEmbeddingModel,
		[]byte(`{"input":"杭州西湖","input_type":"query","instruct":"匹配景点","dimensions":256,"encoding_format":"base64","truncate":"END"}`),
		OpenAIEndpointCapabilityEmbeddings)
	require.NoError(t, err)
	require.Equal(t, qwenNativeEmbedding, request.path)
	require.JSONEq(t, `{"model":"qwen3.7-text-embedding","input":{"texts":["杭州西湖"]},"parameters":{"text_type":"query","dimension":256,"instruct":"匹配景点"}}`, string(request.body))
	vector := strings.TrimSuffix(strings.Repeat("0.5,", 256), ",")
	response, err := request.formatResponse([]byte(`{"output":{"embeddings":[{"text_index":0,"embedding":[`+vector+`]}]},"usage":{"total_tokens":6}}`), "public-embedding")
	require.NoError(t, err)
	require.Equal(t, "public-embedding", gjson.GetBytes(response, "model").String())
	require.EqualValues(t, 6, gjson.GetBytes(response, "usage.prompt_tokens").Int())
	var body struct {
		Data []struct{ Embedding []byte }
	}
	require.NoError(t, json.Unmarshal(response, &body))
	require.Len(t, body.Data[0].Embedding, 256*4)
	require.Equal(t, math.Float32bits(0.5), binary.LittleEndian.Uint32(body.Data[0].Embedding))

	request, err = prepareQwenVectorRequest(qwenRetrievalTestBase, qwenEmbeddingModel,
		[]byte(`{"input":["西湖","断桥"],"input_type":"passage"}`), OpenAIEndpointCapabilityEmbeddings)
	require.NoError(t, err)
	require.Equal(t, "/compatible-mode/v1/embeddings", request.path)
	require.JSONEq(t, `{"model":"qwen3.7-text-embedding","input":["西湖","断桥"],"dimensions":2560,"encoding_format":"float"}`, string(request.body))
	_, err = prepareQwenVectorRequest(qwenRetrievalTestBase, qwenEmbeddingModel,
		[]byte(`{"input":"西湖","dimensions":33}`), OpenAIEndpointCapabilityEmbeddings)
	require.ErrorContains(t, err, "dimensions")
}

func TestQwenRerankPreservesRequestOptions(t *testing.T) {
	request, err := prepareQwenVectorRequest(qwenRetrievalTestBase, qwenRerankModel,
		[]byte(`{"query":"西湖","documents":["广州塔","杭州西湖"],"top_n":1,"instruction":"匹配景点","return_documents":true,"truncate":"NONE"}`),
		OpenAIEndpointCapabilityRerank)
	require.NoError(t, err)
	require.Equal(t, qwenCompatibleRerank, request.path)
	require.JSONEq(t, `{"model":"qwen3.7-text-rerank","query":"西湖","documents":["广州塔","杭州西湖"],"top_n":1,"instruct":"匹配景点","return_documents":true}`, string(request.body))
	response, err := request.formatResponse([]byte(`{"results":[{"index":1,"relevance_score":0.99,"document":{"text":"杭州西湖"}}],"usage":{"total_tokens":19}}`), "public-rerank")
	require.NoError(t, err)
	require.Equal(t, "public-rerank", gjson.GetBytes(response, "model").String())
	require.Equal(t, "杭州西湖", gjson.GetBytes(response, "results.0.document.text").String())
	require.True(t, validateRetrievalProbe(MonitorAPIModeRerank, response, nil))
	require.False(t, validateRetrievalProbe(MonitorAPIModeRerank, []byte(`{"results":[{"index":0,"relevance_score":0.1}]}`), nil))
}
