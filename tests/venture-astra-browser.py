"""Mobile Venture -> signed temporary Flask server -> mock provider -> PC -> download."""
from pathlib import Path
import json
import os
import runpy
import sys
import threading
from unittest.mock import MagicMock, patch

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server, WSGIRequestHandler
from werkzeug.wrappers import Response

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'vision-pc'))
import server
import test_sessions
from test_venture import VentureTests

fixture = runpy.run_path(str(ROOT / 'tests/venture-smoke.py'), run_name='astra_fixture')['fixture']


class Quiet(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass


class Provider(test_sessions.SessionTests):
    def terminal(self):
        response = super().terminal(text='[Download](sandbox:/mnt/data/answer.txt)')
        response['usage'] = dict(input_tokens=68000, output_tokens=1400,
                                 output_tokens_details=dict(reasoning_tokens=1000))
        response['output'].append(dict(type='reasoning', summary=[
            dict(type='summary_text', text='I checked the file contents.')]))
        return response


def application(environ, start_response):
    if environ['PATH_INFO'] == '/':
        return Response(fixture, mimetype='text/html')(environ, start_response)
    return server.app(environ, start_response)


def exercise(browser, url, width):
    case = VentureTests()
    case.setUp()
    ctx = browser.new_context(viewport={'width': width, 'height': 844}, accept_downloads=True)
    try:
        ctx.add_init_script('window.ventureHTTPToken=' + json.dumps(case.token()) + ';')
        page = ctx.new_page()
        page.set_default_timeout(7000)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('response', lambda r: errors.append((r.status, r.url)) if r.status >= 400 else None)

        def open_chat():
            page.goto(url)
            page.locator('#runProjectBtn').click()
            page.wait_for_function('venture.ready && !venture.modelsLoading')
            assert page.locator('#ventureModelLabel').inner_text() == 'Astra 6.3'
            page.click('#ventureSettingsToggle')
            page.locator('#ventureSettings').evaluate('(el)=>Promise.all(el.getAnimations().map(a=>a.finished))')

        shots = ROOT / 'tests/venture-screenshots'
        open_chat()
        page.click('#ventureModel')
        assert page.locator('#ventureModels button').first.get_attribute('data-model') == 'gpt-6.3-astra'
        assert page.locator('[data-model="gpt-6.3-astra"]').count() == 1
        page.screenshot(path=str(shots / f'astra-catalog-{width}.png'))
        page.click('[data-model="gpt-6.3-astra"]')
        page.uncheck('#ventureCode')
        assert page.is_disabled('#ventureSaveToPC')
        page.check('#ventureCode')
        assert not page.is_checked('#ventureSaveToPC')
        page.check('#ventureSaveToPC')
        page.select_option('#ventureAstra-mode', 'persistent')
        assert page.is_disabled('#ventureAstra-effort')
        page.select_option('#ventureAstra-mode', 'standard')
        page.select_option('#ventureAstra-effort', 'max')
        page.select_option('#ventureAstra-verbosity', 'high')
        page.select_option('#ventureAstra-serviceTier', 'fast')
        assert 'twice' in page.inner_text('#ventureAstraWarning')
        page.select_option('#ventureAstra-serviceTier', 'default')
        page.select_option('#ventureAstra-textFormat', 'text')
        page.fill('#ventureMaxTokens', '128000')
        page.click('#ventureVariables summary')
        page.click('#ventureVariableAdd')
        page.fill('#ventureVariableName', 'project')
        page.fill('#ventureVariableValue', 'Venture')
        page.click('#ventureVariableSave')
        page.click('#ventureVariables summary')
        page.wait_for_function('!venture.persisting && venture.savedSettingsVersion===venture.settingsVersion')
        page.click('#ventureSettingsClose')
        open_chat()
        assert page.is_checked('#ventureSaveToPC')
        assert page.input_value('#ventureAstra-effort') == 'max'
        assert page.input_value('#ventureMaxTokens') == '128000'
        assert page.evaluate('venture.settings.runOptions.variables.project') == 'Venture'
        assert page.locator('#ventureSettings').evaluate('el=>el.scrollWidth<=el.clientWidth+1')
        page.screenshot(path=str(shots / f'astra-settings-{width}.png'))
        page.click('#ventureSettingsClose')
        page.fill('#ventureMessage', 'Make a file for {{project}}')
        page.click('#ventureSend')
        page.wait_for_function('venture.runs.length===1 && !venture.pending')
        with patch('sessions.requests.request', side_effect=Provider().fake_calls) as api:
            assert case.service.work_once()
        body = api.call_args_list[0].kwargs['json']
        assert body['model'] == 'gpt-6.3-astra' and body['max_output_tokens'] == 128000
        assert body['reasoning']['effort'] == 'max' and body['text']['verbosity'] == 'high'
        assert body['input'][0]['content'][0]['text'] == 'Make a file for Venture'
        open_chat()
        assert page.inner_text('#ventureContextCount') == '69,400 / 1,050,000'
        page.screenshot(path=str(shots / f'astra-usage-{width}.png'))
        page.click('#ventureSettingsClose')
        assert 'Saved to AI Output on PC' in page.inner_text('#ventureTurns')
        assert 'I checked the file contents.' in page.text_content('#ventureTurns')
        pc_file, = (server.app.config['DATA_DIR'] / 'AI Output').rglob('*-answer.txt')
        with page.expect_download() as saved:
            page.click('.console-artifact-link')
        assert saved.value.suggested_filename == 'answer.txt'
        assert saved.value.path().read_bytes() == pc_file.read_bytes() == b'retained deliverable'
        page.click('#ventureSettingsToggle')
        page.click('#ventureModel')
        page.click('[data-model="gpt-6-astra"][data-mode="pro"]')
        assert page.is_hidden('#ventureAstraPanel')
        assert not page.evaluate('venture.settings.runOptions.variables || venture.settings.runOptions.saveToPC')
        page.wait_for_function('!venture.persisting && venture.savedSettingsVersion===venture.settingsVersion')
        page.click('#ventureModel')
        page.click('[data-model="gpt-6.3-astra"]')
        assert page.is_checked('#ventureSaveToPC')
        page.uncheck('#ventureCode')
        assert not page.is_checked('#ventureSaveToPC')
        page.wait_for_function('!venture.persisting && venture.savedSettingsVersion===venture.settingsVersion')
        page.evaluate('ventureClose()')
        page.wait_for_load_state('networkidle')
        assert not errors, errors
        print(f'Passed Astra settings, persisted profiles, worker, PC file and signed download at {width}px')
    finally:
        ctx.close()
        case.tearDown()
        case.doCleanups()


if __name__ == '__main__':
    VentureTests.setUpClass()
    http = make_server('127.0.0.1', 0, application, threaded=True, request_handler=Quiet)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    catalog = MagicMock()
    catalog.__enter__.return_value = catalog
    catalog.status_code = 200
    catalog.json.return_value = {'data': [{'id': name} for name in ['gpt-6-astra', 'gpt-6.3-astra', 'gpt-4.1']]}
    try:
        with patch('venture.requests.get', return_value=catalog), sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=os.environ.get('CHROMIUM_PATH'))
            try:
                for width in (390, 1280, 320):
                    exercise(browser, f'http://127.0.0.1:{http.server_port}/', width)
            finally:
                browser.close()
    finally:
        http.shutdown()
        http.server_close()
