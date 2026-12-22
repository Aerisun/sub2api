package service

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/google/uuid"
	"github.com/tidwall/gjson"
)

type cacheConversation struct {
	model, client, session, prefix string
}

func newCacheConversation(model, client string) cacheConversation {
	// Synthetic, per-conversation documents. Long enough to get beyond the
	// observed minimum prefix on each route, never taken from real requests.
	lines := 130
	switch {
	case strings.HasPrefix(model, "glm-"):
		lines = 840
	case strings.HasPrefix(model, "deepseek-"), strings.HasPrefix(model, "nemotron-"):
		lines = 450
	case strings.HasPrefix(model, "laguna-"):
		lines = 200
	}
	id := uuid.NewString()
	var doc strings.Builder
	fmt.Fprintf(&doc, "Fixture %s\n", id)
	for i := range lines {
		fmt.Fprintf(&doc, "section %d oak river hill path red blue north.\n", i)
	}
	doc.WriteString("\nReply with just A.")
	return cacheConversation{model, client, id, doc.String()}
}

func (p cacheConversation) request(previous string) (string, http.Header, []byte) {
	const instructions = "You are an API connectivity test. Reply only with the final requested letter, without explanations."
	messages := []map[string]any{{"role": "user", "content": p.prefix}}
	if previous != "" {
		messages = append(messages, map[string]any{"role": "assistant", "content": previous}, map[string]any{"role": "user", "content": "Reply with just B."})
	}
	headers := make(http.Header)
	headers.Set("Accept", "text/event-stream")
	body := map[string]any{"stream": true, "model": p.model}
	path := providerOpenAIResponsesPath
	if p.client == cacheClientCodex {
		headers.Set("User-Agent", "codex_cli_rs/0.177.4")
		headers.Set("Originator", "codex_cli_rs")
		headers.Set("session_id", p.session)
		for _, message := range messages {
			message["type"] = "message"
		}
		body["instructions"] = instructions
		body["input"] = messages
		body["store"] = false
		body["prompt_cache_key"] = p.session
		if strings.HasPrefix(p.model, "gpt-") {
			body["reasoning"] = map[string]string{"effort": "low"}
		}
	} else {
		path = providerAnthropicPath
		entry := "cli"
		if p.client == cacheClientVSCode {
			entry = "claude-vscode"
		}
		headers.Set("User-Agent", "claude-cli/2.1.354 (external, "+entry+")")
		headers.Set("anthropic-version", "2023-06-01")
		headers.Set("X-Claude-Code-Session-Id", p.session)
		headers.Set(ClaudeCodeModelCatalogHeader, ClaudeCodeModelCatalogValue)
		body["model"] = ClaudeCodeDiscoveryModelID(p.model)
		identity, _ := json.Marshal(map[string]string{"device_id": strings.Repeat("a", 64), "account_uuid": "", "session_id": p.session})
		body["metadata"] = map[string]string{"user_id": string(identity)}
		body["max_tokens"] = 384
		cc := map[string]string{"type": "ephemeral"}
		body["system"] = []map[string]any{
			{"type": "text", "text": fmt.Sprintf("x-anthropic-billing-header: cc_version=2.1.354.123; cc_entrypoint=%s; cch=%05d;", entry, len(messages))},
			{"type": "text", "text": instructions, "cache_control": cc},
		}
		for i, m := range messages {
			block := map[string]any{"type": "text", "text": m["content"]}
			if i == len(messages)-1 {
				block["cache_control"] = cc
			}
			m["content"] = []map[string]any{block}
		}
		body["messages"] = messages
		if strings.HasPrefix(p.model, "deepseek-") || strings.HasPrefix(p.model, "nemotron-") {
			body["thinking"] = map[string]string{"type": "disabled"}
		}
	}
	raw, _ := json.Marshal(body)
	return path, headers, raw
}

// Do not follow redirects when attaching a monitor credential.
func sendCacheProbe(ctx context.Context, m *ChannelMonitor, path string, headers http.Header, body []byte) (*http.Response, string) {
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, joinURL(m.Endpoint, path), bytes.NewReader(body))
	if err != nil {
		return nil, "request"
	}
	for k, v := range headers {
		req.Header[k] = v
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+m.APIKey)
	client := *monitorHTTPClient
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	resp, err := client.Do(req)
	if err != nil {
		return nil, "network"
	}
	if resp.StatusCode != http.StatusOK {
		resp.Body.Close()
		return nil, fmt.Sprintf("http_%d", resp.StatusCode)
	}
	return resp, ""
}

// Require both an actual answer and a successful terminal SSE event. In
// particular, a cache write, a keepalive or a partial stream is never a hit.
func readCacheProbeStream(reader io.Reader, codex bool) (string, int, string) {
	scanner := bufio.NewScanner(io.LimitReader(reader, 1<<20))
	scanner.Buffer(nil, 256<<10)
	var answer strings.Builder
	var read int
	var haveUsage bool
	for scanner.Scan() {
		data, ok := strings.CutPrefix(scanner.Text(), "data:")
		if !ok {
			continue
		}
		data = strings.TrimSpace(data)
		if data == "[DONE]" {
			break
		}
		if !gjson.Valid(data) {
			return "", 0, "invalid_stream"
		}
		event := gjson.Parse(data)
		kind := event.Get("type").String()
		if kind == "error" || kind == "response.failed" || kind == "response.incomplete" || event.Get("error").IsObject() {
			return "", 0, "stream_error"
		}
		if codex {
			switch kind {
			case "response.output_text.delta":
				answer.WriteString(event.Get("delta").String())
			case "response.completed":
				if status := event.Get("response.status").String(); status != "" && status != "completed" {
					return "", 0, "incomplete"
				}
				if !event.Get("response.usage").IsObject() {
					return "", 0, "missing_usage"
				}
				return answer.String(), int(event.Get("response.usage.input_tokens_details.cached_tokens").Int()), ""
			}
		} else {
			switch kind {
			case "content_block_delta":
				answer.WriteString(event.Get("delta.text").String())
			case "message_start":
				haveUsage = event.Get("message.usage").IsObject()
				read = int(event.Get("message.usage.cache_read_input_tokens").Int())
			case "message_delta":
				haveUsage = haveUsage || event.Get("usage").IsObject()
				read = max(read, int(event.Get("usage.cache_read_input_tokens").Int()))
			case "message_stop":
				if !haveUsage {
					return "", 0, "missing_usage"
				}
				return answer.String(), read, ""
			}
		}
	}
	return "", 0, "incomplete"
}

func probeMonitorCache(ctx context.Context, m *ChannelMonitor, client string) MonitorCacheCheck {
	if client == cacheClientRetrieval {
		return probeRetrievalCache(ctx, m)
	}
	conv := newCacheConversation(m.PrimaryModel, client)
	var previous string
	for turn, expected := range []string{"A", "B"} {
		if turn == 1 {
			select {
			case <-ctx.Done():
				return cacheProbeError("cancelled")
			case <-time.After(1500 * time.Millisecond):
			}
		}
		path, headers, body := conv.request(previous)
		resp, reason := sendCacheProbe(ctx, m, path, headers, body)
		if reason != "" {
			return cacheProbeError(reason)
		}
		answer, tokens, reason := readCacheProbeStream(resp.Body, client == cacheClientCodex)
		resp.Body.Close()
		if reason != "" {
			return cacheProbeError(reason)
		}
		if strings.TrimSpace(answer) != expected {
			return cacheProbeError("answer")
		}
		if turn == 1 && tokens > 0 {
			return MonitorCacheCheck{Status: "hit", ReadTokens: tokens}
		}
		previous = answer
	}
	return MonitorCacheCheck{Status: "miss"}
}

func cacheProbeError(reason string) MonitorCacheCheck {
	return MonitorCacheCheck{Status: "error", Reason: reason}
}

func probeRetrievalCache(ctx context.Context, m *ChannelMonitor) MonitorCacheCheck {
	adapter := providerOpenAIRerankAdapter
	opts := &CheckOptions{}
	if m.APIMode == MonitorAPIModeEmbeddings {
		adapter = providerOpenAIEmbeddingAdapter
	}
	if m.APIMode == MonitorAPIModeEmbeddings {
		opts.BodyOverrideMode = MonitorBodyOverrideModeMerge
		opts.BodyOverride = map[string]any{"dimensions": 256}
	}
	body, err := buildRequestBody(adapter, m.Provider, m.APIMode, m.PrimaryModel, "杭州的景点 "+uuid.NewString()[:8], opts)
	if err != nil {
		return cacheProbeError("request")
	}
	var first string
	for turn := range 2 {
		resp, reason := sendCacheProbe(ctx, m, adapter.buildPath(m.PrimaryModel), nil, body)
		if reason != "" {
			return cacheProbeError(reason)
		}
		result, err := io.ReadAll(io.LimitReader(resp.Body, monitorResponseMaxBytes))
		resp.Body.Close()
		if err != nil || !validateRetrievalProbe(m.APIMode, result, opts) {
			return cacheProbeError("invalid_result")
		}
		data := gjson.GetBytes(result, "data").Raw + gjson.GetBytes(result, "results").Raw
		if turn == 1 {
			if data != first {
				return cacheProbeError("inconsistent_result")
			}
			if strings.EqualFold(resp.Header.Get("X-Sub2API-Result-Cache"), "HIT") {
				return MonitorCacheCheck{Status: "hit"}
			}
		}
		first = data
	}
	return MonitorCacheCheck{Status: "miss"}
}
