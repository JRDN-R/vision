"""Bounded multi-engine extraction inside ONE durable, account-owned job.

Every eligible method gets a slot, including fallbacks queued behind slow ones.
Downloads keep alternative candidates until a fully verified artifact succeeds.
"""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

import psutil

from vortex_adapters import ADAPTERS

PUBLIC_ERROR = 'Vortex could not retrieve this media with the available methods. Please try again.'
BROWSER_FAILURES = {
    'instagram_playwright': 'Playwright is missing or damaged. Update Vortex tools.',
    'instagram_driver': 'The Playwright driver failed to start. Check the Vortex tools installation.',
    'instagram_profile': 'The isolated browser profile or cache is not writable.',
    'instagram_executable': 'Install Chrome or Edge for all users on the PC.',
    'instagram_permission': 'Windows denied access to the browser executable.',
    'instagram_launch_timeout': 'The browser launch timed out.',
    'instagram_edge_exit': 'Edge exited with code 1002. Check the system-wide Chrome installation.',
    'instagram_browser': 'The browser exited or could not launch under the processor account.',
    'instagram_relay': 'The protected network relay failed its startup check.',
    'instagram_render': 'The browser could not render the page.',
}
PUBLIC_FAILURE_MESSAGES = {
    'verification_required': 'The media website requires verification from this server before downloading. Use an original file or another source.',
    'drm': 'A selected media stream is DRM-protected and could not be downloaded. Use an unprotected original file or another source.',
    'conversion_failed': 'The server downloaded the media but FFmpeg could not convert it to the requested format.',
    **{code: 'The server could not start its Instagram browser. ' + detail for code, detail in BROWSER_FAILURES.items()},
    'instagram_no_player': 'Instagram did not offer one complete video on the server. Open the post to check playback or use a fresh MP4 link.',
    'access_denied': 'The media website denied this server access to the download. Use an original file or another source.',
    'authentication': 'The media website requires sign-in for this request. Vortex downloads public media without source-account cookies.',
    'rate_limited': 'The media website is limiting requests. Wait a few minutes before trying again.',
    'spotify_link': 'Spotify supports individual public tracks. Paste a track link instead of an album, playlist or episode.',
    'spotify_configuration': 'Spotify text search needs server API credentials. Paste a public Spotify track link instead.',
    'spotify_metadata': 'Spotify could not return this track\'s public details. Check that the track opens, then retry.',
    'spotify_match': 'No downloadable YouTube or YouTube Music match was found for this Spotify track. Try a direct link to the song.',
    'missing_dependency': 'A required media tool is missing on FUPCJ Server. Update Vision PC and its Vortex tools, then retry.',
}
MAX_ENGINES = 12
MAX_INSPECTIONS = 3
MAX_DOWNLOADS = 2
MAX_MEMORY = 2 * 1024**3
MAX_EVENTS = 1024 * 1024
WORKER = Path(__file__).with_name('vortex_worker.py')
CATEGORIES = {'unavailable', 'timeout', 'resource_limit', 'invalid_media', 'identity_mismatch', 'cancelled', 'complete',
              'authentication', 'rate_limited', 'network', 'unsupported', 'missing_dependency', 'not_configured', 'duration_limit',
              'file_size_limit', 'memory_limit', 'disk_limit', 'event_limit', 'drm', 'access_denied', 'verification_required'}
CATEGORIES.update(PUBLIC_FAILURE_MESSAGES)
SUPERVISOR_FAILURES = {'timeout', 'resource_limit', 'memory_limit', 'disk_limit', 'event_limit'}


def diagnostic(engine, category, started, stage='setup'):
    from vortex_worker import emit
    emit(diagnostic=dict(engine=engine, category=category if category in CATEGORIES else 'unavailable', stage=stage,
                         elapsedMs=round((time.monotonic() - started) * 1000)))


def public_result(result):
    fields = {'title', 'url', 'source', 'thumbnail', 'mediaType', 'width', 'height', 'fps', 'vcodec',
              'acodec', 'abr', 'asr', 'audioChannels', 'duration', 'ext', 'quality', 'itemCount', 'note', 'sourceUrl', 'aspectRatio'}
    clean = dict(result)
    for key in ('media', 'results'):
        if key == 'media' and isinstance(clean.get(key), dict):
            clean[key] = {k: v for k, v in clean[key].items() if k in fields}
        elif key == 'results' and isinstance(clean.get(key), list):
            clean[key] = [{k: v for k, v in item.items() if k in fields} for item in clean[key] if isinstance(item, dict)]
    return {k: v for k, v in clean.items() if k in {'complete', 'media', 'results', 'filename', 'searchNextPage'}}


class Attempt:
    """A disposable process with isolated files and descendant cancellation."""
    def __init__(self, adapter, request, directory, kind):
        self.adapter, self.directory, self.kind = adapter, directory, kind
        self.browser_check = request.get('_browserCheck') is True
        self.started = time.monotonic()
        self.inspection_timeout = max(20, min(120, request.get('inspectionTimeout', 120)))
        self.download_timeout = max(1, min(40 * 60, request.get('downloadTimeout', 40 * 60)))
        self.result = None
        self.category = None
        self.finished = False
        self.children = {}
        self.guard = None
        self.progress_event = None
        self.event_offset = 0
        self.partial = ''
        directory.mkdir(mode=0o700)
        path = directory / 'request.json'
        specification = dict(request, directory=str(directory), kind=kind)
        specification['services'] = {adapter.name: (request.get('services') or {}).get(adapter.name)} if getattr(adapter, 'service', False) else {}
        path.write_text(json.dumps(specification), encoding='utf-8')
        self.events = directory / 'events.jsonl'
        env = dict(os.environ, XDG_CACHE_HOME=str(directory / 'cache'), APPDATA=str(directory / 'cache'),
                   LOCALAPPDATA=str(directory / 'cache'), OMP_NUM_THREADS='2', OPENBLAS_NUM_THREADS='2')
        if adapter.name == 'instagram-web':
            # Playwright creates a temporary browser profile. Keep it inside
            # the bounded job directory even on cancellation or forced exit.
            env.update(TMPDIR=str(directory), TMP=str(directory), TEMP=str(directory))
            # The startup check is spawned directly by the server. Apply the
            # same environment filtering as the normal supervisor.
            for key in list(env):
                if any(word in key.upper() for word in ('TOKEN', 'SECRET', 'PASSWORD', 'API_KEY', 'CREDENTIAL', 'PROXY')):
                    env.pop(key)
        if adapter.name != 'spotdl':
            for key in list(env):
                if key.startswith('VORTEX_SPOTIFY_'):
                    env.pop(key)
        flags = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
        with self.events.open('wb') as output:
            self.process = subprocess.Popen([sys.executable, str(WORKER), '--request', str(path), '--adapter', adapter.name],
                                            cwd=directory, env=env, stdin=subprocess.DEVNULL,
                                            stdout=output, stderr=subprocess.DEVNULL, **flags)
        try:
            from uploaded_media import WindowsJob
            self.guard = WindowsJob(self.process)
        except Exception:
            self.cancel()
            raise

    def poll(self):
        if self.finished:
            return True
        if self.events.stat().st_size > MAX_EVENTS:
            self.category = 'event_limit'
            self.cancel()
        try:
            parent = psutil.Process(self.process.pid)
            for child in parent.children(recursive=True):
                self.children[child.pid] = child
            rss = sum(p.memory_info().rss for p in [parent, *self.children.values()] if p.is_running())
            if rss > MAX_MEMORY:
                self.category = 'memory_limit'
                self.cancel()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
        if time.monotonic() - self.started > (self.inspection_timeout if self.kind == 'inspect' else self.download_timeout):
            self.category = 'timeout'
            self.cancel()
        with self.events.open('r', encoding='utf-8', errors='replace') as source:
            source.seek(self.event_offset)
            self.partial += source.read(MAX_EVENTS + 1)
            self.event_offset = 0
            self.event_offset = source.tell()
        lines = self.partial.split('\n')
        self.partial = lines.pop()
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get('phase') in ('Downloading media', 'Converting to MP4', 'Converting to MOV', 'Converting to M4A', 'Converting to MP3', 'Converting to WAV', 'Verifying complete media') or str(event.get('phase', '')).startswith('Downloading gallery file '):
                self.progress_event = {'phase': event['phase'], 'progress': event.get('progress')}
            if event.get('category') in CATEGORIES and self.category not in SUPERVISOR_FAILURES:
                self.category = event['category']
        if self.process.poll() is None:
            return False
        self.finished = True
        if self.process.returncode == 0 and self.category not in SUPERVISOR_FAILURES:
            for line in self.events.read_text(encoding='utf-8', errors='replace').splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict) and event.get('complete') is True:
                    self.result = event
        self.category = self.category or ('complete' if self.result else 'unavailable')
        if not self.browser_check:
            diagnostic(self.adapter.name, self.category, self.started, self.kind)
        return True

    def cancel(self):
        try:
            parent = psutil.Process(self.process.pid)
            self.children.update({p.pid: p for p in parent.children(recursive=True)})
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
        for child in reversed(list(self.children.values())):
            try:
                child.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=5)
        if self.guard:
            self.guard.close()
            self.guard = None
        psutil.wait_procs(list(self.children.values()), timeout=2)


def quality_rank(result, request):
    from vortex_worker import number
    if request.get('downloadMode') == 'audio' or (result.get('media') or {}).get('mediaType') in ('audio', 'image', 'gallery'):
        return 0
    if request.get('quality') != 'max':
        # Small/Balanced are upper bounds, verified on the completed file.
        # A slower high-resolution HLS candidate must not block a fitting,
        # complete progressive fallback at a lower resolution.
        return 0
    height = number((result.get('media') or {}).get('height')) or 0
    cap = {'small': 480, 'balanced': 1080}.get(request.get('quality'))
    return min(height, cap) if cap else height


def race(request, *, adapters=None, attempt_factory=Attempt):
    from vortex_worker import DEFAULT_MAX_DURATION, DurationLimitError, WorkerError, emit
    directory = Path(request['directory']).resolve()
    selected = []
    browser_missing = False
    # One missing/broken dependency must not prevent checking later engines.
    # These redacted reasons are logged internally, never shown as retry UI.
    for adapter in ADAPTERS if adapters is None else adapters:
        try:
            if not adapter.compatible(request['input']):
                continue
            if not adapter.configured(request):
                if adapter.name == 'instagram-web':
                    browser_missing = True
                    diagnostic(adapter.name, 'instagram_playwright', time.monotonic())
                    continue
                diagnostic(adapter.name, 'not_configured' if getattr(adapter, 'service', False) else 'missing_dependency', time.monotonic())
                continue
            selected.append(adapter)
        except Exception:
            diagnostic(adapter.name, 'unavailable', time.monotonic())
    if not selected and browser_missing:
        raise WorkerError(PUBLIC_FAILURE_MESSAGES['instagram_playwright'], category='instagram_playwright')
    if not selected or len(selected) > MAX_ENGINES:
        raise WorkerError(PUBLIC_ERROR)
    race_dir = directory / 'race'
    race_dir.mkdir(mode=0o700)
    attempts, candidates = [], []
    started = time.monotonic()
    # Reserve time for EVERY inspection wave inside the HTTP worker's 180s
    # deadline. More recipes do not mean more simultaneous processes or no
    # chance for the last fallback to start.
    fallback = next((a for a in selected if getattr(a, 'fallback', False)), None)
    if fallback:
        selected.remove(fallback)
    # A browser starts only after all ordinary methods fail. Reserve one
    # final slot inside the same job deadline, including on inspection.
    inspection_timeout = min(120, (95 if fallback else 150) / max(1, math.ceil(len(selected) / MAX_INSPECTIONS)))

    download_timeout = 40 * 60

    def start(adapter, kind, suffix, candidate=None):
        try:
            specification = dict(request, inspectionTimeout=inspection_timeout, downloadTimeout=download_timeout)
            if candidate:
                specification['expectedDuration'] = (candidate.result.get('media') or {}).get('duration')
            attempt = attempt_factory(adapter, specification, race_dir / (adapter.name + suffix), kind)
            attempts.append(attempt)
            return attempt
        except Exception:
            diagnostic(adapter.name, 'unavailable', time.monotonic())
            return None

    def budget():
        total = 0
        for path in race_dir.rglob('*'):
            try:
                if path.is_file() and not path.is_symlink():
                    total += path.stat().st_size
            except FileNotFoundError:
                pass  # A competing worker may have just cleaned a partial file.
        if total > 3 * int(request['maxBytes']):
            raise WorkerError('This operation reached the server temporary storage limit.', category='disk_limit')
        if time.monotonic() - started > (165 if request['kind'] == 'inspect' else 44 * 60):
            raise WorkerError('This operation took too long. Try a shorter item or another source.', category='timeout')

    def promote(attempt):
        result = public_result(attempt.result)
        if request['kind'] == 'download':
            name = result.get('filename')
            if not name or Path(name).name != name:
                raise WorkerError(PUBLIC_ERROR)
            source = attempt.directory / name
            if source.is_symlink() or not source.is_file():
                raise WorkerError(PUBLIC_ERROR)
            final = directory / ('download' + source.suffix)
            os.replace(source, final)
            result['filename'] = final.name
        else:
            result.pop('filename', None)
        return result

    try:
        emit(phase='Finding media…', progress=None)
        waiting, pending = list(selected), []
        if request['kind'] == 'download':
            # These adapters can only inspect by downloading the complete file.
            # Give them a transfer slot/deadline, not a 50-second metadata slot.
            candidates = [SimpleNamespace(adapter=a, result={'media': {}}) for a in waiting
                          if getattr(a, 'inspection_download', False)]
            waiting = [a for a in waiting if not getattr(a, 'inspection_download', False)]
        while waiting or pending:
            budget()
            while waiting and len(pending) < MAX_INSPECTIONS:
                adapter = waiting.pop(0)
                attempt = start(adapter, 'inspect', '-inspect')
                if attempt:
                    pending.append(attempt)
            for attempt in list(pending):
                if attempt.poll():
                    pending.remove(attempt)
                    if attempt.result:
                        candidates.append(attempt)
                        if request['kind'] == 'inspect' and request.get('quality') != 'max':
                            return promote(attempt)
                    else:
                        attempt.cancel()
                        shutil.rmtree(attempt.directory, ignore_errors=True)
            if pending:
                time.sleep(.05)
        candidates.sort(key=lambda a: (bool(a.result.get('media')), quality_rank(a.result, request),
                                       not a.adapter.name.startswith('yt-dlp-twitter-')), reverse=True)
        if request['kind'] == 'inspect' and candidates:
            return promote(candidates[0])
        if request['kind'] == 'download':
            emit(phase='Preparing download…', progress=None)
        remaining_downloads = len(candidates) + int(bool(fallback))
        while candidates:
            rank = quality_rank(candidates[0].result, request)
            cohort = [a for a in candidates if quality_rank(a.result, request) == rank]
            candidates = [a for a in candidates if a not in cohort]
            pending = []
            while cohort or pending:
                budget()
                while cohort and len(pending) < MAX_DOWNLOADS:
                    # Input + remux/export can coexist. Two nearly-cap-sized
                    # candidates cannot both fit the unchanged 3x disk budget.
                    estimated = (cohort[0].result.get('media') or {}).get('transferBytes')
                    reservation = 2 * min(request['maxBytes'], estimated or request['maxBytes'])
                    if pending and sum(a.storage_reservation for a in pending) + reservation > 3 * request['maxBytes']:
                        break
                    candidate = cohort.pop(0)
                    if candidate.result.get('filename'):
                        return promote(candidate)
                    # Reserve a fair portion of the remaining overall deadline
                    # for each queued candidate, even across quality cohorts.
                    download_timeout = max(1, (44 * 60 - (time.monotonic() - started) - 15) / max(1, remaining_downloads))
                    remaining_downloads -= 1
                    attempt = start(candidate.adapter, 'download', '-download', candidate)
                    if attempt:
                        attempt.expected_rank = rank
                        attempt.storage_reservation = reservation
                        pending.append(attempt)
                for attempt in list(pending):
                    if attempt.poll():
                        pending.remove(attempt)
                        if attempt.result and quality_rank(attempt.result, request) + 1 >= attempt.expected_rank:
                            return promote(attempt)
                        attempt.cancel()
                        shutil.rmtree(attempt.directory, ignore_errors=True)
                if pending:
                    progress = getattr(pending[0], 'progress_event', None)
                    if progress:
                        emit(**progress)
                        pending[0].progress_event = None
                    time.sleep(.05)
        # A public web choice can resolve a login-looking app promotion.
        # It cannot remedy a verification challenge, DRM, or a policy limit.
        if (fallback or browser_missing) and not any(
                a.category in {'drm', 'verification_required', 'rate_limited', 'duration_limit', 'file_size_limit',
                               'resource_limit', 'disk_limit', 'memory_limit', 'event_limit'} for a in attempts):
            if browser_missing:
                raise WorkerError(PUBLIC_FAILURE_MESSAGES['instagram_playwright'], category='instagram_playwright')
            budget()
            emit(phase='Checking Instagram on the web…', progress=None)
            inspection_timeout = 60
            download_timeout = max(1, 44 * 60 - (time.monotonic() - started) - 15)
            attempt = start(fallback, request['kind'], '-' + request['kind'])
            if attempt:
                while not attempt.poll():
                    budget()
                    if attempt.progress_event:
                        emit(**attempt.progress_event)
                        attempt.progress_event = None
                    time.sleep(.05)
                if attempt.result:
                    return promote(attempt)
                if attempt.category in BROWSER_FAILURES or attempt.category == 'missing_dependency':
                    code = 'instagram_playwright' if attempt.category == 'missing_dependency' else attempt.category
                    raise WorkerError(PUBLIC_FAILURE_MESSAGES[code], category=code)
        failed_downloads = [a for a in attempts if a.kind == 'download']
        failures = failed_downloads or attempts
        for category, message in (
                ('file_size_limit', 'The available streams exceed the server download size limit. Try Small quality or audio.'),
                ('duration_limit', 'This media exceeds the configured duration limit.'),
                ('memory_limit', 'This operation reached the server memory limit. Try Small quality.'),
                ('disk_limit', 'This operation reached the server temporary storage limit.'),
                ('timeout', 'This operation took too long. Try a shorter item or another source.')):
            if any(a.category == category for a in failures):
                if category == 'duration_limit':
                    raise DurationLimitError(request.get('maxDuration', DEFAULT_MAX_DURATION))
                raise WorkerError(message, category=category)
        # Keep a known inspection duration restriction when all download
        # fallbacks fail generically. Successful alternatives have already won.
        if any(a.category == 'duration_limit' for a in attempts):
            raise DurationLimitError(request.get('maxDuration', DEFAULT_MAX_DURATION))
        # Prefer transfer failures, then retain explicit inspection restrictions
        # when a generic page fallback also failed. Never expose upstream text.
        for group in (failed_downloads, attempts):
            for category, message in PUBLIC_FAILURE_MESSAGES.items():
                if any(a.category == category for a in group):
                    raise WorkerError(message, category=category)
        raise WorkerError(PUBLIC_ERROR)
    finally:
        for attempt in attempts:
            if not attempt.finished:
                diagnostic(attempt.adapter.name, 'cancelled', attempt.started, attempt.kind)
            attempt.cancel()
        shutil.rmtree(race_dir, ignore_errors=True)
