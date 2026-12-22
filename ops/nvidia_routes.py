"""Synchronize availability on the existing NVIDIA account; never onboard models."""
import json
import re
import httpx
from ops import admin_api as api
from ops.admin_api import ROOT
from ops.credentials import accounts as account_credentials
STATE = ROOT/'deployment/private/config/nvidia-account.json'


def sync_credentials(admin, account_id, ready):
    # Administration responses hide credentials and some connection settings.
    # A PUT replaces that map, so merge against the stored record instead.
    current = account_credentials([account_id])[account_id]
    desired = {**current, 'model_mapping':current['model_mapping'] if ready is None else ready,
        'base_url':'http://127.0.0.1:8096',
        'api_key':(ROOT/'secrets/nvidia/internal_key.txt').read_text().strip(),
        'openai_capabilities':['chat_completions'],'pool_mode':True,
        'pool_mode_retry_count':0,'pool_mode_retry_status_codes':[],
        'pool_manages_transient_errors':True}
    if current != desired:
        api.request(f'/api/v1/admin/accounts/{account_id}',admin,
                    {'credentials':desired},'PUT')
        if account_credentials([account_id])[account_id] != desired:
            raise RuntimeError('NVIDIA connection settings were not saved completely')


def sync(admin):
    """Update pool metadata while retaining the published routes and helpers."""
    state = json.loads(STATE.read_text())
    account_id = state['account_id']
    mapping = account_credentials([account_id])[account_id].get('model_mapping')
    if not mapping:
        raise RuntimeError('The NVIDIA account has no published model mappings')
    health = httpx.get('http://127.0.0.1:8096/health',trust_env=False,timeout=5).json()
    ready = {public:physical for public,physical in mapping.items()
             if health.get('model_availability',{}).get(physical,{}).get('available',True)}
    account = api.request(f"/api/v1/admin/accounts/{account_id}",admin)
    name = f"NVIDIA 精选模型（{len(health['members'])} Key 内部轮换·代理）"
    metadata = {}
    # Preserve the operator's explicit overseas proxy binding on route syncs.
    # Its loopback DIRECT rule reaches this host's pool; provider requests use
    # the pool's separately qualified overseas egress.
    proxy_id = json.loads((ROOT/'deployment/private/config/nvidia-pool.json').read_text()).get('gateway_proxy_id')
    if proxy_id is not None:
        if type(proxy_id) is not int or proxy_id <= 0:
            raise RuntimeError('Configured NVIDIA gateway proxy must be a positive proxy ID')
        if account.get('proxy_id') != proxy_id:
            metadata['proxy_id'] = proxy_id
    if account['name'] != name:
        metadata['name'] = name
    notes = re.sub(r'\b(?:Thirty|\d+) private keys',f"{len(health['members'])} private keys",account.get('notes') or '')
    if notes != account.get('notes'):
        metadata['notes'] = notes
    if metadata:
        api.request(f"/api/v1/admin/accounts/{state['account_id']}",admin,metadata,'PUT')
    if state.get('vision_enabled') and not account['extra'].get('image_bridge_account_id'):
        from internal_tools.vision_routing import PRIMARY, OMNI
        desired_extra = dict(account['extra'])
        desired_extra.update(nvidia_image_tool='configured',
            image_bridge_account_id=state['account_id'],image_bridge_model=PRIMARY,
            image_bridge_reasoning_effort='low',
            image_bridge_fallback_account_id=state['account_id'],image_bridge_fallback_model=OMNI)
        if desired_extra != account['extra']:
            api.request(f"/api/v1/admin/accounts/{state['account_id']}",admin,{'extra':desired_extra},'PUT')
    sync_credentials(admin, account_id, None)
    print(json.dumps({'ready_models':list(ready),'unavailable_models':sorted(set(mapping)-set(ready))}))


if __name__ == '__main__':
    sync(api.login())
