//go:build unit

package service

import (
	"fmt"
	"strings"
	"testing"

	"github.com/stretchr/testify/require"
	"github.com/tidwall/gjson"
)

func TestSiliconFlowDeepSeekCacheToolOrder(t *testing.T) {
	const target = "https://api.siliconflow.cn/v1/chat/completions"
	const first = `{"type":"function","function":{"name":"A","parameters":{"type":"object","properties":{"q":{"type":"integer","maximum":9007199254740993},"a":{"type":"string"}}}}}`
	const second = `{"type":"function","function":{"name":"B","description":"Second"}}`
	const format = `{"model":"deepseek-ai/DeepSeek-V4.1-Flash","tools":[%s,%s],"tool_choice":{"type":"function","function":{"name":"B"}},"messages":[{"role":"assistant","tool_calls":[{"id":"z"},{"id":"a"}]},{"role":"tool","tool_call_id":"z","content":"unchanged"}]}`
	sorted := []byte(fmt.Sprintf(format, first, second))
	reversed := []byte(fmt.Sprintf(format, second, first))
	require.Equal(t, sorted, stableSiliconFlowToolPrefix(target, reversed))
	require.Equal(t, sorted, stableSiliconFlowToolPrefix(target, sorted))
	for _, url := range []string{"http://127.0.0.1:8095/v1/chat/completions", "https://api.siliconflow.cn.example.org/v1/chat/completions"} {
		require.Equal(t, reversed, stableSiliconFlowToolPrefix(url, reversed))
	}
	for _, original := range []string{
		strings.Replace(string(reversed), "DeepSeek-V4.1-Flash", "Other", 1),
		strings.Replace(string(reversed), `"name":"B"`, `"name":"A"`, 1),
		strings.Replace(string(reversed), `"type":"function"`, `"type":"custom"`, 1),
		strings.Replace(string(reversed), `"name":"B"`, `"name":"B","cache_control":{"type":"ephemeral"}`, 1),
	} {
		require.True(t, gjson.Valid(original))
		require.Equal(t, original, string(stableSiliconFlowToolPrefix(target, []byte(original))))
	}
}
