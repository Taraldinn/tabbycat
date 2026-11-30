import hashlib
import logging
import mimetypes
import os
from concurrent.futures import ThreadPoolExecutor, as_completed

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


def _file_md5(path: str) -> str:
    h = hashlib.md5()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


class Command(BaseCommand):
    help = 'Fast parallel sync of compiled STATIC_ROOT files to Cloudflare R2 / S3 (skips unchanged ETags).'

    def add_arguments(self, parser):
        parser.add_argument('--workers', type=int, default=16, help='Parallel upload workers (default: 16).')
        parser.add_argument('--force', action='store_true', help='Re-upload all files even if ETag matches.')
        parser.add_argument('--dry-run', action='store_true', help='List files that would be uploaded without uploading.')

    def handle(self, *args, **options):
        for noisy in ('boto3', 'botocore', 's3transfer', 'urllib3'):
            logging.getLogger(noisy).setLevel(logging.WARNING)

        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:
            raise CommandError('boto3 is required to sync static files to R2/S3.') from exc

        bucket = getattr(settings, 'AWS_STORAGE_BUCKET_NAME', '') or ''
        access_key = getattr(settings, 'AWS_ACCESS_KEY_ID', '') or ''
        secret_key = getattr(settings, 'AWS_SECRET_ACCESS_KEY', '') or ''
        if not (bucket and access_key and secret_key):
            raise CommandError('R2/S3 storage is not configured (missing bucket or credentials).')

        static_root = getattr(settings, 'STATIC_ROOT', None)
        if not static_root or not os.path.isdir(static_root):
            raise CommandError(f'STATIC_ROOT directory does not exist: {static_root!r}')

        static_location = (os.environ.get('R2_STATIC_LOCATION', 'static') or 'static').strip('/') or 'static'
        prefix = f'{static_location}/'

        workers = max(1, options['workers'])
        client_kwargs = {
            'service_name': 's3',
            'aws_access_key_id': access_key,
            'aws_secret_access_key': secret_key,
            'region_name': getattr(settings, 'AWS_S3_REGION_NAME', 'auto'),
            'config': Config(
                signature_version='s3v4',
                s3={'addressing_style': getattr(settings, 'AWS_S3_ADDRESSING_STYLE', 'path')},
                max_pool_connections=max(workers + 4, 20),
            ),
        }
        endpoint_url = getattr(settings, 'AWS_S3_ENDPOINT_URL', '')
        if endpoint_url:
            client_kwargs['endpoint_url'] = endpoint_url

        client = boto3.client(**client_kwargs)

        # Fetch existing R2 object ETags in bulk using ListObjectsV2
        existing_etags = {}
        if not options['force']:
            paginator = client.get_paginator('list_objects_v2')
            for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
                for obj in page.get('Contents', []):
                    existing_etags[obj['Key']] = (obj.get('ETag') or '').strip('"')

        to_upload = []
        skipped = 0
        for dirpath, dirnames, filenames in os.walk(static_root):
            dirnames.sort()
            for fn in sorted(filenames):
                full_path = os.path.join(dirpath, fn)
                rel_path = os.path.relpath(full_path, static_root).replace(os.sep, '/')
                key = f'{prefix}{rel_path}'
                if not options['force'] and key in existing_etags:
                    if _file_md5(full_path) == existing_etags[key]:
                        skipped += 1
                        continue
                to_upload.append((full_path, key))

        self.stdout.write(
            f'Found {len(to_upload) + skipped} static file(s): {skipped} unchanged, {len(to_upload)} to upload.'
        )
        if options['dry_run'] or not to_upload:
            return

        def _upload_one(item):
            full_path, key = item
            content_type, _ = mimetypes.guess_type(full_path)
            extra = {
                'CacheControl': 'max-age=31536000, public, immutable',
                'ContentType': content_type or 'application/octet-stream',
            }
            with open(full_path, 'rb') as f:
                client.put_object(Bucket=bucket, Key=key, Body=f, **extra)
            return key

        uploaded = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_upload_one, item) for item in to_upload]
            for fut in as_completed(futures):
                fut.result()
                uploaded += 1
                if uploaded % 200 == 0 or uploaded == len(to_upload):
                    self.stdout.write(f'  Uploaded {uploaded}/{len(to_upload)}...')

        self.stdout.write(self.style.SUCCESS(f'Synced {uploaded} file(s) to s3://{bucket}/{prefix} ({skipped} skipped).'))
