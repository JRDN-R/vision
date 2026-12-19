"""Run under the signed-in Windows user on the Vortex processor, never SYSTEM."""
from __future__ import annotations

import ctypes
import getpass
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import time

from vortex_browser import login, resolve
from vortex_meta import PROVIDERS, media_url, meta_post

ROOT = Path(__file__).resolve().parent
STOP = ROOT / 'stop.request'


def exchange(op, token, **fields):
    # No system proxy, redirects, cookies or remote broker. Only this fixed PC.
    conn = http.client.HTTPConnection('127.0.0.1', 8765, timeout=6)
    try:
        conn.request('POST', '/api/vortex/profile-agent',
                     json.dumps(dict(op=op, token=token, **fields)), {'Content-Type': 'application/json'})
        response = conn.getresponse()
        if response.status == 403:
            raise PermissionError('Disconnected')
        if response.status != 200:
            raise ConnectionError('Update Vision PC and check the processor.')
        return json.loads(response.read(16384))
    finally:
        conn.close()


def protect(data, decrypt=False):
    """DPAPI current-user scope for the browser-polling secret only."""
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.c_void_p)]
    buf = ctypes.create_string_buffer(data)
    source, result = Blob(len(data), ctypes.addressof(buf)), Blob()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError('Windows could not access this connection.')
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


def location(provider):
    if provider not in PROVIDERS:
        raise ValueError('Unknown provider')
    return ROOT / (provider + '.dpapi')


def read_pair(provider):
    data = json.loads(protect(location(provider).read_bytes(), True))
    if not re.fullmatch('[0-9a-f]{32}', data['folder']):
        raise ValueError('Invalid profile')
    return ROOT / data['folder'], data['secret']


def forget(provider):
    path = location(provider)
    if path.exists():
        profile, secret = read_pair(provider)
        try:
            exchange('disconnect', secret)
        except PermissionError:
            pass  # Already revoked in Vortex.
        except (OSError, ValueError, http.client.HTTPException):
            print('The processor is offline. Also disconnect this provider in Vortex.')
        if profile.exists():
            shutil.rmtree(profile)
        path.unlink()


def pair():
    code = getpass.getpass('Enter the one-time code from your Vortex account: ').strip()
    info = exchange('check', code)
    provider = info['provider']
    file = location(provider)
    print('Connect', provider.capitalize(), 'to Vortex account', ascii(info['account']))
    print('That account can request videos through this dedicated browser while it runs.')
    if file.exists():
        print('This replaces the previous connection for this provider on this Windows account.')
    if input('Only continue for your own Vortex account. Type YES to proceed: ').strip() != 'YES':
        return False
    profile = ROOT / secrets.token_hex(16)
    temp = file.with_suffix('.tmp')
    secret = None
    try:
        login(profile, provider)
        secret = exchange('connect', code)['secret']
        protected = protect(json.dumps({'secret':secret, 'folder':profile.name}).encode('ascii'))
        temp.write_bytes(protected)
        if file.exists():
            forget(provider)
        temp.replace(file)
    except BaseException:
        # Don't leave an apparently connected account if saving the new
        # browser failed after redemption.
        if secret:
            try:
                exchange('disconnect', secret)
            except (OSError, ValueError, http.client.HTTPException):
                print('Disconnect this provider from Saved browsers before retrying.')
        temp.unlink(missing_ok=True)
        shutil.rmtree(profile, ignore_errors=True)
        raise
    print(provider.capitalize(), 'paired. Return to Vortex and paste a post link.')
    return True


def work(provider, profile, secret):
    task = exchange('poll', secret)
    if not task:
        return
    post = task.get('post')
    if task.get('provider') != provider or not post or meta_post(post) != (provider, post):
        return
    try:
        result = {'url': media_url(resolve(profile, provider, post))}
    except Exception as exc:
        result = {'error': 'login' if str(exc) == 'login' else 'unavailable'}
    exchange('result', secret, task=task['task'], **result)


def serve():
    import msvcrt
    with (ROOT / 'agent.lock').open('a+b') as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        pairs = {p: read_pair(p) for p in PROVIDERS if location(p).is_file()}
        while pairs and not STOP.exists():
            for provider, (profile, secret) in list(pairs.items()):
                if STOP.exists():
                    return
                try:
                    work(provider, profile, secret)
                except PermissionError:
                    del pairs[provider]
                except (ValueError, OSError, http.client.HTTPException):
                    pass  # Connection lost or server restarted. Retry without logging secrets.
            time.sleep(2)


def main():
    if os.name != 'nt' or ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError('Use an ordinary Windows session.')
    action = sys.argv[1]
    if action == 'pair':
        return 0 if pair() else 1
    if action == 'serve':
        serve()
    elif action == 'forget':
        provider = input('Delete the dedicated browser for facebook or instagram? ').strip().lower()
        if provider not in PROVIDERS or input('Type REMOVE to delete this profile: ') != 'REMOVE':
            return 1
        forget(provider)
    else:
        return 1
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception:
        if sys.stderr:
            print('Check that Vision PC is updated and running, Edge is installed, and the code is current. '
                  'Complete sign-in directly in Edge before pressing Enter.', file=sys.stderr)
        sys.exit(1)
