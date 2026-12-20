"""Publish model changes across the live Compose deployment from one JSON file."""
import argparse
import copy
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


def active_routes():
    return rows('composite_model_routes', 'id, group_id, public_model, upstream_model, target_platform, enabled',
                'deleted_at IS NULL AND enabled')


def snapshot(retired, extra_accounts, route_accounts):
    names = ','.join(map(literal, retired)) or 'NULL'
    account_ids = ','.join(map(str, extra_accounts | route_accounts)) or 'NULL'
    return {
        'groups': rows('groups', 'id, status, platform, model_allowlist, model_pricing',
                       "deleted_at IS NULL AND status='active'"),
        'accounts': rows('accounts',
            "id, platform, status, schedulable, credentials->'model_mapping' AS model_mapping, extra",
            f"""deleted_at IS NULL AND (id IN ({account_ids}) OR EXISTS (
                SELECT 1 FROM jsonb_each_text(coalesce(credentials->'model_mapping','{{}}'::jsonb)) m
                WHERE lower(m.key) IN ({names}) OR lower(m.value) IN ({names})))"""),
        'composite_model_routes': active_routes(),
        'channel_monitors': rows('channel_monitors',
            'id, primary_model, name, enabled, last_checked_at, body_override',
            f'enabled AND lower(primary_model) IN ({names})'),
        'api_keys': rows('api_keys', 'id, status, allowed_models',
            f'deleted_at IS NULL AND allowed_models ?| array[{names}]'),
    }


def configuration(spec, site):
    retired = {value.lower() for value in spec.get('retire', [])}
    public = [(item, True) for item in spec.get('publish', [])]
    private = [(item, False) for item in spec.get('private_routes', [])]
    changes = public + private
    names = [item['id'] for item, _ in changes]
    if any(not MODEL_ID.fullmatch(name) for name in retired | set(names)):
        raise ValueError('Invalid model ID')
    if len(names) != len({name.lower() for name in names}) or retired & {name.lower() for name in names}:
        raise ValueError('Model IDs in a release must be unique')
    extra_accounts = {int(ident): extra for ident, extra in spec.get('account_extras', {}).items()}
    route_accounts = {item['account_id'] for item, _ in changes}
    if any(type(ident) is not int or ident <= 0 for ident in route_accounts | extra_accounts.keys()):
        raise ValueError('Account IDs must be positive integers')
    before = snapshot(retired, set(extra_accounts), route_accounts)
    current = copy.deepcopy(before)
    groups = current['groups']
    accounts = {account['id']: account for account in current['accounts']}
    for group in groups:
        if group['model_allowlist'] is not None:
            model_list = group['model_allowlist'].get('models') or []
            group['model_allowlist']['models'] = [name for name in model_list if name.lower() not in retired]
            if group['model_allowlist']['enabled'] and not group['model_allowlist']['models']:
                raise ValueError(f"Group {group['id']} would have an empty model allowlist")
        prices = group['model_pricing'] or []
        for price in prices:
            price['models'] = [name for name in price['models'] if name.lower() not in retired]
        group['model_pricing'] = [price for price in prices if price['models']]
    for account in accounts.values():
        mapping = account['model_mapping'] or {}
        account['model_mapping'] = {name: dest for name, dest in mapping.items()
                                    if name.lower() not in retired and dest.lower() not in retired}
        metadata = (account['extra'] or {}).get('upstream_model_metadata', {}).get('models', {})
        for model in list(metadata):
            if model.lower() in retired:
                del metadata[model]
    for ident, extra in extra_accounts.items():
        accounts[ident]['extra'] = {**(accounts[ident]['extra'] or {}), **extra}
    for route in current['composite_model_routes']:
        if {route['public_model'].lower(), route['upstream_model'].lower()} & retired:
            route['enabled'] = False
    for monitor in current['channel_monitors']:
        monitor['enabled'] = False
    for key in current['api_keys']:
        models = [name for name in key['allowed_models'] if name.lower() not in retired]
        if models:
            key['allowed_models'] = models
        else:
            key['status'] = 'disabled'

    routes, memberships = [], set()
    for item, publish in changes:
        name, upstream, ident = item['id'], item['upstream_model'], item['account_id']
        if not MODEL_ID.fullmatch(upstream) or upstream.lower() in retired:
            raise ValueError(f'Invalid upstream model for {name}')
        account = accounts[ident]
        if not account['schedulable'] or account['status'] != 'active':
            raise ValueError(f'Account {ident} is unavailable')
        if account['model_mapping'].get(name, upstream) != upstream:
            raise ValueError(f'{name} is already mapped to a different upstream')
        account['model_mapping'][name] = upstream
        if publish and 'metadata' in item:
            extra = account['extra'] = account['extra'] or {}
            metadata = extra.setdefault('upstream_model_metadata', {'source': 'operator', 'models': {}})
            metadata['models'][name] = {**item['metadata'], 'id': name}
        published_groups = []
        for group in groups:
            gid, platform = group['id'], account['platform']
            prefixes = site.get('model_publication_exclusions', {}).get(str(gid), [])
            if group['platform'] not in ('composite', platform) or (publish and any(
                    name.lower().startswith(prefix.lower()) for prefix in prefixes)):
                continue
            published_groups.append(gid)
            if publish:
                allowlist = group['model_allowlist']
                if allowlist and allowlist['enabled'] and name not in allowlist['models']:
                    allowlist['models'].append(name)
                pricing = item['pricing']
                if not all(type(pricing.get(field)) in (int, float) and pricing[field] >= 0
                           for field in ('input_price', 'output_price')):
                    raise ValueError(f'{name} requires input/output prices per token')
                records = group['model_pricing']
                if not any(name in price['models'] for price in records):
                    records.append({**pricing, 'models': [name], 'platform': platform})
            if group['platform'] == 'composite':
                matching = [route for route in current['composite_model_routes']
                            if route['enabled'] and route['group_id'] == gid and route['public_model'] == name]
                if any(route['upstream_model'] != name or route['target_platform'] != platform for route in matching):
                    raise ValueError(f'Conflicting route for {name} in group {gid}')
                if not matching:
                    routes.append((gid, name, platform))
            memberships.add((ident, gid))
        if not published_groups:
            raise ValueError(f'No active groups can route {name}')
        old_monitor = item.get('monitor_from')
        if old_monitor:
            monitor, = [m for m in current['channel_monitors'] if m['primary_model'] == old_monitor]
            monitor.update(enabled=True, primary_model=name,
                           name=item.get('metadata', {}).get('display_name', name), last_checked_at=None,
                           body_override=item.get('probe_body', {'max_tokens': 256}))
    memberships = [pair for pair in sorted(memberships) if sql(
        f'SELECT count(*) FROM account_groups WHERE account_id={pair[0]} AND group_id={pair[1]};') == '0']
    return before, current, routes, memberships


def migration(before, after, routes, memberships, *, rollback=False):
    delimiter = f'$release_{uuid4().hex}$'
    columns = {
        'groups': {'model_allowlist': '::jsonb', 'model_pricing': '::jsonb'},
        'composite_model_routes': {'enabled': '::boolean'},
        'channel_monitors': {'primary_model': '', 'name': '', 'enabled': '::boolean',
                             'last_checked_at': '::timestamptz', 'body_override': '::jsonb'},
        'api_keys': {'allowed_models': '::jsonb', 'status': ''},
    }
    yield "BEGIN;"
    yield "SET LOCAL lock_timeout='5s';"
    yield "SET LOCAL standard_conforming_strings=on;"
    yield "SELECT pg_advisory_xact_lock(578930157);"
    yield f"DO {delimiter} BEGIN"
    for table, fields in columns.items():
        for old, new in zip(before[table], after[table], strict=True):
            changes = [col for col in fields if old[col] != new[col]]
            if not changes:
                continue
            where = ' AND '.join(f'{col} IS NOT DISTINCT FROM {literal(old[col], kind)}'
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
    for gid, name, platform in routes:
        model = literal(name)
        if rollback:
            yield (f"DELETE FROM composite_model_routes WHERE group_id={gid} AND public_model={model} "
                   "AND notes='Published by model_release';")
        else:
            yield (f"INSERT INTO composite_model_routes(group_id,public_model,match_type,target_platform,"
                   f"upstream_model,endpoint,priority,enabled,notes) VALUES ({gid},{model},'exact',"
                   f"{literal(platform)},{model},'any',1,true,'Published by model_release');")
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
    pool = POOL.read_text()
    configured = json.loads(pool)
    retired = {name.lower() for name in spec.get('retire', [])}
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
    try:
        if new_pool != old_pool:
            replace_file(POOL, new_pool)
            restart_pool()
        sql((stage/'apply.sql').read_text())
        committed = True
        for path, name in targets.items():
            replace_file(path, (stage/name).read_bytes())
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
