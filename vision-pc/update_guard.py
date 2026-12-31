"""Check the shared processor's durable work queues before activation.

The installer runs a read-only preflight, then checks again under a short
SQLite write reservation while it stops the task. An incoming submission
cannot commit between the last idle check and shutdown. No job is modified.
"""

from contextlib import closing
from pathlib import Path
import sqlite3
import stat
import sys
import time


def database_uri(path, hold):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise ValueError('Invalid data file')
    # Neither mode can silently create a new empty DB at a misconfigured path.
    return path.absolute().as_uri() + ('?mode=rw' if hold else '?mode=ro')


def occupied(db, has_context):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'project_runs' not in tables:
        raise ValueError('Unknown processor schema')
    now = time.time()
    # Optional workers vary by installation. Only inspect state and timestamps.
    checks = [
        ('project_runs', "status IS NULL OR status NOT IN ('completed','cancelled','error','incomplete')", ()),
        ('church_email_jobs', "state IN ('queued','running','sending','waiting_for_login')", ()),
        ('ios_transfer_leases', 'expires_at>?', (now,)),
        ('responses', "status IN ('queued','in_progress') AND updated_at>?", (now-86400,)),
    ]
    for table in ('jobs', 'document_jobs', 'vortex_jobs', 'title_eyes_jobs',
                  'uploaded_media', 'local_transcriptions', 'venture_dictation_requests'):
        checks.append((table, "status IN ('queued','processing')", ()))
    # Interrupted transfers are resumable. A stale receipt alone is not live work.
    for table in ('venture_transfers', 'uploaded_media_uploads'):
        checks.append((table, 'updated_at>?', (now-300,)))
    for table, predicate, args in checks:
        if table in tables and db.execute(f'SELECT 1 FROM {table} WHERE {predicate} LIMIT 1', args).fetchone():
            return True
    if has_context:
        if 'context_sync_jobs' in tables and db.execute(
                'SELECT 1 FROM context_sync_jobs WHERE due<=? LIMIT 1', (now,)).fetchone():
            return True
        if db.execute("SELECT 1 FROM ctx.context_jobs WHERE status='processing' LIMIT 1").fetchone():
            return True
    return False


def guard(path, hold, request, response):
    with closing(sqlite3.connect(database_uri(path, hold), uri=True, timeout=3)) as db:
        try:
            context = database_uri(path.parent / 'context' / 'context.sqlite3', hold)
        except FileNotFoundError:
            context = None
        if context:
            db.execute('ATTACH DATABASE ? AS ctx', (context,))
        db.execute('BEGIN IMMEDIATE' if hold else 'BEGIN')
        db.execute('PRAGMA query_only=ON')
        if occupied(db, bool(context)):
            print('busy', file=response, flush=True)
            return 75
        print('idle', file=response, flush=True)
        if hold:
            # The updater closes the pipe after stopping the task. The OS also
            # closes it if PowerShell exits unexpectedly, releasing both locks.
            request.read(1)
        return 0


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] not in ('--check', '--hold'):
        sys.exit(2)
    try:
        sys.exit(guard(Path(sys.argv[2]), sys.argv[1] == '--hold', sys.stdin, sys.stdout))
    except (OSError, sqlite3.Error, ValueError):
        print('unavailable', flush=True)
        sys.exit(1)
