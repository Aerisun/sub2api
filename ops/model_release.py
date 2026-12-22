"""Publish model changes across the live Compose deployment from one JSON file."""
import argparse
import copy
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from uuid import uuid4

from ops import generate_guide, generate_prices
from ops.admin_api import ROOT


RECOVERY = ROOT / 'deployment/private/recovery'
POOL = RECOVERY / 'nvidia-pool.json'
COMPOSE = ['docker', 'compose', '--env-file', str(RECOVERY/'compose.env'),
           '-f', str(ROOT/'deploy/docker-compose.local.yml'), '-f', str(RECOVERY/'compose.yaml')]
MODEL_ID = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,199}')
FILES = {
    'api-guide.html': generate_guide.GUIDE,
    'model-prices.html': generate_prices.OUTPUT,
    'aerisunModels.json': ROOT/'frontend/src/config/aerisunModels.json',
    'claudeModelWindows.json': ROOT/'frontend/src/config/claudeModelWindows.json',
}


def sql(statement):
    return subprocess.run(['docker', 'exec', '-i', 'sub2api-recovery-postgres',
                           'psql', '-U', 'sub2api', '-XAtq', '-v', 'ON_ERROR_STOP=1'],
                          input=statement, text=True, stdout=subprocess.PIPE, check=True,
                          timeout=30).stdout.strip()


def literal(value, kind=''):
    if value is None:
        return 'NULL' + kind
    if kind == '::jsonb':
        value = json.dumps(value, ensure_ascii=False)
    return "'" + str(value).replace("'", "''") + "'" + kind


def rows(table, fields, condition):
    query = f"SELECT coalesce(jsonb_agg(r ORDER BY id),'[]') FROM (SELECT {fields} FROM {table} WHERE {condition}) r;"
    return json.loads(sql(query))


def exact_routes():
    return rows('composite_model_routes', 'id, group_id, public_model, upstream_model, target_platform, endpoint, enabled',
                "deleted_at IS NULL AND match_type='exact'")


def snapshot(retired, extra_accounts, route_accounts, replacing, monitored, canonical_ids):
    names = ','.join(map(literal, retired | canonical_ids)) or 'NULL'
    mapping_names = ','.join(map(literal, retired | replacing | canonical_ids)) or 'NULL'
    monitor_names = ','.join(map(literal, retired | monitored | canonical_ids)) or 'NULL'
    account_ids = ','.join(map(str, extra_accounts | route_accounts)) or 'NULL'
    return {
        'groups': rows('groups', 'id, status, platform, model_allowlist, model_pricing, model_routing, model_routing_enabled',
                       "deleted_at IS NULL AND status='active'"),
        'accounts': rows('accounts',
            "id, platform, status, schedulable, credentials->'model_mapping' AS model_mapping, extra",
            f"""deleted_at IS NULL AND (id IN ({account_ids}) OR EXISTS (
                SELECT 1 FROM jsonb_each_text(coalesce(credentials->'model_mapping','{{}}'::jsonb)) m
                WHERE lower(m.key) IN ({mapping_names}) OR lower(m.value) IN ({names})))"""),
        'composite_model_routes': exact_routes(),
        'channel_monitors': rows('channel_monitors',
            'id, primary_model, extra_models, name, enabled, last_checked_at, body_override, body_override_mode, api_mode, interval_seconds, jitter_seconds',
            f'''enabled AND (lower(primary_model) IN ({monitor_names}) OR EXISTS (
                SELECT 1 FROM jsonb_array_elements_text(extra_models) AS model WHERE lower(model) IN ({names})))'''),
        'api_keys': rows('api_keys', 'id, group_id, status, allowed_models',
            f'''deleted_at IS NULL AND EXISTS (
                SELECT 1 FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(allowed_models)='array'
                    THEN allowed_models ELSE '[]'::jsonb END) AS model WHERE lower(model) IN ({names}))'''),
    }


def update_model_names(models, retired, renames):
    return list(dict.fromkeys(renames.get(name.lower(), name) for name in models
                              if name.lower() in renames or name.lower() not in retired))


def recase_model_keys(entries, canonical):
    updated = {}
    for key, value in entries.items():
        name = canonical.get(key.lower(), key)
        if name in updated and updated[name] != value:
            raise ValueError(f'Conflicting entries for {name}')
        updated[name] = value
    return updated


def configuration(spec, site):
    retired = {value.lower() for value in spec.get('retire', [])}
    public = [(item, True) for item in spec.get('publish', [])]
    private = [(item, False) for item in spec.get('private_routes', [])]
    changes = public + private
    names = [item['id'] for item, _ in changes]
    rename_pairs = [(item['rename_from'].lower(), item['id']) for item, _ in public if item.get('rename_from')]
    renames = dict(rename_pairs)
    if len(renames) != len(rename_pairs):
        raise ValueError('Each model may only be renamed once per release')
    retired.update(renames)
    canonical = {name.lower(): name for name in spec.get('canonical_ids', [])}
    if any(not MODEL_ID.fullmatch(name) for name in retired | set(names) | set(canonical.values())):
        raise ValueError('Invalid model ID')
    published = {name.lower() for name in names}
    if (retired | canonical.keys()) & published or retired & canonical.keys():
        raise ValueError('Disjoint IDs are required for publication, removal and case normalization')
    extra_accounts = {int(ident): extra for ident, extra in spec.get('account_extras', {}).items()}
    route_accounts = {item['account_id'] for item, _ in changes}
    if any(type(ident) is not int or ident <= 0 for ident in route_accounts | extra_accounts.keys()):
        raise ValueError('Account IDs must be positive integers')
    replacing = {item['id'].lower(): item['account_id'] for item, _ in changes if item.get('replace') is True}
    if any(sum(name.lower() == model for name in names) > 1 for model in replacing):
        raise ValueError('A global replacement needs one account for each model ID')
    monitored = {item['id'].lower() for item, _ in public}
    monitored |= {item['monitor_from'].lower() for item, _ in public if item.get('monitor_from')}
    before = snapshot(retired, set(extra_accounts), route_accounts, set(replacing), monitored, set(canonical))
    current = copy.deepcopy(before)
    groups = current['groups']
    prior_pricing = {group['id']: group['model_pricing'] or [] for group in before['groups']}
    accounts = {account['id']: account for account in current['accounts']}
    for group in groups:
        if group['model_allowlist'] is not None:
            model_list = group['model_allowlist'].get('models') or []
            group['model_allowlist']['models'] = update_model_names(model_list, retired, canonical)
            if 'model_details' in group['model_allowlist']:
                details = group['model_allowlist']['model_details']
                group['model_allowlist']['model_details'] = {name: detail for name, detail in details.items()
                                                              if name.lower() not in retired}
        prices = group['model_pricing'] or []
        for price in prices:
            price['models'] = update_model_names(price['models'], retired, canonical)
        group['model_pricing'] = [price for price in prices if price['models']]
        if group.get('model_routing'):
            group['model_routing'] = recase_model_keys(group['model_routing'], canonical)
    for account in accounts.values():
        mapping = account['model_mapping'] or {}
        account['model_mapping'] = recase_model_keys({name: dest for name, dest in mapping.items()
                                    if name.lower() not in retired and dest.lower() not in retired
                                    and replacing.get(name.lower(), account['id']) == account['id']}, canonical)
        metadata = (account['extra'] or {}).get('upstream_model_metadata', {}).get('models', {})
        for model in list(metadata):
            if model.lower() in retired or replacing.get(model.lower(), account['id']) != account['id']:
                del metadata[model]
    for ident, extra in extra_accounts.items():
        accounts[ident]['extra'] = {**(accounts[ident]['extra'] or {}), **extra}
    for route in current['composite_model_routes']:
        if {route['public_model'].lower(), route['upstream_model'].lower()} & retired:
            route['enabled'] = False
        for field in ('public_model', 'upstream_model'):
            route[field] = canonical.get(route[field].lower(), route[field])
    for monitor in current['channel_monitors']:
        primary = monitor['primary_model'].lower()
        if primary in renames:
            monitor.update(primary_model=renames[primary], last_checked_at=None)
        elif primary in retired:
            monitor['enabled'] = False
        elif primary in canonical:
            monitor['primary_model'] = canonical[primary]
        if monitor['enabled'] and 'extra_models' in monitor:
            monitor['extra_models'] = [name for name in update_model_names(monitor['extra_models'], retired, renames | canonical)
                                       if name.lower() != monitor['primary_model'].lower()]

    routes, memberships = [], set()
    rename_groups = {}
    claimed_groups = set()
    current['new_monitors'] = []
    for item, publish in changes:
        name, upstream, ident = item['id'], item['upstream_model'], item['account_id']
        scope = item.get('group_ids')
        if scope is not None:
            if (not isinstance(scope, list) or not scope or any(type(gid) is not int for gid in scope)
                    or set(scope) - {group['id'] for group in groups}):
                raise ValueError(f'{name} requires valid active group IDs')
        renamed_from = item.get('rename_from', '').lower() if publish else ''
        if not MODEL_ID.fullmatch(upstream) or upstream.lower() in retired:
            raise ValueError(f'Invalid upstream model for {name}')
        account = accounts[ident]
        endpoint = item.get('endpoint', 'any')
        if endpoint not in ('any', 'chat_completions', 'responses', 'messages', 'embeddings', 'rerank', 'images', 'realtime'):
            raise ValueError(f'Unsupported endpoint for {name}')
        kind = item.get('kind', {'embeddings': 'embedding', 'rerank': 'rerank',
                                 'images': 'image', 'realtime': 'realtime'}.get(endpoint, 'chat'))
        detail = {**item.get('catalog', {}), 'kind': kind, 'upstream_model': upstream}
        if not account['schedulable'] or account['status'] != 'active':
            raise ValueError(f'Account {ident} is unavailable')
        if name.lower() not in replacing and account['model_mapping'].get(name, upstream) != upstream:
            raise ValueError(f'{name} is already mapped to a different upstream')
        account['model_mapping'][name] = upstream
        if publish and 'metadata' in item:
            extra = account['extra'] = account['extra'] or {}
            metadata = extra.setdefault('upstream_model_metadata', {'source': 'operator', 'models': {}})
            metadata['models'][name] = {**item['metadata'], 'id': name}
            if upstream != name:
                metadata['models'].setdefault(upstream, {**item['metadata'], 'id': upstream})
        published_groups = []
        for group in groups:
            gid, platform = group['id'], account['platform']
            if scope is not None and gid not in scope:
                continue
            prefixes = site.get('model_publication_exclusions', {}).get(str(gid), [])
            if group['platform'] not in ('composite', platform) or (publish and any(
                    name.lower().startswith(prefix.lower()) for prefix in prefixes)):
                continue
            claim = (gid, name.lower())
            if claim in claimed_groups:
                raise ValueError(f'{name} is assigned twice in group {gid}')
            claimed_groups.add(claim)
            published_groups.append(gid)
            if publish:
                allowlist = group['model_allowlist']
                if allowlist is None:
                    allowlist = group['model_allowlist'] = {'enabled': False, 'models': []}
                if allowlist['enabled'] and name not in allowlist['models']:
                    allowlist['models'].append(name)
                allowlist.setdefault('model_details', {})[name.lower()] = detail
                records = group['model_pricing']
                if not any(name in price['models'] for price in records):
                    pricing = item.get('pricing')
                    if pricing is None and renamed_from:
                        pricing = next((price for price in prior_pricing[gid]
                                        if any(model.lower() == renamed_from for model in price['models'])), None)
                    pricing = pricing or {}
                    if not all(type(pricing.get(field)) in (int, float) and pricing[field] >= 0
                               for field in ('input_price', 'output_price')):
                        raise ValueError(f'{name} requires input/output prices per token')
                    records.append({'platform': platform, **pricing, 'models': [name]})
                if scope is not None and group.get('model_routing_enabled'):
                    if group['model_routing'] is None:
                        group['model_routing'] = {}
                    group['model_routing'][name] = [ident]
            if group['platform'] == 'composite':
                matching = [route for route in current['composite_model_routes']
                            if route['group_id'] == gid and route['public_model'] == name]
                existing = next((route for route in matching if route.get('endpoint', 'any') == endpoint), None)
                conflicts = [route for route in matching if route['enabled'] and (
                    route is not existing or route['upstream_model'] != name or route['target_platform'] != platform)]
                if conflicts and name.lower() not in replacing:
                    raise ValueError(f'Conflicting route for {name} in group {gid}')
                for route in conflicts:
                    route['enabled'] = False
                if existing is None:
                    routes.append((gid, name, platform, endpoint))
                else:
                    existing.update(enabled=True, upstream_model=name, target_platform=platform)
            memberships.add((ident, gid))
        if not published_groups:
            raise ValueError(f'No active groups can route {name}')
        if renamed_from:
            rename_groups[renamed_from] = set(published_groups)
        old_monitor = item.get('monitor_from')
        if old_monitor:
            monitor, = [m for m in current['channel_monitors'] if m['primary_model'] == old_monitor]
            monitor.update(enabled=True, primary_model=name,
                           name=item.get('metadata', {}).get('display_name', name), last_checked_at=None,
                           body_override=item.get('probe_body', {'max_tokens': 256}))
        elif publish and item.get('monitor') is not False:
            configure_monitor(item, detail, account, endpoint, site, before, current)
    for key in current['api_keys']:
        gid = key.get('group_id')
        permitted = {old: new for old, new in renames.items() if gid is None or gid in rename_groups[old]}
        models = update_model_names(key['allowed_models'], retired, permitted | canonical)
        if models:
            key['allowed_models'] = models
        else:
            key['status'] = 'disabled'
    for group in groups:
        allowlist = group['model_allowlist']
        if allowlist and allowlist['enabled'] and not allowlist.get('models'):
            raise ValueError(f"Group {group['id']} would have an empty model allowlist")
    memberships = [pair for pair in sorted(memberships) if sql(
        f'SELECT count(*) FROM account_groups WHERE account_id={pair[0]} AND group_id={pair[1]};') == '0']
    return before, current, routes, memberships


def configure_monitor(item, detail, account, endpoint, site, before, after):
    options = item.get('monitor') or {}
    source = options.get('source_id', site.get('model_monitor_sources', {}).get(account['platform']))
    # Image and realtime calls need an explicit probe choice and budget.
    if source is None or (detail['kind'] in ('image', 'realtime') and not options):
        return
    if type(source) is not int or source <= 0:
        raise ValueError('Monitor source ID must be a positive integer')
    name = item['id']
    mode = options.get('api_mode', endpoint if endpoint in ('embeddings', 'rerank', 'responses') else 'chat_completions')
    if mode not in ('chat_completions', 'responses', 'embeddings', 'rerank'):
        raise ValueError(f'Unsupported monitor mode for {name}')
    interval = options.get('interval_seconds', 14400)
    if type(interval) is not int or not 15 <= interval <= 14400:
        raise ValueError(f'Invalid monitor interval for {name}')
    jitter = options.get('jitter_seconds', 0)
    if type(jitter) is not int or not 0 <= jitter <= min(3600, interval - 15):
        raise ValueError(f'Invalid monitor jitter for {name}')
    override = options.get('body_override')
    if override is None and account['platform'] == 'openai' and mode == 'chat_completions':
        override = {'max_tokens': 256}
    record = {'primary_model': name, 'name': detail.get('display_name', name), 'source': source,
              'api_mode': mode, 'interval_seconds': interval, 'jitter_seconds': jitter,
              'body_override_mode': 'merge' if override else 'off', 'body_override': override,
              'created_at': datetime.now(timezone.utc).isoformat()}
    existing = [m for m in after['channel_monitors'] if m['enabled'] and m['primary_model'].lower() == name.lower()]
    if not item.get('replace') and existing:
        return
    prior_models = [g['model_allowlist'].get('model_details', {}).get(name.lower())
                    for g in before['groups'] if g['model_allowlist']]
    if len(existing) == 1 and any(previous == detail for previous in prior_models) and all(
            existing[0].get(key) == record[key] for key in ('api_mode', 'interval_seconds', 'jitter_seconds',
                                                          'name', 'body_override', 'body_override_mode')):
        return
    for monitor in existing:
        monitor['enabled'] = False
    after['new_monitors'].append(record)


def migration(before, after, routes, memberships, *, rollback=False):
    delimiter = f'$release_{uuid4().hex}$'
    columns = {
        'groups': {'model_allowlist': '::jsonb', 'model_pricing': '::jsonb', 'model_routing': '::jsonb'},
        'composite_model_routes': {'enabled': '::boolean', 'public_model': '', 'upstream_model': '', 'target_platform': ''},
        'channel_monitors': {'primary_model': '', 'extra_models': '::jsonb', 'name': '', 'enabled': '::boolean',
                             'last_checked_at': '::timestamptz', 'body_override': '::jsonb',
                             'body_override_mode': '', 'api_mode': '', 'interval_seconds': '::integer',
                             'jitter_seconds': '::integer'},
        'api_keys': {'allowed_models': '::jsonb', 'status': ''},
    }
    yield "BEGIN;"
    yield "SET LOCAL lock_timeout='5s';"
    yield "SET LOCAL standard_conforming_strings=on;"
    yield "SELECT pg_advisory_xact_lock(578930157);"
    yield f"DO {delimiter} BEGIN"
    for table, fields in columns.items():
        for old, new in zip(before[table], after[table], strict=True):
            changes = [col for col in fields if old.get(col) != new.get(col)]
            if not changes:
                continue
            where = ' AND '.join(f'{col} IS NOT DISTINCT FROM {literal(old.get(col), kind)}'
                                 for col, kind in fields.items() if col != 'last_checked_at')
            setters = ', '.join(f'{col}={literal(new[col], fields[col])}' for col in changes)
            yield f"UPDATE {table} SET {setters}, updated_at=now() WHERE id={old['id']} AND {where};"
            yield f"IF NOT FOUND THEN RAISE EXCEPTION 'Concurrent change to {table} {old['id']}'; END IF;"
    changed_accounts = set()
    for old, new in zip(before['accounts'], after['accounts'], strict=True):
        if (old['model_mapping'], old['extra']) == (new['model_mapping'], new['extra']):
            continue
        changed_accounts.add(old['id'])
        old_map, new_map = (literal(x['model_mapping'], '::jsonb') for x in (old, new))
        old_extra, new_extra = (literal(x['extra'], '::jsonb') for x in (old, new))
        map_expression = "credentials - 'model_mapping'" if new['model_mapping'] is None else (
            f"jsonb_set(credentials,'{{model_mapping}}',{new_map})")
        yield (f"UPDATE accounts SET credentials={map_expression}, extra={new_extra}, updated_at=now() "
               f"WHERE id={old['id']} AND credentials->'model_mapping' IS NOT DISTINCT FROM {old_map} "
               f"AND extra IS NOT DISTINCT FROM {old_extra};")
        yield "IF NOT FOUND THEN RAISE EXCEPTION 'Concurrent change to model account'; END IF;"
    for ident, gid in memberships:
        if rollback:
            yield f"DELETE FROM account_groups WHERE account_id={ident} AND group_id={gid} AND priority=1;"
        else:
            yield f"INSERT INTO account_groups(account_id,group_id,priority) VALUES ({ident},{gid},1);"
        changed_accounts.add(ident)
    for gid, name, platform, endpoint in routes:
        model = literal(name)
        if rollback:
            yield (f"DELETE FROM composite_model_routes WHERE group_id={gid} AND public_model={model} "
                   f"AND match_type='exact' AND endpoint={literal(endpoint)} AND target_platform={literal(platform)} "
                   "AND notes='Published by model_release' AND deleted_at IS NULL;")
        else:
            yield (f"INSERT INTO composite_model_routes(group_id,public_model,match_type,target_platform,"
                   f"upstream_model,endpoint,priority,enabled,notes) VALUES ({gid},{model},'exact',"
                   f"{literal(platform)},{model},{literal(endpoint)},1,true,'Published by model_release');")
    for monitor in (before if rollback else after).get('new_monitors', []):
        model, stamp = literal(monitor['primary_model']), literal(monitor['created_at'], '::timestamptz')
        if rollback:
            yield f"UPDATE channel_monitors SET enabled=false WHERE primary_model={model} AND created_at={stamp};"
        else:
            yield (
                "INSERT INTO channel_monitors(name,provider,endpoint,api_key_encrypted,primary_model,group_name,"
                "enabled,interval_seconds,jitter_seconds,body_override_mode,body_override,api_mode,created_by,created_at) "
                f"SELECT {literal(monitor['name'])},provider,endpoint,api_key_encrypted,{model},group_name,true,"
                f"{monitor['interval_seconds']},{monitor['jitter_seconds']},{literal(monitor['body_override_mode'])},"
                f"{literal(monitor['body_override'],'::jsonb')},{literal(monitor['api_mode'])},created_by,{stamp} "
                f"FROM channel_monitors WHERE id={monitor['source']} AND api_key_encrypted<>'';"
            )
            yield "IF NOT FOUND THEN RAISE EXCEPTION 'Monitor credential source is unavailable'; END IF;"
    yield f"END {delimiter};"
    group_ids = [group['id'] for group in after['groups']]
    ids = ','.join(map(str, group_ids)) or "NULL"
    payload = literal({'group_ids': group_ids}, '::jsonb')
    for account in sorted(changed_accounts):
        yield f"INSERT INTO scheduler_outbox(event_type,account_id,payload) VALUES('account_changed',{account},{payload});"
    yield ("INSERT INTO auth_cache_invalidation_outbox(cache_key) "
           "SELECT encode(sha256(convert_to(key,'UTF8')),'hex') FROM api_keys "
           f"WHERE group_id IN ({ids}) AND deleted_at IS NULL AND key<>'';")
    yield "COMMIT;"


def prepare(spec, stage, site):
    before, after, routes, memberships = configuration(spec, site)
    (stage/'db.before.json').write_text(json.dumps(before, ensure_ascii=False, indent=2))
    for name, source, target in (('apply', before, after), ('rollback', after, before)):
        statements = migration(source, target, routes, memberships, rollback=name == 'rollback')
        (stage/f'{name}.sql').write_text('\n'.join(statements) + '\n')
    if after['new_monitors'] or before['channel_monitors'] != after['channel_monitors']:
        (stage/'reload-monitors').touch()
    pool = POOL.read_text()
    configured = json.loads(pool)
    retired = {name.lower() for name in spec.get('retire', [])}
    retired.update(item['rename_from'].lower() for item in spec.get('publish', []) if item.get('rename_from'))
    configured['models'] = [name for name in configured['models'] if name.lower() not in retired]
    for name in ('unavailable_models', 'model_capacities'):
        if name in configured:
            configured[name] = {key: value for key, value in configured[name].items() if key.lower() not in retired}
    (stage/'pool.before.json').write_text(pool)
    after_pool = pool if configured == json.loads(pool) else json.dumps(configured, indent=2) + '\n'
    (stage/'pool.after.json').write_text(after_pool)
    group = next(g for g in after['groups'] if g['id'] == site['customer_group_id'])
    for name, source in FILES.items():
        shutil.copyfile(source, stage/name)
    generate_guide.generate(group, guide_path=stage/'api-guide.html', catalog_path=stage/'aerisunModels.json')
    generate_prices.generate(group, output=stage/'model-prices.html')
    print(json.dumps({'stage': str(stage), 'groups': [g['id'] for g in after['groups']],
                      'retired': sorted(retired), 'published': [m['id'] for m in spec.get('publish', [])]}))


def replace_file(path, data):
    mode = path.stat().st_mode & 0o777
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        stream.write(data)
    try:
        pending.chmod(mode)
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def restart_pool():
    subprocess.run([*COMPOSE, 'up', '-d', '--no-deps', '--force-recreate', '--wait',
                    '--wait-timeout', '45', 'nvidia-pool'], check=True, timeout=55)


def restart_gateway():
    subprocess.run([*COMPOSE, 'up', '-d', '--no-deps', '--force-recreate', '--wait',
                    '--wait-timeout', '60', 'sub2api'], check=True, timeout=75)


def apply(stage, site):
    public = ROOT/site['public_directory']
    targets = {**{public/name: name for name in ('api-guide.html', 'model-prices.html')},
               **{destination: name for name, destination in FILES.items()}}
    backups = {path: path.read_bytes() for path in targets}
    old_pool = (stage/'pool.before.json').read_bytes()
    new_pool = (stage/'pool.after.json').read_bytes()
    if POOL.read_bytes() != old_pool:
        raise RuntimeError('Pool configuration changed after planning')
    committed = False
    reload_monitors = (stage/'reload-monitors').is_file()
    try:
        if new_pool != old_pool:
            replace_file(POOL, new_pool)
            restart_pool()
        sql((stage/'apply.sql').read_text())
        committed = True
        for path, name in targets.items():
            replace_file(path, (stage/name).read_bytes())
        if reload_monitors:
            restart_gateway()
    except BaseException:
        if committed:
            sql((stage/'rollback.sql').read_text())
        if new_pool != old_pool:
            replace_file(POOL, old_pool)
            restart_pool()
        for path, raw in backups.items():
            replace_file(path, raw)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', type=Path)
    parser.add_argument('--stage', type=Path, required=True, help='Directory for the migration and rollback files')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    args.stage.mkdir(mode=0o700, parents=False, exist_ok=False)
    os.umask(0o077)
    site = json.loads((ROOT/'deployment/site.json').read_text())
    spec = json.loads(args.spec.read_text())
    lock_path = ROOT/'var/run/web-publish.lock'
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prepare(spec, args.stage, site)
        if args.apply:
            apply(args.stage, site)


if __name__ == '__main__':
    main()
