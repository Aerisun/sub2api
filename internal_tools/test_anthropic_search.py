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
    def test_new_direct_search_tools_and_path_filters(self):
        for version in ('web_search_20260209', 'web_search_20260318'):
            tool = {'name': 'web_search', 'type': version, 'allowed_domains': ['example.org/*/docs']}
            self.assertIsNone(native_search_tool({**BODY, 'tools': [tool]}))
            tool['allowed_callers'] = ['direct']
            self.assertEqual(tool, native_search_tool({**BODY, 'tools': [tool]}))
            def search(args, call_id):
                self.assertEqual(args['domains'], ['example.org'])
                return {'usage': {'search_calls': 1}, 'output': {'sources': [
                    {'url': 'https://example.org/en/notdocs', 'title': 'Other', 'snippet': 'other'},
                    {'url': 'https://docs.example.org/zh/docs/faq', 'title': 'Docs', 'snippet': 'answer'}]}}
            message = search_message(BODY, tool, search)
            self.assertIn('answer', message['content'][2]['text'])
            self.assertNotIn('notdocs', message['content'][2]['text'])

    def test_blocked_sources_are_removed_before_limiting_and_excerpt_survives(self):
        tool = {**native_search_tool(BODY), 'blocked_domains': ['example.com']}
        def search(args, call_id):
            sources = [{'url': 'https://sub.example.com/'+str(i), 'domain': 'sub.example.com'} for i in range(10)]
            sources.append({'url':'https://docs.example.org', 'domain':'docs.example.org',
                            'title':'Docs', 'snippet':'Short', 'content':'The answer is in the extract.'})
            return {'usage':{'search_calls':1}, 'output':{'sources':sources[:args['max_results']]}}
        message = search_message(BODY, tool, search)
        self.assertEqual(len(message['content'][1]['content']), 1)
        self.assertIn('in the extract', message['content'][2]['text'])
        self.assertNotIn('sub.example.com', message['content'][2]['text'])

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
