"""Synthetic queues only. The Windows test substitutes a fake task stop."""
from contextlib import closing
from io import StringIO
from pathlib import Path
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from update_guard import guard

HERE = Path(__file__).resolve().parent


class IdleUpdate(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory(prefix='Vision PC test '))
        self.path = Path(root) / 'vision.sqlite3'
        self.db = self.enterContext(closing(sqlite3.connect(self.path, isolation_level=None, timeout=0.1)))
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE project_runs(status TEXT)')

    def check(self, busy):
        for hold in (False, True):
            output = StringIO()
            self.assertEqual(guard(self.path, hold, StringIO(), output), 75 if busy else 0)
            self.assertEqual(output.getvalue(), 'busy\n' if busy else 'idle\n')

    def test_active_run_including_checkpoint_save_defers_activation(self):
        for status in ('queued', 'preparing', 'submitting', 'in_progress', 'saving', 'unknown'):
            self.db.execute('INSERT INTO project_runs VALUES (?)', (status,))
            self.check(True)
            self.assertEqual(self.db.execute('SELECT status FROM project_runs').fetchone(), (status,))
            self.db.execute('DELETE FROM project_runs')
        self.db.execute("INSERT INTO project_runs VALUES ('completed'), ('error'), ('incomplete'), ('cancelled')")
        self.check(False)

    def test_other_workers_and_handoff(self):
        for table in ('jobs', 'vortex_jobs', 'document_jobs', 'venture_dictation_requests',
                      'local_transcriptions', 'title_eyes_jobs', 'uploaded_media'):
            self.db.execute(f'CREATE TABLE {table}(status TEXT)')
            self.db.execute(f"INSERT INTO {table} VALUES('processing')")
            self.check(True)
            self.db.execute(f"UPDATE {table} SET status='complete'")
        self.db.execute("CREATE TABLE church_email_jobs(state TEXT)")
        self.db.execute("INSERT INTO church_email_jobs VALUES('sending')")
        self.check(True)
        self.db.execute("UPDATE church_email_jobs SET state='needs_review'")
        self.check(False)

    def test_context_index_and_transfers(self):
        for table in ('venture_transfers', 'uploaded_media_uploads'):
            self.db.execute(f'CREATE TABLE {table}(updated_at REAL)')
            self.db.execute(f'INSERT INTO {table} VALUES(?)', (time.time(),))
            self.check(True)
            self.db.execute(f'UPDATE {table} SET updated_at=1')
            self.check(False)
        path = self.path.parent / 'context' / 'context.sqlite3'
        path.parent.mkdir()
        with closing(sqlite3.connect(path, isolation_level=None)) as ctx:
            ctx.execute("CREATE TABLE context_jobs(status TEXT)")
            ctx.execute("INSERT INTO context_jobs VALUES('processing')")
            self.check(True)
            ctx.execute("UPDATE context_jobs SET status='ready'")
            self.check(False)

    def test_missing_or_invalid_queues_fail_closed(self):
        missing = self.path.with_name('missing.sqlite3')
        with self.assertRaises(FileNotFoundError):
            guard(missing, True, StringIO(), StringIO())
        self.assertFalse(missing.exists())
        self.db.execute('DROP TABLE project_runs')
        with self.assertRaises(ValueError):
            guard(self.path, True, StringIO(), StringIO())

    def test_stop_reservation_blocks_new_work_and_releases_on_eof(self):
        with subprocess.Popen([sys.executable, '-B', str(HERE/'update_guard.py'), '--hold', str(self.path)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
            try:
                self.assertEqual(process.stdout.readline(), 'idle\n')
                with self.assertRaisesRegex(sqlite3.OperationalError, 'locked'):
                    self.db.execute("INSERT INTO project_runs VALUES ('queued')")
            finally:
                process.stdin.close()
            self.assertEqual(process.wait(timeout=5), 0)
        self.db.execute("INSERT INTO project_runs VALUES ('queued')")
        self.check(True)

    def test_activation_inventory(self):
        source = (HERE/'Setup-Vision-PC.ps1').read_text()
        inventory = re.search(r'\$ProcessorFiles = @\((.*?)\)', source).group(1)
        for name in ['update_guard.py', 'venture_checkpoints.py', 'sessions.py', 'venture.py']:
            self.assertIn("'" + name + "'", inventory)
        self.assertLess(source.index('Invoke-ProcessorIdleCheck $StageDirectory $DataDirectory -StopWhenIdle'),
                        source.index("'--backup-data'"))

    @unittest.skipUnless(os.name == 'nt', 'Windows installer')
    def test_windows_guard_protocol_with_mock_task(self):
        # Only import the named guard function. No setup or scheduler code runs.
        script = r"""
        $ErrorActionPreference = 'Stop'
        $PythonExe = $env:TEST_RUNTIME
        $Stage = $env:TEST_STAGE
        $Data = $env:TEST_DATABASE
        $tokens = $null
        $errors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseFile(
            (Join-Path $Stage 'Setup-Vision-PC.ps1'), [ref]$tokens, [ref]$errors)
        if ($errors.Count) { throw 'Parser error' }
        $guard = $ast.Find({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
            $node.Name -eq 'Invoke-ProcessorIdleCheck'}, $true)
        . ([scriptblock]::Create($guard.Extent.Text))
        $script:Stops = 0
        function Stop-ProcessorForChange { $script:Stops++ }
        Invoke-ProcessorIdleCheck $Stage $Data
        if ($script:Stops) { throw 'Preflight stopped the processor' }
        Invoke-ProcessorIdleCheck $Stage $Data -StopWhenIdle
        if ($script:Stops -ne 1) { throw 'Activation did not stop the mock task' }
        & $PythonExe -c "import os,sqlite3; db=sqlite3.connect(os.path.join(os.environ['TEST_DATABASE'],'vision.sqlite3')); db.execute('INSERT INTO project_runs VALUES (?)',('saving',)); db.commit()"
        if ($LASTEXITCODE) { throw 'Could not queue a mock task' }
        try { Invoke-ProcessorIdleCheck $Stage $Data -StopWhenIdle }
        catch { if (-not $script:UpdateBusy) { throw } }
        if (-not $script:UpdateBusy -or $script:Stops -ne 1) { throw 'Busy task stopped' }
        exit 0
        """
        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                                env=dict(os.environ, TEST_RUNTIME=sys.executable, TEST_STAGE=str(HERE),
                                         TEST_DATABASE=str(self.path.parent)), capture_output=True, timeout=45,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
