import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import time

from django.conf import settings
from django.utils import timezone

RUNTIME_TUNNEL_FILENAME = '.runtime_tunnel.json'
RUNTIME_TUNNEL_LOG = '.runtime_tunnel.log'

_URL_PATTERN = re.compile(
    r'https://[a-zA-Z0-9.-]+\.(?:trycloudflare\.com|lhr\.life|localhost\.run)\b'
)


def _state_path() -> Path:
    return Path(settings.BASE_DIR) / RUNTIME_TUNNEL_FILENAME


def _log_path() -> Path:
    return Path(settings.BASE_DIR) / RUNTIME_TUNNEL_LOG


def _is_pid_running(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == 'nt':
        try:
            res = subprocess.run(
                ['tasklist', '/FI', f'PID eq {pid}', '/NH'],
                capture_output=True,
                text=True,
                timeout=3,
            )
            return str(pid) in (res.stdout or '')
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def find_tunnel_provider() -> tuple[str | None, str | None]:
    """Return ('cloudflared'|'ssh', executable_path) for zero-account HTTPS tunneling."""
    base_dir = Path(settings.BASE_DIR)
    local_cf_names = ('cloudflared.exe', 'cloudflared') if os.name == 'nt' else ('cloudflared',)
    for name in local_cf_names:
        candidate = base_dir / '.tools' / name
        if candidate.is_file():
            return 'cloudflared', str(candidate)

    cf_path = shutil.which('cloudflared')
    if cf_path:
        return 'cloudflared', cf_path

    ssh_path = shutil.which('ssh')
    if ssh_path:
        return 'ssh', ssh_path

    return None, None


def get_active_tunnel() -> dict:
    """Return the active tunnel metadata if running, cleaning up stale state files."""
    env_url = os.environ.get('SHARE_PUBLIC_URL', '').strip().rstrip('/')
    if env_url:
        return {
            'active': True,
            'url': env_url,
            'provider': 'env',
            'port': None,
            'pid': None,
            'started_at': None,
        }

    path = _state_path()
    if not path.is_file():
        return {'active': False, 'url': '', 'provider': '', 'port': None, 'pid': None, 'started_at': None}

    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        path.unlink(missing_ok=True)
        return {'active': False, 'url': '', 'provider': '', 'port': None, 'pid': None, 'started_at': None}

    pid = data.get('pid')
    url = (data.get('url') or '').strip().rstrip('/')
    if not url or not _is_pid_running(pid):
        path.unlink(missing_ok=True)
        return {'active': False, 'url': '', 'provider': '', 'port': None, 'pid': None, 'started_at': None}

    return {
        'active': True,
        'url': url,
        'provider': data.get('provider', ''),
        'port': data.get('port'),
        'pid': pid,
        'started_at': data.get('started_at'),
    }


def _terminate_pid(pid: int | None):
    if not pid or pid <= 0:
        return
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True)
        return
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and _is_pid_running(pid):
        time.sleep(0.1)
    if _is_pid_running(pid):
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def stop_tunnel() -> bool:
    """Stop any running share tunnel and remove its runtime state file."""
    path = _state_path()
    stopped = False
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            pid = data.get('pid')
            if pid:
                _terminate_pid(pid)
                stopped = True
        except Exception:
            pass
        path.unlink(missing_ok=True)
    return stopped


def start_tunnel(port: int = 8000, timeout: float = 20.0, preferred_provider: str | None = None) -> dict:
    """
    Start a zero-deploy public HTTPS tunnel pointing to http://127.0.0.1:<port>.
    Supports Cloudflare Quick Tunnel (cloudflared) and OpenSSH localhost.run.
    """
    stop_tunnel()

    provider, exe = find_tunnel_provider()
    if preferred_provider == 'ssh':
        ssh_exe = shutil.which('ssh')
        if ssh_exe:
            provider, exe = 'ssh', ssh_exe

    if not provider or not exe:
        return {
            'ok': False,
            'url': '',
            'provider': '',
            'message': 'No tunnel tool found. Install cloudflared or OpenSSH client (ssh) to generate a live HTTPS link.',
        }

    if provider == 'cloudflared':
        cmd = [exe, 'tunnel', '--url', f'http://127.0.0.1:{port}', '--no-autoupdate']
    else:
        null_hosts = 'NUL' if os.name == 'nt' else '/dev/null'
        cmd = [
            exe,
            '-T',
            '-o', 'StrictHostKeyChecking=no',
            '-o', f'UserKnownHostsFile={null_hosts}',
            '-o', 'BatchMode=yes',
            '-o', 'ServerAliveInterval=30',
            '-o', 'ExitOnForwardFailure=yes',
            '-R', f'80:127.0.0.1:{port}',
            'nokey@localhost.run',
        ]

    log_file = _log_path()
    log_file.write_text('', encoding='utf-8')
    log_handle = log_file.open('w', encoding='utf-8', buffering=1)

    popen_kwargs = {
        'stdin': subprocess.DEVNULL,
        'stdout': log_handle,
        'stderr': subprocess.STDOUT,
    }
    if os.name == 'nt':
        popen_kwargs['creationflags'] = getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    else:
        popen_kwargs['start_new_session'] = True

    try:
        proc = subprocess.Popen(cmd, **popen_kwargs)
    except Exception as exc:
        log_handle.close()
        return {
            'ok': False,
            'url': '',
            'provider': provider,
            'message': f'Could not start {provider} tunnel: {exc}',
        }
    finally:
        # Subprocess inherits the open file descriptor; parent can close its handle.
        try:
            log_handle.close()
        except Exception:
            pass

    deadline = time.monotonic() + timeout
    found_url = ''
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        try:
            content = log_file.read_text(encoding='utf-8', errors='replace')
            matches = _URL_PATTERN.findall(content)
            # Filter out known docs/admin links if any
            for candidate in matches:
                if 'admin.localhost.run' not in candidate:
                    found_url = candidate.rstrip('/')
                    break
            if found_url:
                break
        except OSError:
            pass
        time.sleep(0.3)

    if not found_url:
        _terminate_pid(proc.pid)
        tail = ''
        try:
            tail = log_file.read_text(encoding='utf-8', errors='replace').strip().splitlines()[-1]
        except Exception:
            pass
        hint = f' ({tail})' if tail else ''
        return {
            'ok': False,
            'url': '',
            'provider': provider,
            'message': f'Could not obtain an HTTPS link from {provider}. Check your internet connection and try again.{hint}',
        }

    state = {
        'url': found_url,
        'provider': provider,
        'port': port,
        'pid': proc.pid,
        'started_at': timezone.now().isoformat(),
    }
    _state_path().write_text(json.dumps(state, indent=2), encoding='utf-8')
    return {
        'ok': True,
        'url': found_url,
        'provider': provider,
        'pid': proc.pid,
        'message': f'Live HTTPS share link ready via {provider}: {found_url}',
    }
