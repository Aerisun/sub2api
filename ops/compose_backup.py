"""Create a private unencrypted restore bundle for the Compose deployment."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile

from ops.backup_store import file_digest
from ops.backup import sqlite_snapshot


ROOT = Path(__file__).resolve().parents[1]
DEPLOYMENT = ROOT / 'deployment/private/recovery'
BACKUPS = ROOT / 'backups/recovery'
QINIU_CONFIG = DEPLOYMENT / 'qiniu-pool.json'
QINIU_TOKEN = ROOT / 'secrets/qiniu/internal_key.txt'
QINIU_STATE = DEPLOYMENT / 'state/qiniu/runtime-state.json'
COMPOSE = [
    'docker', 'compose', '--env-file', str(DEPLOYMENT / 'compose.env'),
    '-f', str(ROOT / 'deploy/docker-compose.local.yml'),
    '-f', str(DEPLOYMENT / 'compose.yaml'),
]


def execute(*args, **kwargs):
    return subprocess.run([*COMPOSE, 'exec', '-T', *args], cwd=ROOT, check=True, **kwargs)


def snapshot_database(destination):
    with destination.open('wb') as dump:
        execute('postgres', 'pg_dump', '-U', 'sub2api', '-d', 'sub2api',
                '--format=custom', '--compress=0', '--no-owner', '--no-privileges', stdout=dump)
    with destination.open('rb') as dump:
        execute('postgres', 'pg_restore', '--list', stdin=dump, stdout=subprocess.DEVNULL)


def snapshot_redis(destination):
    result = execute('redis', 'mktemp', '/tmp/sub2api-backup-XXXXXXXX',
                     capture_output=True, text=True)
    remote = result.stdout.strip()
    try:
        execute('redis', 'redis-cli', '--rdb', remote, capture_output=True)
        execute('redis', 'redis-check-rdb', remote, stdout=subprocess.DEVNULL)
        with destination.open('wb') as dump:
            execute('redis', 'cat', remote, stdout=dump)
    finally:
        execute('redis', 'rm', '--', remote)


def source_members():
    files = subprocess.check_output(
        ['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'], cwd=ROOT,
    ).split(b'\0')
    return [ROOT / os.fsdecode(name) for name in sorted(set(files)) if name]


def project_members():
    configuration = [path for path in DEPLOYMENT.iterdir()
                     if path.is_file() and path.suffix not in ('.log', '.key')]
    credentials = list((ROOT / 'secrets/nvidia').glob('*')) + [
        ROOT / 'secrets/qiniu/api_keys.json', QINIU_TOKEN,
    ]
    runtime = [ROOT / 'runtime/bin/mihomo', DEPLOYMENT / 'state/mihomo/providers',
               DEPLOYMENT / 'state/local-clash/providers']
    return source_members() + configuration + credentials + runtime + [ROOT / 'var/www']


def main():
    os.umask(0o077)
    BACKUPS.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    target = BACKUPS / f'sub2api-compose-{stamp}.tar.gz'
    with tempfile.TemporaryDirectory(prefix='.compose-backup-', dir=BACKUPS) as work:
        stage = Path(work)
        database, redis = stage / 'database.dump', stage / 'redis.rdb'
        snapshot_database(database)
        snapshot_redis(redis)
        tool_database = DEPLOYMENT / 'state/tools/image-hub/tasks.sqlite3'
        tool_snapshot = stage / tool_database.name
        if tool_database.is_file():
            sqlite_snapshot(tool_database, tool_snapshot)
        qiniu_snapshot = stage / QINIU_STATE.name
        qiniu_snapshot.write_bytes(QINIU_STATE.read_bytes())
        manifest = {
            'format': 'sub2api-compose-v1',
            'created_at': stamp,
            'git_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
            'database_sha256': file_digest(database),
            'redis_sha256': file_digest(redis),
            'encrypted': False,
        }
        (stage / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        pending = stage / target.name
        with tarfile.open(pending, 'w:gz', compresslevel=3) as archive:
            for path in project_members():
                if path.exists() or path.is_symlink():
                    archive.add(path, arcname=f'project/{path.relative_to(ROOT)}')
            for path in (database, redis, stage / 'manifest.json'):
                archive.add(path, arcname=path.name)
            if tool_snapshot.exists():
                archive.add(tool_snapshot, arcname=f'project/{tool_database.relative_to(ROOT)}')
            archive.add(qiniu_snapshot, arcname=f'project/{QINIU_STATE.relative_to(ROOT)}')

        key_counts = {}
        with tarfile.open(pending, 'r:gz') as archive:
            for member in ('project/deployment/private/recovery/compose.yaml', 'database.dump', 'redis.rdb'):
                archive.getmember(member)
            for pool in ('nvidia', 'qiniu'):
                credentials = Path('secrets') / pool / 'api_keys.json'
                with archive.extractfile(f'project/{credentials}') as file:
                    keys = json.load(file)['keys']
                original = json.loads((ROOT / credentials).read_text())['keys']
                if not keys or keys != original:
                    raise RuntimeError(f'The bundle does not contain the {pool} credential set')
                key_counts[f'{pool}_keys'] = len(keys)
            for path, source in ((QINIU_CONFIG, QINIU_CONFIG), (QINIU_TOKEN, QINIU_TOKEN),
                                 (QINIU_STATE, qiniu_snapshot)):
                with archive.extractfile(f'project/{path.relative_to(ROOT)}') as file:
                    if file.read() != source.read_bytes():
                        raise RuntimeError(f'The bundle does not contain {path.name}')

        os.link(pending, target)
    checksum = target.with_name(target.name + '.sha256')
    with checksum.open('x') as file:
        file.write(f'{file_digest(target)}  {target.name}\n')
    print(json.dumps({'archive': str(target), 'bytes': target.stat().st_size, **key_counts}))


if __name__ == '__main__':
    main()
