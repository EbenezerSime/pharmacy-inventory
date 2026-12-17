from datetime import datetime, timezone as dt_timezone
import gzip
import hashlib
import hmac
import json
import os
import sqlite3
import tempfile
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings
from django.db import connection
from django.db.models import Max
from django.utils import timezone

from .models import Batch, Product, StockMovement, Supplier, SyncState, User


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode('utf-8'), hashlib.sha256).digest()


def _s3_signing_key(secret_key: str, date_stamp: str, region: str, service: str = 's3') -> bytes:
    k_date = _hmac_sha256(('AWS4' + secret_key).encode('utf-8'), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    return _hmac_sha256(k_service, 'aws4_request')


def get_cloud_backup_config(state: SyncState | None = None) -> dict:
    """Resolve cloud object storage settings from DB state with env var fallback."""
    state = state or SyncState.get_solo()
    endpoint = (state.s3_endpoint_url or os.environ.get('CLOUD_BACKUP_ENDPOINT', '')).strip().rstrip('/')
    bucket = (state.s3_bucket or os.environ.get('CLOUD_BACKUP_BUCKET', '')).strip().strip('/')
    region = (state.s3_region or os.environ.get('CLOUD_BACKUP_REGION', 'auto') or 'auto').strip()
    access_key = (state.s3_access_key or os.environ.get('CLOUD_BACKUP_ACCESS_KEY', '')).strip()
    secret_key = (state.s3_secret_key or os.environ.get('CLOUD_BACKUP_SECRET_KEY', '')).strip()
    prefix = (state.s3_prefix or os.environ.get('CLOUD_BACKUP_PREFIX', 'pharmacy-backups/')).strip().lstrip('/')
    if prefix and not prefix.endswith('/'):
        prefix += '/'

    configured = bool(endpoint and bucket and access_key and secret_key)
    return {
        'configured': configured,
        'endpoint': endpoint,
        'bucket': bucket,
        'region': region,
        'access_key': access_key,
        'secret_key': secret_key,
        'prefix': prefix,
    }


def compute_database_fingerprint() -> str:
    """Fast digest of database state to skip redundant cloud storage uploads."""
    parts = [
        str(User.objects.count()),
        str(User.objects.aggregate(m=Max('updated_at'))['m'] or ''),
        str(Supplier.objects.count()),
        str(Supplier.objects.aggregate(m=Max('updated_at'))['m'] or ''),
        str(Product.objects.count()),
        str(Product.objects.aggregate(m=Max('updated_at'))['m'] or ''),
        str(Batch.objects.count()),
        str(Batch.objects.aggregate(m=Max('updated_at'))['m'] or ''),
        str(StockMovement.objects.count()),
        str(StockMovement.objects.aggregate(m=Max('created_at'))['m'] or ''),
    ]
    return hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest()


def create_raw_backup_snapshot() -> tuple[bytes, str, str]:
    """
    Create a safe, consistent backup snapshot of the database.
    Uses sqlite3 online backup API for SQLite (WAL-safe) or JSON export for PostgreSQL.
    Returns (bytes, filename_ext, content_type).
    """
    db_cfg = settings.DATABASES['default']
    if db_cfg['ENGINE'].endswith('sqlite3'):
        db_path = str(db_cfg['NAME'])
        fd, tmp_path = tempfile.mkstemp(suffix='.sqlite3')
        os.close(fd)
        try:
            connection.ensure_connection()
            active_conn = connection.connection
            dst = sqlite3.connect(tmp_path)
            try:
                if db_path == ':memory:' or 'mode=memory' in db_path or active_conn.in_transaction:
                    dst.executescript('\n'.join(active_conn.iterdump()))
                    dst.commit()
                else:
                    src = sqlite3.connect(db_path, timeout=20.0)
                    try:
                        src.backup(dst)
                    finally:
                        src.close()
            finally:
                dst.close()
            with open(tmp_path, 'rb') as fh:
                data = fh.read()
            return data, 'sqlite3', 'application/x-sqlite3'
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

    from .sync import export_changes

    payload = json.dumps(export_changes(), indent=2).encode('utf-8')
    return payload, 'json', 'application/json'


def create_compressed_backup_snapshot() -> tuple[bytes, str, str]:
    raw_bytes, ext, _ = create_raw_backup_snapshot()
    gz_bytes = gzip.compress(raw_bytes, compresslevel=6)
    return gz_bytes, f'{ext}.gz', 'application/gzip'


def s3_put_object(
    *,
    endpoint: str,
    bucket: str,
    region: str,
    access_key: str,
    secret_key: str,
    object_key: str,
    data: bytes,
    content_type: str = 'application/gzip',
    timeout: int = 30,
) -> tuple[int, str]:
    """Upload bytes to an S3-compatible bucket using AWS Signature V4 (stdlib only)."""
    parsed = urllib.parse.urlparse(endpoint)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ValueError('Cloud endpoint URL must start with https:// or http://')

    base_path = parsed.path.rstrip('/')
    encoded_bucket = urllib.parse.quote(bucket, safe='')
    encoded_key = '/'.join(urllib.parse.quote(seg, safe='-_.~') for seg in object_key.lstrip('/').split('/'))
    canonical_uri = f'{base_path}/{encoded_bucket}/{encoded_key}'
    if not canonical_uri.startswith('/'):
        canonical_uri = '/' + canonical_uri

    now_utc = datetime.now(dt_timezone.utc)
    amz_date = now_utc.strftime('%Y%m%dT%H%M%SZ')
    date_stamp = now_utc.strftime('%Y%m%d')
    payload_hash = hashlib.sha256(data).hexdigest()

    host_header = parsed.netloc
    canonical_headers = (
        f'content-type:{content_type}\n'
        f'host:{host_header}\n'
        f'x-amz-content-sha256:{payload_hash}\n'
        f'x-amz-date:{amz_date}\n'
    )
    signed_headers = 'content-type;host;x-amz-content-sha256;x-amz-date'
    canonical_request = (
        f'PUT\n{canonical_uri}\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}'
    )

    credential_scope = f'{date_stamp}/{region}/s3/aws4_request'
    string_to_sign = (
        'AWS4-HMAC-SHA256\n'
        f'{amz_date}\n'
        f'{credential_scope}\n'
        f'{hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()}'
    )
    signing_key = _s3_signing_key(secret_key, date_stamp, region, 's3')
    signature = hmac.new(signing_key, string_to_sign.encode('utf-8'), hashlib.sha256).hexdigest()
    auth_header = (
        f'AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, '
        f'SignedHeaders={signed_headers}, Signature={signature}'
    )

    target_url = f'{parsed.scheme}://{parsed.netloc}{canonical_uri}'
    headers = {
        'Content-Type': content_type,
        'Content-Length': str(len(data)),
        'x-amz-content-sha256': payload_hash,
        'x-amz-date': amz_date,
        'Authorization': auth_header,
    }
    req = urllib.request.Request(target_url, data=data, headers=headers, method='PUT')
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, target_url


def upload_backup_to_cloud_storage(*, force: bool = False, timeout: int = 30) -> dict:
    """Safely snapshot and upload database backup to S3-compatible cloud storage."""
    state = SyncState.get_solo()
    cfg = get_cloud_backup_config(state)
    if not cfg['configured']:
        return {
            'ok': False,
            'configured': False,
            'status': SyncState.Status.IDLE,
            'message': 'Cloud object storage is not configured.',
        }

    fingerprint = compute_database_fingerprint()
    if not force and state.last_backup_fingerprint == fingerprint and state.last_cloud_backup_status == SyncState.Status.OK:
        return {
            'ok': True,
            'configured': True,
            'skipped': True,
            'status': SyncState.Status.OK,
            'message': 'No database changes since last cloud backup.',
        }

    try:
        gz_bytes, ext, content_type = create_compressed_backup_snapshot()
        node_slug = (getattr(settings, 'SYNC_NODE_NAME', 'pharmacy') or 'pharmacy').replace(' ', '-').lower()
        stamp = timezone.now().strftime('%Y%m%d-%H%M%SZ')
        object_key = f"{cfg['prefix']}pharmacy-{node_slug}-{stamp}.{ext}"

        status_code, _ = s3_put_object(
            endpoint=cfg['endpoint'],
            bucket=cfg['bucket'],
            region=cfg['region'],
            access_key=cfg['access_key'],
            secret_key=cfg['secret_key'],
            object_key=object_key,
            data=gz_bytes,
            content_type=content_type,
            timeout=timeout,
        )

        size_kb = max(1, round(len(gz_bytes) / 1024))
        now = timezone.now()
        msg = f'Uploaded {object_key} ({size_kb} KB, HTTP {status_code}).'
        state.last_cloud_backup_at = now
        state.last_cloud_backup_status = SyncState.Status.OK
        state.last_cloud_backup_summary = msg
        state.last_cloud_backup_key = object_key
        state.last_backup_fingerprint = fingerprint
        state.save()
        return {
            'ok': True,
            'configured': True,
            'skipped': False,
            'status': SyncState.Status.OK,
            'object_key': object_key,
            'size_bytes': len(gz_bytes),
            'message': msg,
        }
    except urllib.error.HTTPError as exc:
        body = ''
        try:
            body = exc.read(200).decode('utf-8', errors='ignore').strip()
        except Exception:
            pass
        msg = f'Cloud storage rejected backup (HTTP {exc.code}){": " + body if body else "."}'
        state.last_cloud_backup_at = timezone.now()
        state.last_cloud_backup_status = SyncState.Status.ERROR
        state.last_cloud_backup_summary = msg
        state.save()
        return {'ok': False, 'configured': True, 'status': SyncState.Status.ERROR, 'message': msg}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        msg = f'Offline / cloud storage unreachable: {exc}'
        state.last_cloud_backup_at = timezone.now()
        state.last_cloud_backup_status = SyncState.Status.OFFLINE
        state.last_cloud_backup_summary = msg
        state.save()
        return {'ok': False, 'configured': True, 'status': SyncState.Status.OFFLINE, 'message': msg}


def run_auto_backup_cycle(*, force: bool = False) -> dict:
    """Run configured automatic remote server sync and/or cloud storage backup."""
    from .sync import sync_with_remote

    state = SyncState.get_solo()
    if not force and not state.auto_backup_enabled:
        return {'skipped': True, 'reason': 'Auto-backup disabled'}

    results = {}
    remote_url = (getattr(settings, 'SYNC_REMOTE_URL', '') or state.remote_url or '').strip()
    api_token = (getattr(settings, 'SYNC_API_TOKEN', '') or state.api_token or '').strip()
    if remote_url and api_token:
        results['server_sync'] = sync_with_remote(remote_url=remote_url, token=api_token)

    cfg = get_cloud_backup_config(state)
    if cfg['configured']:
        interval_mins = max(1, int(state.backup_interval_minutes or 15))
        due = force or state.last_cloud_backup_at is None
        if not due and state.last_cloud_backup_at is not None:
            elapsed_secs = (timezone.now() - state.last_cloud_backup_at).total_seconds()
            due = elapsed_secs >= interval_mins * 60
            # Retry sooner if previous attempt was offline
            if state.last_cloud_backup_status == SyncState.Status.OFFLINE and elapsed_secs >= 60:
                due = True
        if due:
            results['cloud_storage'] = upload_backup_to_cloud_storage(force=force)

    return results
