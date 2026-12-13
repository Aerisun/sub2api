"""Answer Claude Code's native search subrequest using the site's billed search."""

import json
import secrets
from fnmatch import fnmatchcase
from urllib.parse import urlsplit

from image_hub.server import HubError
from internal_tools.errors import invalid
from internal_tools.search_contract import domain_list


def native_search_tool(body):
    if not isinstance(body, dict):
        return None
    tools = body.get('tools')
    if not isinstance(tools, list) or len(tools) != 1 or not isinstance(tools[0], dict):
        return None
    tool = tools[0]
    choice = body.get('tool_choice')
    if isinstance(choice, dict) and (choice.get('type') == 'none' or
                                     choice.get('type') == 'tool' and choice.get('name') != 'web_search'):
        return None
    # Code-execution callers require the provider's native execution context.
    version = tool.get('type')
    direct = tool.get('allowed_callers', ['direct'] if version == 'web_search_20250305' else [])
    if (version in ('web_search_20250305', 'web_search_20260209', 'web_search_20260318')
            and direct == ['direct'] and tool.get('name') == 'web_search'):
        return tool
    return None


def domain_rules(tool, key):
    entries = tool.get(key, [])
    if not isinstance(entries, list) or len(entries) > 100:
        raise invalid('请提供域名列表', key)
    rules = []
    for entry in entries:
        if not isinstance(entry, str) or '://' in entry or len(entry) > 2000:
            raise invalid('请提供域名或域名与路径，例如 example.com/docs', key)
        host, slash, path = entry.partition('/')
        rules.append((domain_list([host], key)[0], slash+path))
    return rules


def matches(source, rules):
    link = urlsplit(source['url'])
    host = (link.hostname or '').rstrip('.').encode('idna').decode('ascii')
    path = link.path or '/'
    return any((host == domain or host.endswith('.'+domain)) and
               (fnmatchcase(path, prefix+'*') if '*' in prefix else path.startswith(prefix))
               for domain, prefix in rules)


def search_message(body, tool, search):
    model = body.get('model')
    messages = body.get('messages')
    if (not isinstance(model, str) or not model or not isinstance(messages, list) or not messages or
            not isinstance(messages[-1], dict) or messages[-1].get('role') != 'user'):
        raise invalid('网页搜索需要模型和用户查询')
    text = messages[-1].get('content')
    if isinstance(text, list):
        text = ' '.join(block['text'] for block in text if isinstance(block, dict) and
                        block.get('type') == 'text' and isinstance(block.get('text'), str))
    if not isinstance(text, str):
        raise invalid('网页搜索需要文本查询')
    query = text.strip().removeprefix('Perform a web search for the query:').strip()
    allowed = domain_rules(tool, 'allowed_domains')
    blocked = domain_rules(tool, 'blocked_domains')
    if allowed and blocked:
        raise invalid('allowed_domains 和 blocked_domains 请选择一种')
    uses = tool.get('max_uses', 1)
    if type(uses) is not int or uses < 1:
        raise invalid('max_uses 必须为正整数', 'max_uses')

    call_id = 'srvtoolu_ws_' + secrets.token_hex(12)
    requests = 0
    try:
        domains = list(dict.fromkeys(domain for domain, _ in allowed))
        if len(domains) > 10:
            raise invalid('当前搜索渠道每次最多限定 10 个不同域名', 'allowed_domains')
        result = search({'query': query, 'domains': domains, 'max_results': 50 if blocked or allowed else 10,
                         'response_length': 'medium'}, call_id)
        requests = result['usage']['search_calls']
    except HubError as error:
        if error.status in (400, 401, 402, 403):
            raise
        code = 'too_many_requests' if error.status == 429 else 'unavailable'
        content = {'type': 'web_search_tool_result_error', 'error_code': code}
        answer = error.message
    else:
        sources = [source for source in result['output']['sources']
                   if (not allowed or matches(source, allowed)) and not matches(source, blocked)][:10]
        content = [{'type': 'web_search_result', 'url': source['url'], 'title': source['title'],
                    'page_age': source.get('published_at') or source.get('published'), 'encrypted_content': ''}
                   for source in sources]
        answer = '\n\n'.join(f"{source['title']}\n{source['url']}\n{(source.get('content') or source['snippet'])[:1000]}" for source in sources)
        if not answer:
            answer = '未找到可用的网页来源。'

    return {'type': 'message', 'id': 'msg_ws_' + secrets.token_hex(12), 'role': 'assistant', 'model': model,
            'content': [{'type': 'server_tool_use', 'id': call_id, 'name': 'web_search', 'input': {'query': query}},
                        {'type': 'web_search_tool_result', 'tool_use_id': call_id, 'content': content},
                        {'type': 'text', 'text': answer}], 'stop_reason': 'end_turn', 'stop_sequence': None,
            'usage': {'input_tokens': 0, 'output_tokens': 0, 'server_tool_use': {'web_search_requests': requests}}}


def stream_search_message(message):
    def frame(event, **data):
        return f"event: {event}\ndata: {json.dumps({'type': event, **data}, ensure_ascii=False)}\n\n"

    frames = [frame('message_start', message={**message, 'content': [], 'stop_reason': None})]
    for index, block in enumerate(message['content']):
        value = block
        if block['type'] == 'text':
            value = {'type': 'text', 'text': ''}
        elif block['type'] == 'server_tool_use':
            value = {**block, 'input': {}}
        frames.append(frame('content_block_start', index=index, content_block=value))
        if block['type'] == 'text':
            frames.append(frame('content_block_delta', index=index, delta={'type': 'text_delta', 'text': block['text']}))
        elif block['type'] == 'server_tool_use':
            frames.append(frame('content_block_delta', index=index,
                                delta={'type': 'input_json_delta', 'partial_json': json.dumps(block['input'], ensure_ascii=False)}))
        frames.append(frame('content_block_stop', index=index))
    frames.extend([frame('message_delta', delta={'stop_reason': 'end_turn', 'stop_sequence': None}, usage=message['usage']),
                   frame('message_stop')])
    return ''.join(frames).encode()
