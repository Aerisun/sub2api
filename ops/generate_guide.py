#!/usr/bin/env python3
"""Refresh the public guide and shared chat model catalog from the live allowlist."""

from html import escape
import json
from pathlib import Path
import re

from ops import admin_api as api

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / 'frontend/public/api-guide.html'
CUSTOMER_GROUP_ID = 9
TOOL_IDS = {'image_generation', 'image_recognition', 'web_search'}
FAMILIES = (
    ('gpt-6', 'OpenAI'), ('gpt-5.6', 'OpenAI'),
    ('claude-', 'Claude'), ('kimi-', 'Kimi'), ('glm-', 'GLM'),
    ('deepseek-', 'DeepSeek'), ('qwen', 'Qwen'), ('minimax-', 'MiniMax'),
    ('gemini-', 'Gemini'),
    ('laguna-', 'Poolside'),
    ('nemotron-', 'NVIDIA'), ('nvidia/', 'NVIDIA'), ('step-', '阶跃星辰'),
)
# Keep in sync with chatModelHasNativeVision in backend/internal/handler/chat_image_tool.go.
VERIFIED_IMAGE_MODELS = {
    'qwen3.8-flash', 'deepseek-v4.1-flash-1017', 'deepseek-v4.1-flash-1214', 'glm-5.3-flash', 'claude-sonnet-4-6',
    'claude-haiku-5-5', 'claude-sonnet-5-5', 'claude-opus-5-5', 'claude-fable-5-2',
}
# Endpoint constraints, checked against Qiniu's model_constraints and NVIDIA model cards.
# These describe the active routing pool, rather than Claude's assumed alias window.
MODEL_LIMITS = {
    'gpt-6.3-astra': (872000,128000),
    'gpt-6.2-astra': (872000,128000),
    'gpt-6.2-sol': (872000,128000),
    'gpt-6.1-terra': (872000,128000),
    'deepseek-v4.1-flash-1017': (1000000,384000),
    'deepseek-v4.1-flash-1214': (1000000,384000),
    'qwen3.8-flash': (1000000,128000),
    'nemotron-3.5-super-vl': (1000000,131072),
    **{model: (1050000, 128000) for model in ('gpt-6.1-sol', 'gpt-6-astra', 'gpt-6-sol', 'gpt-6-luna',
                                            'gpt-5.6-sol', 'gpt-5.6-terra', 'gpt-5.6-luna')},
}

# Offline setup fallback for the currently published models. The authenticated
# Claude discovery endpoint supplies routing-pool context limits when available.
CLAUDE_CONTEXT_WINDOWS = {
    **{model: 872000 for model in MODEL_LIMITS if model.startswith('gpt-')},
    **dict.fromkeys(('claude-fable-5-2', 'claude-opus-5-5', 'claude-sonnet-5-5',
                     'claude-sonnet-4-6', 'claude-haiku-5-5', 'deepseek-v4.1-flash-1017',
                     'deepseek-v4.1-flash-1214', 'qwen3.8-flash', 'glm-5.3-flash',
                     'nemotron-3.5-lightning', 'nemotron-3.5-super-vl'), 1000000),
    'laguna-xs-2.1': 262144,
}

NVIDIA_REASONING = {
    'nemotron-3.5-super-vl': ('none', 'low', 'high'),
}


SPECIAL = {
    'embedding': '向量编码',
    'rerank': '重排',
    'image': '图片生成',
    'realtime': '实时语音',
}


def kind(model, details=None):
    name = model.lower()
    published = (details or {}).get(name, {}).get('kind')
    if published in SPECIAL or published == 'chat':
        return published
    if name in api.EMBEDDING_MODELS or '-embed-' in name:
        return 'embedding'
    if name in api.RERANK_MODELS or '-rerank-' in name:
        return 'rerank'
    if name.startswith('gpt-image-'):
        return 'image'
    if name.startswith('gpt-realtime-'):
        return 'realtime'
    return 'chat'


def family(model, details=None):
    if kind(model, details) in SPECIAL:
        return SPECIAL[kind(model, details)]
    return next((label for prefix, label in FAMILIES if model.lower().startswith(prefix)), '其他')


def ordered(models, details=None):
    labels = [label for _, label in FAMILIES] + ['其他', *SPECIAL.values()]
    return sorted(set(models) - TOOL_IDS, key=lambda model: (labels.index(family(model, details)), model))


def render_catalog(models, details=None):
    details = details or {}
    groups = {}
    for model in ordered(models, details):
        groups.setdefault(family(model, details), []).append(model)
    output = []
    for label, entries in groups.items():
        buttons = []
        for model in entries:
            detail = details.get(model.lower(), {})
            display = detail.get('display_name') or model
            attributes = f' data-model-label="{escape(display)}"' if display != model else ''
            if kind(model, details) == 'chat' and model.lower() in CLAUDE_CONTEXT_WINDOWS:
                attributes += f' data-claude-context-window="{CLAUDE_CONTEXT_WINDOWS[model.lower()]}"'
            buttons.append(f'<button class="docs-model-id docs-copy btn btn-secondary" type="button" '
                           f'data-model-id="{escape(model)}" data-model-kind="{kind(model, details)}"{attributes} '
                           f'data-copy="{escape(model)}" aria-label="复制 {escape(model)}">{escape(display)}</button>')
        output.append(f'<div class="docs-model-group"><h3>{label}</h3>'
                      f'<div class="docs-model-ids">{"".join(buttons)}</div></div>')
    return '\n'.join(output)


def chat_model_catalog(models, details=None):
    entries = {}
    for model in ordered(models, details):
        if kind(model, details) != 'chat':
            continue
        entry = {'name': model}
        if model in MODEL_LIMITS:
            context, output = MODEL_LIMITS[model]
            entry['limit'] = {'context': context, 'output': min(output, context)}
        if model in NVIDIA_REASONING:
            levels = NVIDIA_REASONING[model]
            entry['reasoning'] = True
            entry['options'] = {'reasoningEffort': levels[0]}
            entry['variants'] = {('off' if level == 'none' else level): {'reasoningEffort': level}
                                 for level in levels}
            entry['modalities'] = {'input': ['text'], 'output': ['text']}
        elif model.lower().startswith(('deepseek-v4.1-flash', 'nemotron-')):
            entry['reasoning'] = True
            entry['options'] = {'reasoningEffort': 'low'}
            entry['variants'] = {effort: {'reasoningEffort': effort}
                                 for effort in ('auto', 'low', 'medium', 'high', 'xhigh', 'max')}
            entry['variants']['off'] = {'reasoningEffort': 'none'}
        if model.lower().startswith('gemini-') and 'image' not in model:
            entry['reasoning'] = True
            entry['options'] = {'reasoningEffort': 'low'}
            entry['variants'] = {effort: {'reasoningEffort': effort} for effort in ('low', 'medium', 'high', 'auto')}
        if model in {'claude-sonnet-4-6', 'claude-opus-4-6-thinking'}:
            entry['reasoning'] = True
            entry['options'] = {'reasoningEffort': 'low'}
            entry['variants'] = {effort: {'reasoningEffort': effort}
                                 for effort in ('auto', 'low', 'medium', 'high', 'xhigh', 'max')}
            if model == 'claude-sonnet-4-6':
                entry['variants']['off'] = {'reasoningEffort': 'none'}
        if model.startswith(('gpt-6', 'gpt-5.6')):
            entry['reasoning'] = True
            entry['options'] = {'reasoningEffort': 'low' if model in ('gpt-6.1-terra', 'gpt-6.2-astra', 'gpt-6.2-sol') else 'medium'}
            entry['variants'] = {effort: {'reasoningEffort': effort}
                                 for effort in ('low', 'medium', 'high', 'xhigh', 'max')}
            if model not in ('gpt-6-astra', 'gpt-6.1-sol', 'gpt-6.2-astra', 'gpt-6.2-sol', 'gpt-6.3-astra'):
                entry['variants']['off'] = {'reasoningEffort': 'none'}
            entry['modalities'] = {'input': ['text', 'image'], 'output': ['text']}
        if model in VERIFIED_IMAGE_MODELS:
            entry['modalities'] = {'input': ['text', 'image'], 'output': ['text']}
        entries[model] = entry
    return entries


def guide_models(group):
    if group['status'] != 'active' or not group['model_allowlist']['enabled']:
        raise RuntimeError('Guide requires the active customer model allowlist')
    models = set(group['model_allowlist']['models']) - TOOL_IDS
    priced = {model for entry in group['model_pricing'] for model in entry['models']}
    if not models or models - priced:
        raise RuntimeError('Guide models must have configured prices')
    return ordered(models, group['model_allowlist'].get('model_details'))


def render_retrieval_examples(content, models, details):
    defaults = {capability: next((model for model in models if kind(model, details) == capability),
                                 f'YOUR_{capability.upper()}_MODEL_ID')
                for capability in ('embedding', 'rerank')}

    def render(match):
        opening, capability, variant, body = match.groups()
        if variant == '-python':
            body = re.sub(r'(post\("(embeddings|rerank)",\s*\{\s*"model":\s*)"[^"]*"',
                          lambda field: f'{field[1]}"{escape(defaults[field[2].removesuffix("s")])}"', body)
        else:
            body = re.sub(r'''((?:"model":|\bmodel =)\s*)(["'])[^"']*\2''',
                          lambda field: field[1] + field[2] + escape(defaults[capability]) + field[2], body, count=1)
        return opening + body + '</code>'

    return re.sub(r'(<code id="(embedding|rerank)(-windows|-python)?-code">)(.*?)</code>', render, content, flags=re.S)


def generate(group, *, guide_path=GUIDE, catalog_path=None):
    models = guide_models(group)
    details = group['model_allowlist'].get('model_details', {})
    content = guide_path.read_text()
    start, end = '<!-- MODEL_IDS_START -->', '<!-- MODEL_IDS_END -->'
    if content.count(start) != 1 or content.count(end) != 1:
        raise RuntimeError('Guide model catalog markers missing or duplicated')
    before, remainder = content.split(start)
    _, after = remainder.split(end)
    content = before + start + '\n' + render_catalog(models, details) + '\n' + end + after
    content, count = re.subn(r'(<span\b[^>]*\bid="models-count"[^>]*>)[^<]*(</span>)',
                            lambda match: match[1] + str(len(models)) + ' 个模型' + match[2], content)
    if count != 1:
        raise RuntimeError('Guide model count missing or duplicated')
    guide_path.write_text(render_retrieval_examples(content, models, details))
    catalog_path = catalog_path or ROOT / 'frontend/src/config/aerisunModels.json'
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog = chat_model_catalog(models, details)
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + '\n')
    windows = {model: CLAUDE_CONTEXT_WINDOWS[model.lower()] for model in catalog if model.lower() in CLAUDE_CONTEXT_WINDOWS}
    catalog_path.with_name('claudeModelWindows.json').write_text(json.dumps(windows, indent=2) + '\n')
    print(f'Published {len(models)} guide model IDs and {len(catalog)} shared chat models.')


if __name__ == '__main__':
    generate(api.request(f'/api/v1/admin/groups/{CUSTOMER_GROUP_ID}', api.login()))
