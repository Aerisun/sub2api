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
	model, client, session, prefix, proof string
}

func newCacheConversation(model, client string) cacheConversation {
	// Synthetic, per-conversation documents. Long enough to get beyond the
	// observed minimum prefix on each route, never taken from real requests.
	lines := 110
	switch {
	case strings.HasPrefix(model, "glm-"):
		lines = 765
	case strings.HasPrefix(model, "deepseek-"), strings.HasPrefix(model, "nemotron-"):
		lines = 435
	case strings.HasPrefix(model, "laguna-"):
		lines = 170
	}
	id := uuid.NewString()
	var doc strings.Builder
	fmt.Fprintf(&doc, "Fixture %s\n", id)
	for i := range lines {
		fmt.Fprintf(&doc, "section %d oak river hill path red blue north.\n", i)
	}
	doc.WriteString("\nCall read_marker once with index 7. After receiving the result, reply only with the returned code.")
	return cacheConversation{model, client, id, doc.String(), uuid.NewString()[:6]}
}

const monitorToolName = "read_marker"

// The code is random and appears only in the local tool result. A canned
// answer or a model that merely describes a tool cannot pass the check.
func (p cacheConversation) request(callID string) (string, http.Header, []byte) {
	const instructions = "Use the requested tool once. Return only its code, with no explanation."
	const description = "Look up the secret code at the requested index."
	schema := json.RawMessage(`{"type":"object","properties":{"index":{"type":"integer"}},"required":["index"],"additionalProperties":false}`)
	const args = `{"index":7}`
	headers := make(http.Header)
	headers.Set("Accept", "text/event-stream")
	body := map[string]any{"stream": true, "model": p.model}
	path := providerOpenAIResponsesPath
	if p.client == cacheClientCodex {
		headers.Set("User-Agent", "codex_cli_rs/0.177.4")
		headers.Set("Originator", "codex_cli_rs")
		headers.Set("session_id", p.session)
		body["tools"] = []any{map[string]any{"type": "function", "name": monitorToolName, "description": description, "parameters": schema}}
		messages := []map[string]any{{"type": "message", "role": "user", "content": p.prefix}}
		if callID != "" {
			messages = append(messages,
				map[string]any{"type": "function_call", "call_id": callID, "name": monitorToolName, "arguments": args},
				map[string]any{"type": "function_call_output", "call_id": callID, "output": p.proof})
		}
		body["instructions"] = instructions
		body["input"] = messages
		body["store"] = false
		body["max_output_tokens"] = 192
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
		body["max_tokens"] = 192
		body["tools"] = []any{map[string]any{"name": monitorToolName, "description": description, "input_schema": schema}}
		cc := map[string]string{"type": "ephemeral"}
		prompt := map[string]any{"type": "text", "text": p.prefix, "cache_control": cc}
		messages := []map[string]any{{"role": "user", "content": []any{prompt}}}
		if callID != "" {
			messages = append(messages,
				map[string]any{"role": "assistant", "content": []any{map[string]any{"type": "tool_use", "id": callID, "name": monitorToolName, "input": json.RawMessage(args)}}},
				map[string]any{"role": "user", "content": []any{map[string]any{"type": "tool_result", "tool_use_id": callID, "content": p.proof}}})
		}
		body["system"] = []map[string]any{
			{"type": "text", "text": fmt.Sprintf("x-anthropic-billing-header: cc_version=2.1.354.123; cc_entrypoint=%s; cch=%05d;", entry, len(messages))},
			{"type": "text", "text": instructions, "cache_control": cc},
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

type cacheProbeReply struct {
	text, callID, name, args string
	tokens                   int
}

func (r cacheProbeReply) validCall() bool {
	if strings.TrimSpace(r.callID) == "" || r.name != monitorToolName {
		return false
	}
	var args map[string]int
	return json.Unmarshal([]byte(r.args), &args) == nil && len(args) == 1 && args["index"] == 7
}

// A terminal event and usage are mandatory. For Responses, output_item.done
// can precede the same call in the final snapshot. Never count it twice.
func readCacheProbeStream(reader io.Reader, codex bool) (cacheProbeReply, string) {
	var reply cacheProbeReply
	var text, partial strings.Builder
	var haveUsage bool
	var toolIndex int64 = -1
	addCall := func(item gjson.Result) bool {
		id := item.Get("call_id").String()
		name := item.Get("name").String()
		if id == "" || name == "" || (reply.callID != "" && (id != reply.callID || name != reply.name)) {
			return false
		}
		reply.callID, reply.name = id, name
		if args := item.Get("arguments").String(); args != "" {
			reply.args = args
		}
		return true
	}
	scanner := bufio.NewScanner(io.LimitReader(reader, 1<<20))
	scanner.Buffer(nil, 256<<10)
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
			return cacheProbeReply{}, "invalid_stream"
		}
		e := gjson.Parse(data)
		kind := e.Get("type").String()
		if kind == "error" || kind == "response.failed" || kind == "response.incomplete" || e.Get("error").IsObject() {
			return cacheProbeReply{}, "stream_error"
		}
		if codex {
			switch kind {
			case "response.output_text.delta":
				text.WriteString(e.Get("delta").String())
			case "response.output_item.added", "response.output_item.done":
				if e.Get("item.type").String() == "function_call" && !addCall(e.Get("item")) {
					return cacheProbeReply{}, "tool_call"
				}
			case "response.function_call_arguments.delta":
				partial.WriteString(e.Get("delta").String())
			case "response.completed":
				if status := e.Get("response.status").String(); status != "" && status != "completed" {
					return cacheProbeReply{}, "incomplete"
				}
				if !e.Get("response.usage").IsObject() {
					return cacheProbeReply{}, "missing_usage"
				}
				calls := 0
				for _, item := range e.Get("response.output").Array() {
					if item.Get("type").String() == "function_call" {
						calls++
						if calls > 1 || !addCall(item) {
							return cacheProbeReply{}, "tool_call"
						}
					}
				}
				if reply.args == "" {
					reply.args = partial.String()
				}
				reply.tokens = int(e.Get("response.usage.input_tokens_details.cached_tokens").Int())
				reply.text = text.String()
				return reply, ""
			}
		} else {
			switch kind {
			case "message_start":
				haveUsage = e.Get("message.usage").IsObject()
				reply.tokens = int(e.Get("message.usage.cache_read_input_tokens").Int())
			case "content_block_start":
				block := e.Get("content_block")
				if block.Get("type").String() == "tool_use" {
					if toolIndex >= 0 || block.Get("id").String() == "" {
						return cacheProbeReply{}, "tool_call"
					}
					toolIndex = e.Get("index").Int()
					reply.callID = block.Get("id").String()
					reply.name = block.Get("name").String()
					reply.args = block.Get("input").Raw
				}
			case "content_block_delta":
				if e.Get("delta.type").String() == "input_json_delta" {
					if toolIndex < 0 || e.Get("index").Int() != toolIndex {
						return cacheProbeReply{}, "tool_call"
					}
					partial.WriteString(e.Get("delta.partial_json").String())
				}
				text.WriteString(e.Get("delta.text").String())
			case "message_delta":
				haveUsage = haveUsage || e.Get("usage").IsObject()
				reply.tokens = max(reply.tokens, int(e.Get("usage.cache_read_input_tokens").Int()))
				if e.Get("delta.stop_reason").String() == "max_tokens" {
					return cacheProbeReply{}, "incomplete"
				}
			case "message_stop":
				if !haveUsage {
					return cacheProbeReply{}, "missing_usage"
				}
				if partial.Len() > 0 {
					reply.args = partial.String()
				}
				reply.text = text.String()
				return reply, ""
			}
		}
	}
	return cacheProbeReply{}, "incomplete"
}

func (p cacheConversation) result(r cacheProbeReply) MonitorCacheCheck {
	if r.callID != "" || strings.TrimSpace(r.text) != p.proof {
		return cacheProbeError("tool_result")
	}
	ok := true
	if r.tokens > 0 {
		return MonitorCacheCheck{Status: "hit", ReadTokens: r.tokens, ToolOK: &ok}
	}
	return MonitorCacheCheck{Status: "miss", ToolOK: &ok}
}

func probeMonitorCache(ctx context.Context, m *ChannelMonitor, client string) MonitorCacheCheck {
	if client == cacheClientRetrieval {
		return probeRetrievalCache(ctx, m)
	}
	conv := newCacheConversation(m.PrimaryModel, client)
	var callID string
	for {
		if callID != "" {
			select {
			case <-ctx.Done():
				return cacheProbeError("cancelled")
			case <-time.After(1500 * time.Millisecond):
			}
		}
		path, headers, body := conv.request(callID)
		resp, reason := sendCacheProbe(ctx, m, path, headers, body)
		if reason != "" {
			return cacheProbeError(reason)
		}
		reply, reason := readCacheProbeStream(resp.Body, client == cacheClientCodex)
		resp.Body.Close()
		if reason != "" {
			return cacheProbeError(reason)
		}
		if callID != "" {
			return conv.result(reply)
		}
		if !reply.validCall() {
			return cacheProbeError("tool_call")
		}
		callID = reply.callID
	}
}

func cacheProbeError(reason string) MonitorCacheCheck {
	check := MonitorCacheCheck{Status: "error", Reason: reason}
	if reason == "tool_call" || reason == "tool_result" {
		ok := false
		check.ToolOK = &ok
	}
	return check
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
