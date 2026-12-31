"""Mobile PDF + source ZIP upload, recovery, Code Interpreter and original downloads."""
import io
import json
import os
from pathlib import Path
import runpy
import sys
import threading
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs
import zipfile

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server, WSGIRequestHandler
from werkzeug.wrappers import Response

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'vision-pc'))
import server
import test_sessions
from test_venture import VentureTests
from venture_uploads import CHUNK_BYTES

fixture = runpy.run_path(str(ROOT / 'tests/venture-smoke.py'), run_name='upload_fixture')['fixture']
PROMPT = 'Review Counter.swift against the technical overview.\n' + (
    'Check the documented behavior and explain any differences.\n' * 400) + 'End of review.'
SOURCE = 'struct Counter { let count: Int }'
SOURCE_COUNT = 2101


def source_files():
    yield 'src/Counter.swift', SOURCE
    for i in range(1, SOURCE_COUNT):
        yield f'src/features/Feature{i}.swift', f'struct Feature{i} {{ let counter: Counter }}'


class Quiet(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass


class Loopback:
    def __init__(self, interrupt):
        self.interrupt = interrupt
        self.starts = []
        self.pieces = []

    def __call__(self, environ, start_response):
        path, method = environ['PATH_INFO'], environ['REQUEST_METHOD']
        if path == '/':
            return Response(fixture, mimetype='text/html')(environ, start_response)
        if '/transfers/' in path:
            if method == 'POST':
                self.starts.append(path.split('/')[-1])
            if method == 'PUT':
                index = int(path.split('/')[-1])
                offset = int(parse_qs(environ['QUERY_STRING'])['offset'][0])
                self.pieces.append((index, offset))
                if self.interrupt and index == 1 and offset == 0:
                    # The PC commits the first ZIP piece, but its receipt never reaches the phone.
                    response = Response.from_app(server.app, environ, buffered=True)
                    if response.status_code == 200:
                        self.interrupt = False
                        response.close()
                        response = Response('{"error":"Lost upload receipt"}', status=503,
                                            mimetype='application/json')
                    return response(environ, start_response)
        return server.app(environ, start_response)


def samples(folder):
    pdf = folder / 'Sample-Project-Documentation.pdf'
    image = Image.new('RGB', (360, 120), 'white')
    ImageDraw.Draw(image).text((12, 40), 'Sample project documentation', fill='black')
    image.save(pdf, 'PDF')
    archive = folder / 'Sample-Project-Source-Archive.zip'
    with zipfile.ZipFile(archive, 'w') as output:
        for name, text in source_files():
            output.writestr(name, text, compress_type=zipfile.ZIP_DEFLATED)
        output.writestr('assets/sample.bin', os.urandom(CHUNK_BYTES + 137))
    return [pdf, archive]


def check_worker(case, row, files):
    packages, bodies = [], []
    fake = test_sessions.SessionTests()

    def provider(method, url, **kwargs):
        if method == 'POST' and url.endswith('/files'):
            packages.append(kwargs['files']['file'][1].read())
            return test_sessions.FakeResponse({'id': f'file_{len(packages)}'})
        if method == 'POST' and url.endswith('/responses'):
            bodies.append(kwargs['json'])
        return fake.fake_calls(method, url, **kwargs)

    with patch('sessions.requests.request', side_effect=provider):
        assert case.service.work_once()
    result = case.service.row(row['id'])
    assert result['status'] == 'completed', result['error']
    body, = bodies
    assert body['input'][0]['content'][0]['text'].startswith(PROMPT)
    code = next(tool for tool in body['tools'] if tool['type'] == 'code_interpreter')
    assert code['container']['file_ids'] == ['file_1', 'file_2']
    for original, package in zip(files, packages, strict=True):
        with zipfile.ZipFile(io.BytesIO(package)) as evidence:
            assert json.loads(evidence.read('PREPARATION.json'))['sourceName'] == original.name
            delivered = evidence.read('original/' + original.name)
            assert delivered == original.read_bytes()
            if original.suffix == '.zip':
                # The previews can be partial. Every source file must reach Code Interpreter.
                with zipfile.ZipFile(io.BytesIO(delivered)) as project:
                    assert len(project.infolist()) == SOURCE_COUNT + 1
                    for name, text in source_files():
                        assert project.read(name) == text.encode(), name
                    parts = {name: [json.loads(line)['path'] for line in evidence.read(name).splitlines()]
                             for name in evidence.namelist()
                             if name.startswith('parts/part-') and name.endswith('.jsonl')}
                    assert any(path.startswith('src/features/') for path in parts['parts/part-0002.jsonl'])
                    indexed = [path for paths in parts.values() for path in paths]
                    assert f'src/features/Feature{SOURCE_COUNT - 1}.swift' in indexed
                    assert sorted(indexed) == sorted(project.namelist())
                assert b'src/Counter.swift' in evidence.read('prepared/001-archive-inventory.txt')
                assert SOURCE.encode() in evidence.read('prepared/002-source.txt')


def exercise(browser, interrupt):
    case = VentureTests()
    case.setUp()
    app = Loopback(interrupt)
    http = make_server('127.0.0.1', 0, app, threaded=True, request_handler=Quiet)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    ctx = browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True,
                              has_touch=True, accept_downloads=True)
    try:
        ctx.add_init_script('window.ventureHTTPToken=' + json.dumps(case.token()) + ';')
        page = ctx.new_page()
        page.set_default_timeout(15000)
        errors, submissions = [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda r: submissions.append(r) if r.method == 'POST' and r.url.endswith('/runs') else None)

        def open_chat():
            page.goto(f'http://127.0.0.1:{http.server_port}/')
            page.click('#runProjectBtn')
            page.wait_for_function('venture.ready && !venture.modelsLoading')

        open_chat()
        assert page.evaluate('venture.transferSupported')
        files = samples(case.root)
        page.locator('#ventureFileInput').set_input_files([str(f) for f in files])
        page.fill('#ventureMessage', PROMPT)
        page.click('#ventureSend')
        page.wait_for_function('!venture.sending && (venture.runs.length || venture.notice)')
        if interrupt:
            assert not app.interrupt and not submissions
            assert page.input_value('#ventureMessage') == PROMPT
            assert page.inner_text('#ventureCheck') == 'Resume upload'
            page.click('#ventureCheck')
            page.wait_for_function('!venture.sending && (venture.runs.length || venture.notice)')
        assert page.evaluate('venture.runs.length===1 && !venture.pending'), page.evaluate('venture.notice')
        run = page.evaluate('venture.runs[0]')
        assert app.starts == [run['clientRequestId']] * (2 if interrupt else 1)
        assert app.pieces == [(i, offset) for i, f in enumerate(files)
                              for offset in range(0, f.stat().st_size, CHUNK_BYTES)], app.pieces
        request, = submissions
        assert request.headers['content-type'].startswith('application/json')
        options = request.post_data_json
        assert options['clientRequestId'] == run['clientRequestId']
        assert options['message'] == PROMPT
        assert [f['name'] for f in options['stagedFiles']] == [f.name for f in files]
        row = case.service.row(run['runId'])
        assert row['message'] == PROMPT and row['model'] == 'gpt-6.3-astra'
        for original, stored in zip(files, json.loads(row['inputs_json']), strict=True):
            pc_file = Path(stored['path'])
            assert pc_file.parent == case.venture.root(row['project_id']) / 'uploads' / row['id']
            assert pc_file.read_bytes() == original.read_bytes()
        check_worker(case, row, files)
        open_chat()
        page.wait_for_function('venture.runs.length===1 && venture.runs[0].status==="completed"')
        assert page.evaluate('venture.current.id') == row['project_id']
        assert page.evaluate('venture.runs[0].runId') == row['id']
        for i, original in enumerate(files):
            with page.expect_download() as download:
                page.click(f'.venture-upload[data-file="{i}"]')
            assert download.value.path().read_bytes() == original.read_bytes()
            path = f"/api/venture/conversations/{row['project_id']}/uploads/{row['id']}/{i}"
            assert case.client.get(path, headers=case.b).status_code == 404
        page.evaluate('ventureClose()')
        page.wait_for_load_state('networkidle')
        assert not errors, errors
        print(f'Passed {browser.browser_type.name} mobile PDF + {SOURCE_COUNT:,} source files, '
              f'worker and original downloads (resume={interrupt})')
    finally:
        ctx.close()
        http.shutdown()
        http.server_close()
        case.tearDown()
        case.doCleanups()


if __name__ == '__main__':
    VentureTests.setUpClass()
    catalog = MagicMock()
    catalog.__enter__.return_value = catalog
    catalog.status_code = 200
    catalog.json.return_value = {'data': [{'id': 'gpt-6.3-astra'}]}
    with patch('venture.requests.get', return_value=catalog), sync_playwright() as pw:
        for engine in (pw.chromium, pw.webkit):
            options = {'executable_path': os.environ.get('CHROMIUM_PATH')} if engine == pw.chromium else {}
            browser = engine.launch(headless=True, **options)
            try:
                exercise(browser, interrupt=engine == pw.webkit)
            finally:
                browser.close()
