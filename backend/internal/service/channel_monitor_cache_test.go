//go:build unit

package service

import (
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"github.com/tidwall/gjson"
)

func TestMonitorCacheStreamEvidence(t *testing.T) {
	for _, tc := range []struct {
		name   string
		codex  bool
		events []string
		tokens int
		reason string
	}{
		{"codex", true, []string{`{"type":"response.output_text.delta","delta":"B"}`, `{"type":"response.completed","response":{"usage":{"input_tokens_details":{"cached_tokens":1432}}}}`}, 1432, ""},
		{"claude start", false, []string{`{"type":"message_start","message":{"usage":{"cache_read_input_tokens":1058}}}`, `{"type":"content_block_delta","delta":{"text":"B"}}`, `{"type":"message_delta","usage":{"cache_read_input_tokens":0}}`, `{"type":"message_stop"}`}, 1058, ""},
		{"claude delta", false, []string{`{"type":"content_block_delta","delta":{"text":"B"}}`, `{"type":"message_delta","usage":{"cache_read_input_tokens":2024}}`, `{"type":"message_stop"}`}, 2024, ""},
		{"write only", false, []string{`{"type":"message_start","message":{"usage":{"cache_creation_input_tokens":1444}}}`, `{"type":"content_block_delta","delta":{"text":"B"}}`, `{"type":"message_stop"}`}, 0, ""},
		{"partial", false, []string{`{"type":"message_start","message":{"usage":{"cache_read_input_tokens":1652}}}`}, 0, "incomplete"},
		{"failed", true, []string{`{"type":"response.failed"}`}, 0, "stream_error"},
		{"missing usage", false, []string{`{"type":"message_stop"}`}, 0, "missing_usage"},
		{"no completion", true, []string{`{"type":"response.output_text.delta","delta":"B"}`}, 0, "incomplete"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			reply, reason := readCacheProbeStream(strings.NewReader(": keepalive\n\ndata: "+strings.Join(tc.events, "\n\ndata: ")+"\n\ndata: [DONE]\n\n"), tc.codex)
			require.Equal(t, tc.reason, reason)
			require.Equal(t, tc.tokens, reply.tokens)
			if reason == "" {
				require.Equal(t, "B", reply.text)
			}
		})
	}
}

func TestMonitorCacheClientCoverage(t *testing.T) {
	const site = "https://example.org/sub2api"
	m := &ChannelMonitor{Enabled: true, APIKey: "encrypted", Provider: MonitorProviderOpenAI, PrimaryModel: "gpt-6.3-astra", Endpoint: site}
	clients := cacheProbeClients(m, site)
	require.Equal(t, []string{"codex", "claude_code", "claude_vscode"}, clients)
	sessions := map[string]bool{}
	for _, client := range clients {
		p := newCacheConversation(m.PrimaryModel, client)
		require.False(t, sessions[p.session])
		sessions[p.session] = true
		path, h, first := p.request("")
		_, h2, next := p.request("A")
		require.True(t, json.Valid(first) && json.Valid(next))
		require.Equal(t, h, h2)
		require.Equal(t, monitorToolName, gjson.GetBytes(first, "tools.0.name").String())
		require.Equal(t, gjson.GetBytes(first, "tools").Raw, gjson.GetBytes(next, "tools").Raw)
		require.NotContains(t, string(first), `"`+p.proof+`"`)
		if client == "codex" {
			require.Equal(t, "/v1/responses", path)
			require.Equal(t, p.session, gjson.GetBytes(next, "prompt_cache_key").String())
			require.Equal(t, p.prefix, gjson.GetBytes(next, "input.0.content").String())
			require.Equal(t, "function_call", gjson.GetBytes(next, "input.1.type").String())
			require.Equal(t, "A", gjson.GetBytes(next, "input.1.call_id").String())
			require.Equal(t, "function_call_output", gjson.GetBytes(next, "input.2.type").String())
			require.Equal(t, "A", gjson.GetBytes(next, "input.2.call_id").String())
			require.Equal(t, p.proof, gjson.GetBytes(next, "input.2.output").String())
		} else {
			require.Equal(t, "/v1/messages", path)
			require.Equal(t, "tool_use", gjson.GetBytes(next, "messages.1.content.0.type").String())
			require.Equal(t, "A", gjson.GetBytes(next, "messages.1.content.0.id").String())
			require.Equal(t, "tool_result", gjson.GetBytes(next, "messages.2.content.0.type").String())
			require.Equal(t, "A", gjson.GetBytes(next, "messages.2.content.0.tool_use_id").String())
			require.Equal(t, p.proof, gjson.GetBytes(next, "messages.2.content.0.content").String())
			require.Equal(t, ClaudeCodeDiscoveryModelID(m.PrimaryModel), gjson.GetBytes(first, "model").String())
			require.Equal(t, p.session, h.Get("X-Claude-Code-Session-Id"))
			require.Equal(t, client == cacheClientVSCode, strings.Contains(h.Get("User-Agent"), "claude-vscode"))
			require.Equal(t, p.prefix, gjson.GetBytes(next, "messages.0.content.0.text").String())
			require.Equal(t, "ephemeral", gjson.GetBytes(next, "messages.0.content.0.cache_control.type").String())
		}
	}
	checks := map[string]MonitorCacheCheck{"codex": {Route: monitorCacheRoute(m), Status: "hit"}}
	require.Len(t, currentCacheChecks(m, checks), 1)
	m.APIKey = "changed"
	require.Empty(t, currentCacheChecks(m, checks))
	m.APIMode = MonitorAPIModeEmbeddings
	require.Equal(t, []string{"retrieval"}, cacheProbeClients(m, site))
	require.Empty(t, cacheProbeClients(m, site+".foo"))
	m.Enabled = false
	require.Empty(t, cacheProbeClients(m, site))
}

func TestClaudeCacheBreakpointForConvertedUserTurns(t *testing.T) {
	for _, content := range []string{`"Hello"`, `[{"type":"text","text":"Hello"}]`, `[{"type":"tool_result","tool_use_id":"a","content":"Hello"}]`} {
		body := []byte(`{"messages":[{"role":"user","content":` + content + `}]}`)
		marked := ensureClaudeCacheBreakpoint(body)
		require.Equal(t, "ephemeral", gjson.GetBytes(marked, "messages.0.content.0.cache_control.type").String())
		require.Equal(t, "5m", gjson.GetBytes(marked, "messages.0.content.0.cache_control.ttl").String())
		require.Equal(t, marked, ensureClaudeCacheBreakpoint(marked))
	}
	for _, body := range []string{
		`{"system":[{"type":"text","cache_control":{"type":"ephemeral","ttl":"1h"}}],"messages":[{"role":"user","content":"x"}]}`,
		`{"messages":[{"role":"assistant","content":[{"type":"thinking","thinking":"x"}]}]}`,
		`{"messages":[{"role":"user","content":[]}]}`,
	} {
		require.Equal(t, body, string(ensureClaudeCacheBreakpoint([]byte(body))))
	}
}

func TestDeepSeekCachePrefixDropsOnlyGeneratedAttribution(t *testing.T) {
	const user = `{"type":"text","text":"client instructions","cache_control":{"type":"ephemeral"}}`
	const generated = `{"type":"text","text":"x-anthropic-billing-header: cc_version=2.1.354.123; cc_entrypoint=cli; cch=12345;"}`
	input := `{"system":[` + generated + "," + user + `],"messages":[{"role":"user","content":[` + generated + `]}]}`
	require.JSONEq(t, `{"system":[`+user+`],"messages":[{"role":"user","content":[`+generated+`]}]}`, string(stripDeepSeekClientAttribution([]byte(input))))
}

func TestMonitorCacheWithToolResult(t *testing.T) {
	cases := []struct {
		codex  bool
		stream string
	}{
		{true, `data: {"type":"response.output_item.done","item":{"type":"function_call","name":"read_marker","call_id":"c1","arguments":"{\"index\":7}"}}
data: {"type":"response.completed","response":{"output":[{"type":"function_call","name":"read_marker","call_id":"c1","arguments":"{\"index\":7}"}],"usage":{}}}`},
		{false, `data: {"type":"message_start","message":{"usage":{}}}
data: {"type":"content_block_start","index":1,"content_block":{"type":"tool_use","id":"c1","name":"read_marker","input":{}}}
data: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"{\"index\":"}}
data: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"7}"}}
data: {"type":"message_stop"}`},
	}
	for _, tc := range cases {
		reply, reason := readCacheProbeStream(strings.NewReader(tc.stream), tc.codex)
		require.Empty(t, reason)
		require.True(t, reply.validCall())
		require.Equal(t, "c1", reply.callID)
		for _, args := range []string{`{"index":8}`, `{"index":7,"other":1}`, `{"index":"7"}`, `{}`, `broken`} {
			reply.args = args
			require.False(t, reply.validCall())
		}
	}
	conv := cacheConversation{proof: "9ec011"}
	for _, r := range []cacheProbeReply{{text: "A", tokens: 3000}, {text: conv.proof, callID: "c2", tokens: 999}} {
		c := conv.result(r)
		require.Equal(t, "tool_result", c.Reason)
		require.False(t, *c.ToolOK)
		require.Zero(t, c.ReadTokens)
	}
	miss := conv.result(cacheProbeReply{text: conv.proof})
	require.Equal(t, "miss", miss.Status)
	require.True(t, *miss.ToolOK)
	hit := conv.result(cacheProbeReply{text: conv.proof, tokens: 3000})
	require.Equal(t, "hit", hit.Status)
	require.Equal(t, 3000, hit.ReadTokens)
	require.True(t, *hit.ToolOK)
	require.Nil(t, cacheProbeError("http_429").ToolOK)
}

func TestMonitorCacheFourHourRound(t *testing.T) {
	require.NoError(t, validateInterval(14400))
	require.Error(t, validateInterval(14401))
	require.Equal(t, 14400, parseChannelMonitorInterval("14400"))
	now := time.Now()
	m := &ChannelMonitor{IntervalSeconds: 14400}
	_, due := cacheProbeSchedule(m, now)
	require.False(t, due)
	m.LastCheckedAt = &now
	for _, offset := range []time.Duration{time.Second, 4 * time.Hour, 6 * time.Hour} {
		_, due := cacheProbeSchedule(m, now.Add(offset))
		require.False(t, due)
	}
	for _, offset := range []time.Duration{time.Minute, 3 * time.Minute, 7 * time.Minute} {
		next, due := cacheProbeSchedule(m, now.Add(offset))
		require.True(t, due)
		require.Equal(t, now.Add(4*time.Hour), next)
	}
}
