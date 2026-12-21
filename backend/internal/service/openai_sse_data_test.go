//go:build unit

package service

import (
	"errors"
	"io"
	"strings"
	"testing"

	"github.com/stretchr/testify/require"
)

type delayedSSETail struct{}

func (delayedSSETail) Read([]byte) (int, error) {
	return 0, errors.New("stream has a delayed HTTP tail")
}

func TestReadCompletedResponsesSSEDoesNotWaitForProviderHTTPClosure(t *testing.T) {
	prior := "data: {\"type\":\"response.output_text.delta\",\"delta\":\"answer\"}\r\n\r\n"
	complete := "event: response.completed\r\ndata: {\"response\":{\"status\":\"completed\",\r\ndata: \"usage\":{\"input_tokens\":8,\"output_tokens\":2}}}\r\n\r\n"
	body, err := readCompletedResponsesSSE(io.MultiReader(strings.NewReader(prior+complete), delayedSSETail{}), 4096)
	require.NoError(t, err)
	require.Equal(t, prior+complete, string(body))
}

func TestReadCompletedResponsesSSERequiresACompleteUsageFrameAndKeepsReadLimit(t *testing.T) {
	withoutUsage := "data: {\"type\":\"response.completed\",\"response\":{\"status\":\"completed\"}}\n\n"
	withUsage := "data: {\"type\":\"response.completed\",\"response\":{\"status\":\"completed\",\"usage\":{\"input_tokens\":8}}}\n\n"
	body, err := readCompletedResponsesSSE(io.MultiReader(strings.NewReader(withoutUsage+withUsage), delayedSSETail{}), 4096)
	require.NoError(t, err)
	require.Equal(t, withoutUsage+withUsage, string(body))
	_, err = readCompletedResponsesSSE(strings.NewReader(withUsage), int64(len(withUsage)-1))
	require.ErrorIs(t, err, ErrUpstreamResponseBodyTooLarge)
}
