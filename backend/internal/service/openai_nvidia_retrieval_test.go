package service

import (
	"testing"

	"github.com/stretchr/testify/require"
	"github.com/tidwall/gjson"
)

func TestNVIDIAEmbeddingPreservesConfiguredDimensionsAndExplicitInputType(t *testing.T) {
	model := nvidiaVectorModel(nvidiaEmbeddingHost+"/v1/", nvidiaEmbeddingModel, OpenAIEndpointCapabilityEmbeddings)
	require.Equal(t, nvidiaEmbeddingModel, model)
	require.Empty(t, nvidiaVectorModel("https://example.org", model, OpenAIEndpointCapabilityEmbeddings))
	require.Equal(t, model, nvidiaVectorModel(nvidiaPoolHost, model, OpenAIEndpointCapabilityEmbeddings))
	require.Equal(t, nvidiaRerankModel, nvidiaVectorModel(nvidiaPoolHost, nvidiaRerankModel, OpenAIEndpointCapabilityRerank))
	require.Equal(t, nvidiaPoolHost+nvidiaRerankPath, buildOpenAIEndpointURL(nvidiaPoolHost, nvidiaRerankPath))

	body, err := prepareNVIDIAVectorBody([]byte(`{"model":"nvidia/nemotron-3.5-embed-8b","input":"西湖"}`), model)
	require.NoError(t, err)
	require.Equal(t, model, gjson.GetBytes(body, "model").String())
	require.Equal(t, int64(2560), gjson.GetBytes(body, "dimensions").Int())
	require.Equal(t, "passage", gjson.GetBytes(body, "input_type").String())

	body, err = prepareNVIDIAVectorBody([]byte(`{"input":"西湖在哪里？","input_type":"query","dimensions":1024}`), model)
	require.NoError(t, err)
	require.Equal(t, "query", gjson.GetBytes(body, "input_type").String())
	require.Equal(t, int64(1024), gjson.GetBytes(body, "dimensions").Int())
	response, err := formatNVIDIAVectorResponse([]byte(`{"model":"nvidia/nemotron-3.5-embed-8b","data":[],"usage":{"prompt_tokens":17}}`), body, model, model)
	require.NoError(t, err)
	require.Equal(t, model, gjson.GetBytes(response, "model").String())
	require.Equal(t, int64(17), gjson.GetBytes(response, "usage.prompt_tokens").Int())
}

func TestNVIDIARerankPreservesTopNAndUsage(t *testing.T) {
	request := []byte(`{"model":"nvidia/nemotron-3.5-rerank-8b","query":"游览西湖","documents":["白堤和断桥","成都火锅"],"top_n":1}`)
	body, err := prepareNVIDIAVectorBody(request, nvidiaRerankModel)
	require.NoError(t, err)
	require.JSONEq(t, `{"model":"nvidia/nemotron-3.5-rerank-8b","query":{"text":"游览西湖"},"passages":[{"text":"白堤和断桥"},{"text":"成都火锅"}]}`, string(body))

	native := []byte(`{"rankings":[{"index":1,"logit":-3},{"index":0,"logit":0}],"usage":{"prompt_tokens":31,"total_tokens":31}}`)
	result, err := formatNVIDIAVectorResponse(native, request, nvidiaRerankModel, nvidiaRerankModel)
	require.NoError(t, err)
	require.JSONEq(t, `{"model":"nvidia/nemotron-3.5-rerank-8b","object":"list","results":[{"index":0,"relevance_score":0.5}],"usage":{"prompt_tokens":31,"total_tokens":31}}`, string(result))

	duplicate := []byte(`{"rankings":[{"index":0,"logit":1},{"index":0,"logit":2}]}`)
	_, err = formatNVIDIAVectorResponse(duplicate, request, nvidiaRerankModel, nvidiaRerankModel)
	require.Error(t, err)
}
