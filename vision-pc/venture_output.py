"""Optional PC copies of generated Venture files. Downloads use the private originals."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from owned_assets import owner_key, reject_link


def output_directory(data: Path, uid: str, cid=None, run=None) -> Path:
    """Only server-derived, stable components. Never follow a Windows junction."""
    parts = ['AI Output', owner_key(uid)[:32]]
    if cid is not None:
        parts.append('Chat-' + owner_key(cid)[:24])
    if run is not None:
        date = datetime.fromtimestamp(run['created_at'], timezone.utc)
        parts.append(date.strftime('%Y-%m-%d %H%M%SZ-') + owner_key(run['id'])[:16])
    path = data
    for part in parts:
        path = path / part
        try:
            reject_link(path)
        except ValueError:
            raise OSError('An AI Output directory needs administrator recovery.') from None
    return path


def purge_output(data, uid, cid=None, run=None):
    path = output_directory(data, uid, cid, run)
    if path.is_dir():
        shutil.rmtree(path)


def _copy(file, folder):
    from venture import disk_name
    # A copy must remain independent. Editing this file must never change
    # downloaded bytes or the inputs to a later conversation turn.
    source = Path(file['path'])
    reject_link(source)
    folder.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(folder).free < file['size'] + 512 * 1024**2:
        raise OSError('Low disk space.')
    name = re.sub(r'[\u202a-\u202e\u2066-\u2069]', '', disk_name(file['name']))
    if len(name) > 90:
        suffix = Path(name).suffix[:15]
        name = name[:90-len(suffix)] + suffix
    target = folder / (owner_key(file['id'])[:12] + '-' + name.rstrip(' .'))
    reject_link(target)
    temp = tempfile.NamedTemporaryFile(dir=folder, suffix='.part', delete=False)
    staging = Path(temp.name)
    try:
        with temp, source.open('rb') as src:
            shutil.copyfileobj(src, temp, length=1024**2)
            if temp.tell() != file['size']:
                raise OSError('Incomplete generated file.')
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(staging, target)
    finally:
        staging.unlink(missing_ok=True)


def save_outputs(venture, run, cited):
    """Save each new or explicitly cited deliverable once, including on recovery."""
    options = json.loads(run.get('run_options_json') or '{}')
    if options.get('saveToPC') is not True or not options.get('codeInterpreter', True):
        return
    data = venture.app.config['DATA_DIR']
    cid = run['project_id']
    with venture.db() as db:
        owner = db.execute('SELECT uid FROM venture_conversations WHERE id=? AND deleted_at IS NULL',
                           (cid,)).fetchone()
        if not owner:
            return
        # Listing a reused container also returns files from earlier turns.
        # Do not export old files that were never requested by this turn.
        files = db.execute('''SELECT a.*, EXISTS(
            SELECT 1 FROM run_artifacts b JOIN project_runs r ON b.run_id=r.id
            WHERE r.project_id=? AND b.run_id<>a.run_id AND b.container_id=a.container_id
              AND b.file_id=a.file_id AND b.path IS NOT NULL) AS reused
            FROM run_artifacts a WHERE a.run_id=? AND a.path IS NOT NULL AND a.pc_folder IS NULL''',
            (cid, run['id'])).fetchall()
    for file in files:
        if file['reused'] and (file['container_id'], file['file_id']) not in cited:
            continue
        try:
            folder = output_directory(data, owner['uid'], cid, run)
            _copy(file, folder)
            label = folder.relative_to(data).as_posix()
        except (OSError, ValueError):
            # Preserve the authenticated download and never retry a paid request.
            label = ''
        with venture.db() as db:
            db.execute('UPDATE run_artifacts SET pc_folder=? WHERE id=?', (label, file['id']))
