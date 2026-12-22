package service

import (
	"bufio"
	"bytes"
	"errors"
	"fmt"
	"io"
	"strings"

	"github.com/tidwall/gjson"
)

// readCompletedResponsesSSE stops a buffered Responses request when the provider
// has sent a complete success frame with final usage. Some proxies leave the
// HTTP body open after that frame. Keep the preceding events for existing
// output reconstruction and let failure/incomplete streams follow normal EOF.
func readCompletedResponsesSSE(reader io.Reader, maxBytes int64) ([]byte, error) {
	if reader == nil {
		return nil, errors.New("response body is nil")
	}
	source := bufio.NewReader(io.LimitReader(reader, maxBytes+1))
	var body bytes.Buffer
	var parser openAICompatSSEFrameParser
	lineStart := 0
	for {
		part, err := source.ReadSlice('\n')
		body.Write(part)
		if int64(body.Len()) > maxBytes {
			return nil, fmt.Errorf("%w: limit=%d", ErrUpstreamResponseBodyTooLarge, maxBytes)
		}
		switch err {
		case bufio.ErrBufferFull:
			continue
		case io.EOF:
			return body.Bytes(), nil
		case nil:
		default:
			return nil, err
		}
		line := bytes.TrimRight(body.Bytes()[lineStart:], "\r\n")
		lineStart = body.Len()
		if frame, ok := parser.AddLine(string(line)); ok && frame.Data != "[DONE]" {
			data := []byte(frame.Data)
			kind := effectiveOpenAISSEEventType(data, frame.EventType)
			if (kind == "response.completed" || kind == "response.done") && gjson.ValidBytes(data) &&
				gjson.GetBytes(data, "response.status").String() == "completed" &&
				gjson.GetBytes(data, "response.usage").IsObject() {
				return body.Bytes(), nil
			}
		}
	}
}

type openAISSEDataAccumulator struct {
	lines []string
}

func (a *openAISSEDataAccumulator) AddLine(line string, fn func([]byte)) {
	if fn == nil {
		return
	}
	trimmedLine := strings.TrimRight(line, "\r\n")
	if data, ok := extractOpenAISSEDataLine(trimmedLine); ok {
		a.lines = append(a.lines, data)
		return
	}
	if strings.TrimSpace(trimmedLine) == "" {
		a.Flush(fn)
	}
}

func (a *openAISSEDataAccumulator) Flush(fn func([]byte)) {
	if fn == nil || len(a.lines) == 0 {
		return
	}
	emitOpenAISSEDataPayloads(a.lines, fn)
	a.lines = a.lines[:0]
}

func forEachOpenAISSEDataPayload(body string, fn func([]byte)) {
	if fn == nil || strings.TrimSpace(body) == "" {
		return
	}
	var acc openAISSEDataAccumulator
	for _, line := range strings.Split(body, "\n") {
		acc.AddLine(line, fn)
	}
	acc.Flush(fn)
}

func forEachOpenAISSEFrame(body string, fn func(string, []byte)) {
	if fn == nil || strings.TrimSpace(body) == "" {
		return
	}
	var parser openAICompatSSEFrameParser
	emit := func(frame openAICompatSSEFrame, ok bool) {
		if !ok {
			return
		}
		emitData := func(value string) {
			value = strings.TrimSpace(value)
			if value == "" || value == "[DONE]" {
				return
			}
			data := []byte(value)
			fn(effectiveOpenAISSEEventType(data, frame.EventType), data)
		}
		if gjson.Valid(frame.Data) {
			emitData(frame.Data)
			return
		}
		for _, value := range strings.Split(frame.Data, "\n") {
			emitData(value)
		}
	}
	for _, line := range strings.Split(body, "\n") {
		emit(parser.AddLine(strings.TrimRight(line, "\r")))
	}
	emit(parser.Finish())
}

func emitOpenAISSEDataPayloads(lines []string, fn func([]byte)) {
	if fn == nil || len(lines) == 0 {
		return
	}
	if len(lines) == 1 {
		emitOpenAISSEDataPayload(lines[0], fn)
		return
	}
	joined := strings.Join(lines, "\n")
	if gjson.Valid(joined) {
		emitOpenAISSEDataPayload(joined, fn)
		return
	}
	for _, line := range lines {
		emitOpenAISSEDataPayload(line, fn)
	}
}

func emitOpenAISSEDataPayload(data string, fn func([]byte)) {
	data = strings.TrimSpace(data)
	if data == "" || data == "[DONE]" {
		return
	}
	fn([]byte(data))
}
