//go:build unit

package service

import (
	"encoding/json"
	"strings"
	"testing"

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
			answer, tokens, reason := readCacheProbeStream(strings.NewReader(": keepalive\n\ndata: "+strings.Join(tc.events, "\n\ndata: ")+"\n\ndata: [DONE]\n\n"), tc.codex)
			require.Equal(t, tc.reason, reason)
			require.Equal(t, tc.tokens, tokens)
			if reason == "" {
				require.Equal(t, "B", answer)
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
		if client == "codex" {
			require.Equal(t, "/v1/responses", path)
			require.Equal(t, p.session, gjson.GetBytes(next, "prompt_cache_key").String())
			require.Equal(t, p.prefix, gjson.GetBytes(next, "input.0.content").String())
			require.Equal(t, "Reply with just B.", gjson.GetBytes(next, "input.2.content").String())
		} else {
			require.Equal(t, "/v1/messages", path)
			require.Equal(t, ClaudeCodeDiscoveryModelID(m.PrimaryModel), gjson.GetBytes(first, "model").String())
			require.Equal(t, p.session, h.Get("X-Claude-Code-Session-Id"))
			require.Equal(t, client == cacheClientVSCode, strings.Contains(h.Get("User-Agent"), "claude-vscode"))
			require.Equal(t, p.prefix, gjson.GetBytes(next, "messages.0.content.0.text").String())
			require.Equal(t, "ephemeral", gjson.GetBytes(next, "messages.2.content.0.cache_control.type").String())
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
