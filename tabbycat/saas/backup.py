import gzip
import logging
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from django.conf import settings

logger = logging.getLogger(__name__)

_SAFE_FILENAME_RE = re.compile(r'^[A-Za-z0-9._-]+\.sql\.gz$')


def is_s3_backup_enabled() -> bool:
    return bool(
        getattr(settings, 'AWS_STORAGE_BUCKET_NAME', '')
        and getattr(settings, 'AWS_ACCESS_KEY_ID', '')
        and getattr(settings, 'AWS_SECRET_ACCESS_KEY', '')
    )


def get_backup_prefix() -> str:
    return (os.environ.get('DB_BACKUP_PREFIX', 'backups/db') or 'backups/db').strip('/')


def get_retention_days() -> int:
    try:
        return max(1, int(os.environ.get('DB_BACKUP_RETENTION_DAYS', '14')))
    except ValueError:
        return 14


def get_local_backup_dir() -> Path:
    base = Path(getattr(settings, 'BASE_DIR', '.'))
    backup_dir = base / 'backups' / 'db'
    backup_dir.mkdir(parents=True, exist_ok=True)
    return backup_dir


def _build_s3_client():
    import boto3
    from botocore.config import Config

    addressing_style = getattr(settings, 'AWS_S3_ADDRESSING_STYLE', 'path')
    config = Config(
        signature_version=getattr(settings, 'AWS_S3_SIGNATURE_VERSION', 's3v4'),
        s3={'addressing_style': addressing_style},
    )
    kwargs: Dict[str, Any] = {
        'aws_access_key_id': settings.AWS_ACCESS_KEY_ID,
        'aws_secret_access_key': settings.AWS_SECRET_ACCESS_KEY,
        'region_name': getattr(settings, 'AWS_S3_REGION_NAME', 'auto'),
        'config': config,
    }
    endpoint_url = getattr(settings, 'AWS_S3_ENDPOINT_URL', '')
    if endpoint_url:
        kwargs['endpoint_url'] = endpoint_url
    return boto3.client('s3', **kwargs)


def _run_pg_dump(dest_gz_path: Path, schema_name: Optional[str] = None) -> None:
    db = settings.DATABASES['default']
    engine = db.get('ENGINE', '')
    if 'postgresql' not in engine:
        raise RuntimeError(f"pg_dump requires PostgreSQL (current engine: {engine}).")

    pg_dump_bin = shutil.which('pg_dump')
    if not pg_dump_bin:
        raise RuntimeError("pg_dump binary not found in PATH. Install postgresql-client.")

    cmd = [
        pg_dump_bin,
        '--no-owner',
        '--no-acl',
        '--clean',
        '--if-exists',
    ]
    if schema_name:
        cmd.extend(['--schema', schema_name])
    if db.get('HOST'):
        cmd.extend(['-h', str(db['HOST'])])
    if db.get('PORT'):
        cmd.extend(['-p', str(db['PORT'])])
    if db.get('USER'):
        cmd.extend(['-U', str(db['USER'])])
    cmd.append(str(db['NAME']))

    env = os.environ.copy()
    if db.get('PASSWORD'):
        env['PGPASSWORD'] = str(db['PASSWORD'])

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    assert proc.stdout is not None and proc.stderr is not None
    try:
        with gzip.open(dest_gz_path, 'wb', compresslevel=6) as gz_out:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                gz_out.write(chunk)
        stderr_data = proc.stderr.read().decode('utf-8', errors='replace').strip()
        returncode = proc.wait()
        if returncode != 0:
            raise RuntimeError(f"pg_dump failed (exit {returncode}): {stderr_data}")
    except Exception:
        proc.kill()
        proc.wait()
        if dest_gz_path.exists():
            dest_gz_path.unlink(missing_ok=True)
        raise


def _prune_s3_backups(client, bucket: str, prefix: str, retention_days: int) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    paginator = client.get_paginator('list_objects_v2')
    to_delete: List[Dict[str, str]] = []
    for page in paginator.paginate(Bucket=bucket, Prefix=f"{prefix}/"):
        for obj in page.get('Contents', []):
            key = obj.get('Key', '')
            last_modified = obj.get('LastModified')
            if key.endswith('.sql.gz') and last_modified and last_modified < cutoff:
                to_delete.append({'Key': key})
    deleted = 0
    for i in range(0, len(to_delete), 1000):
        batch = to_delete[i:i + 1000]
        client.delete_objects(Bucket=bucket, Delete={'Objects': batch})
        deleted += len(batch)
    return deleted


def _prune_local_backups(backup_dir: Path, retention_days: int) -> int:
    cutoff_ts = (datetime.now(timezone.utc) - timedelta(days=retention_days)).timestamp()
    deleted = 0
    for path in backup_dir.glob('*.sql.gz'):
        if path.stat().st_mtime < cutoff_ts:
            path.unlink(missing_ok=True)
            deleted += 1
    return deleted


def run_database_backup(
    schema_name: Optional[str] = None,
    retention_days: Optional[int] = None,
) -> Dict[str, Any]:
    """Dump PostgreSQL (full or single schema) as .sql.gz and store in R2/S3 or locally."""
    retention = retention_days if retention_days is not None else get_retention_days()
    scope = re.sub(r'[^a-zA-Z0-9_-]', '_', schema_name) if schema_name else 'full'
    timestamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    filename = f"tabbycat-{scope}-{timestamp}.sql.gz"

    if is_s3_backup_enabled():
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir) / filename
            _run_pg_dump(tmp_path, schema_name=schema_name)
            size_bytes = tmp_path.stat().st_size
            prefix = get_backup_prefix()
            object_key = f"{prefix}/{filename}"
            client = _build_s3_client()
            bucket = settings.AWS_STORAGE_BUCKET_NAME
            client.upload_file(
                str(tmp_path),
                bucket,
                object_key,
                ExtraArgs={'ContentType': 'application/gzip'},
            )
            pruned = _prune_s3_backups(client, bucket, prefix, retention)
        return {
            'filename': filename,
            'location': f"s3://{bucket}/{object_key}",
            'storage': 'r2',
            'size_bytes': size_bytes,
            'size_mb': round(size_bytes / (1024 * 1024), 2),
            'pruned': pruned,
        }

    backup_dir = get_local_backup_dir()
    dest_path = backup_dir / filename
    _run_pg_dump(dest_path, schema_name=schema_name)
    size_bytes = dest_path.stat().st_size
    pruned = _prune_local_backups(backup_dir, retention)
    return {
        'filename': filename,
        'location': str(dest_path),
        'storage': 'local',
        'size_bytes': size_bytes,
        'size_mb': round(size_bytes / (1024 * 1024), 2),
        'pruned': pruned,
    }


def list_database_backups(limit: int = 25) -> List[Dict[str, Any]]:
    """Return recent .sql.gz backups sorted newest-first."""
    if is_s3_backup_enabled():
        client = _build_s3_client()
        bucket = settings.AWS_STORAGE_BUCKET_NAME
        prefix = get_backup_prefix()
        items: List[Dict[str, Any]] = []
        paginator = client.get_paginator('list_objects_v2')
        for page in paginator.paginate(Bucket=bucket, Prefix=f"{prefix}/"):
            for obj in page.get('Contents', []):
                key = obj.get('Key', '')
                if not key.endswith('.sql.gz'):
                    continue
                filename = key.rsplit('/', 1)[-1]
                size_bytes = int(obj.get('Size', 0))
                items.append({
                    'filename': filename,
                    'key': key,
                    'storage': 'r2',
                    'size_bytes': size_bytes,
                    'size_mb': round(size_bytes / (1024 * 1024), 2),
                    'created_at': obj.get('LastModified'),
                })
        items.sort(key=lambda x: x['created_at'] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        return items[:limit]

    backup_dir = get_local_backup_dir()
    items = []
    for path in backup_dir.glob('*.sql.gz'):
        stat = path.stat()
        items.append({
            'filename': path.name,
            'key': str(path),
            'storage': 'local',
            'size_bytes': stat.st_size,
            'size_mb': round(stat.st_size / (1024 * 1024), 2),
            'created_at': datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
        })
    items.sort(key=lambda x: x['created_at'], reverse=True)
    return items[:limit]


def get_backup_download(filename: str, expires_in: int = 300) -> Dict[str, Any]:
    """Return presigned R2/S3 URL or local Path for a validated backup filename."""
    if not _SAFE_FILENAME_RE.match(filename):
        raise ValueError("Invalid backup filename.")

    if is_s3_backup_enabled():
        client = _build_s3_client()
        bucket = settings.AWS_STORAGE_BUCKET_NAME
        key = f"{get_backup_prefix()}/{filename}"
        url = client.generate_presigned_url(
            'get_object',
            Params={
                'Bucket': bucket,
                'Key': key,
                'ResponseContentDisposition': f'attachment; filename="{filename}"',
            },
            ExpiresIn=expires_in,
        )
        return {'storage': 'r2', 'url': url}

    local_path = (get_local_backup_dir() / filename).resolve()
    if not local_path.is_file() or local_path.parent != get_local_backup_dir().resolve():
        raise FileNotFoundError(f"Backup '{filename}' not found.")
    return {'storage': 'local', 'path': local_path}
