import json
import unittest

from image_hub.server import HubError
from internal_tools.anthropic_search import native_search_tool, search_message, stream_search_message


BODY = {
    'model': 'gpt-6-sol', 'stream': True, 'tool_choice': {'type': 'auto'},
    'tools': [{'type': 'web_search_20250305', 'name': 'web_search', 'max_uses': 1}],
    'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 'Perform a web search for the query: Claude Code docs'}]}],
}


class ClaudeSearchTests(unittest.TestCase):
    def test_native_request_preserves_anthropic_results_and_honors_domain_filter(self):
        tool = {**native_search_tool(BODY), 'allowed_domains': ['claude.com']}
        calls = []

        def search(args, call_id):
            calls.append((args, call_id))
            return {'usage': {'search_calls': 1}, 'output': {'sources': [
                {'title': 'Claude Code Docs', 'url': 'https://code.claude.com/docs', 'domain': 'code.claude.com', 'snippet': 'Official docs'},
                {'title': 'Other', 'url': 'https://example.com/docs', 'domain': 'example.com', 'snippet': 'Unrelated'},
            ]}}

        message = search_message(BODY, tool, search)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0]['query'], 'Claude Code docs')
        self.assertEqual(calls[0][0]['domains'], ['claude.com'])
        use, result, text = message['content']
        self.assertEqual(use['id'], result['tool_use_id'])
        self.assertEqual([source['url'] for source in result['content']], ['https://code.claude.com/docs'])
        self.assertNotIn('example.com', text['text'])
        events = [json.loads(line[6:]) for line in stream_search_message(message).splitlines() if line.startswith(b'data: ')]
        self.assertEqual(events[0]['message']['content'], [])
        self.assertEqual(events[-1]['type'], 'message_stop')
        self.assertIn(result, [event.get('content_block') for event in events])

    def test_does_not_intercept_normal_or_disabled_tool_requests(self):
        self.assertIsNone(native_search_tool({**BODY, 'tool_choice': {'type': 'none'}}))
        self.assertIsNone(native_search_tool({**BODY, 'tools': [{'name': 'WebSearch', 'input_schema': {}}]}))
        self.assertIsNone(native_search_tool({**BODY, 'tools': BODY['tools'] + [{'name': 'Read'}]}))

    def test_real_quota_error_is_a_tool_error_and_bad_credentials_stay_unauthorized(self):
        def limited(*_):
            raise HubError(429, 'rate limited')

        message = search_message(BODY, native_search_tool(BODY), limited)
        self.assertEqual(message['content'][1]['content']['error_code'], 'too_many_requests')
        self.assertEqual(message['usage']['server_tool_use']['web_search_requests'], 0)

        def denied(*_):
            raise HubError(401, 'invalid credential')

        with self.assertRaises(HubError) as error:
            search_message(BODY, native_search_tool(BODY), denied)
        self.assertEqual(error.exception.status, 401)
