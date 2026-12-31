"""Offline browser fixture for Venture checkpoints, opt-in alerts and manual recovery."""
import os
import runpy
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT/'tests/venture-smoke.py'), run_name='checkpoint_fixture')['fixture']
shots = ROOT/'.qa'/'checkpoint-screens'
shots.mkdir(exist_ok=True, parents=True)


def exercise(browser, width):
    page = browser.new_page(viewport={'width': width, 'height': 844}, accept_downloads=True)
    page.set_default_timeout(6000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html; charset=utf-8', body=fixture)
               if route.request.url == 'https://venture.test/' else route.abort())
    page.goto('https://venture.test/')
    page.evaluate("""()=>{
      venture.open=venture.ready=venture.advanced=venture.checkpoints=true;
      $('visionVenture').hidden=false;venture.uid='test-user';
      venture.current={id:'example',title:'Source review'};
      const time=seconds=>new Date(Date.now()-seconds*1000).toISOString();
      window.requests=[];window.alerts=[];
      window.Notification=class {static permission='default';static async requestPermission(){this.permission='granted';return 'granted';}
        constructor(name,options){alerts.push(options.body)}};
      window.run={runId:'example-run',ventureId:'example',sequence:2,status:'in_progress',
       model:'gpt-6.3-astra',phase:'Working',message:'Review the codebase and prepare a migration plan with a checklist.',
       attachments:[{name:'Project.zip'}],createdAt:time(4100),updatedAt:time(0),
       runOptions:{mode:'persistent',codeInterpreter:true},
       checkpoint:{persistent:true,activity:'Reviewing files',backups:true,savedFiles:1,savedBytes:15360,
        lastContactAt:time(2),lastCheckedAt:time(55),lastSavedAt:time(55),tools:{code:4,web:2},
        events:[{at:time(300),label:'Checked project files'},{at:time(55),label:'Saved the first file'}]},
       artifacts:[{id:'f1',name:'checklist.md',ready:true,size:15360,backupAt:time(55),savedToPC:true}]};
      window.deviceChecks=0;window.deviceChanges=[];
      window.confirm=()=>false;
      ventureJSON=async(path,method,body)=>{
       if(path==='/venture/conversations/example/runs/example-run/alerts'){
        if(method==='PUT')deviceChanges.push(body.enabled);
        else deviceChecks++;
        return {available:true,enabled:body?.enabled===true,devices:2};
       }
       if(path.endsWith('/recover')){
        requests.push({path,method,body});
        if(requests.length===1)throw Object.assign(Error('Account preferences changed.'),{status:409});
        if(requests.length===2)throw Error('Connection interrupted.');
        return {runId:'second',clientRequestId:body.clientRequestId,createdAt:time(0),status:'queued',
          recoveryOf:run.runId,message:body.message,model:run.model};
       }
       throw Error('Unexpected request '+path);
      };
      ventureSchedule=ventureLoadHistory=()=>{};
      ventureFetch=async(path)=>{if(path!=='/projects/example/runs/example-run/artifacts/f1')throw Error(path);
        return new Response('saved output')};
      venture.runs=[run];venturePaint();venturePaintSettings();
      venture.settings.runOptions.mode='persistent';venturePaintSettings();
    }""")
    assert page.locator('.v-checkpoint [data-elapsed]').inner_text().startswith('1h 08m')
    assert '1 file saved' in page.inner_text('.v-checkpoint')
    assert page.locator('.v-checkpoint [role=progressbar]').get_attribute('aria-valuenow') is None
    assert 'AI Output' in page.inner_text('.venture-file-card')
    assert 'container charges' in page.text_content('#ventureAstraWarning')
    assert 'automatically backs up' in page.text_content('#ventureOutputHelp')
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth && $('ventureTranscript').scrollWidth<=$('ventureTranscript').clientWidth")
    page.locator('.venture-turn').evaluate('(e)=>Promise.all(e.getAnimations().map(a=>a.finished))')
    page.screenshot(path=str(shots/f'active-{width}.png'))
    with page.expect_download() as response:
        page.click('[data-v-action="download"]')
    assert response.value.suggested_filename == 'checklist.md'
    assert response.value.path().read_bytes() == b'saved output'
    page.click('.v-checkpoint-log summary')
    assert 'of up to 24h' in page.inner_text('.v-checkpoint-log')
    assert '4' in page.inner_text('.v-checkpoint-log')
    assert 'first file' in page.locator('.v-checkpoint-log li').first.inner_text()
    page.evaluate("""()=>{
      run.checkpoint.events.push({at:run.updatedAt,label:'Untrusted <img onerror=alert(1)>'});
      run.checkpoint.warning='Last backup check was delayed.';
      venturePaintTurns();
    }""")
    assert page.locator('.v-checkpoint-log').evaluate('e=>e.open')
    assert '<img' in page.locator('.v-checkpoint-log').inner_text()
    assert not page.locator('.v-checkpoint-log img').count()
    page.locator('.v-checkpoint').scroll_into_view_if_needed()
    page.screenshot(path=str(shots/f'activity-{width}.png'))
    page.click('.v-checkpoint-log summary')
    assert page.evaluate('deviceChecks===1 && !deviceChanges.length')
    page.click('[data-v-action="notify-apple"]')
    assert not page.evaluate('deviceChanges.length')
    page.evaluate('window.confirm=()=>true')
    page.click('[data-v-action="notify-apple"]')
    assert 'registered Apple' in page.inner_text('.v-checkpoint-alert')
    page.click('[data-v-action="notify-apple"]')
    assert page.evaluate('deviceChanges') == [True,False]
    page.evaluate("run.text='Partial work';run.sequence++;venturePaintTurns()")
    with page.expect_download() as draft:
        page.click('[data-v-action="draft-download"]')
    assert draft.value.suggested_filename == 'Venture-partial.txt'
    assert draft.value.path().read_bytes() == b'Partial work'
    page.click('[data-v-action="alert"]')
    assert 'this page' in page.inner_text('.v-checkpoint-alert')
    page.click('[data-v-action="follow-up"]')
    page.fill('#ventureMessage', 'Follow-up draft.')
    assert 'Draft kept' in page.inner_text('#ventureFootnote')
    assert not page.evaluate('requests.length')
    page.evaluate("""()=>{
      run.status='error';run.canRecover=true;run.error='The provider encountered a server error.';
      run.checkpoint.warning=null;run.sequence++;
      venturePaint();venturePaint();
    }""")
    assert page.evaluate('alerts.length') == 1
    assert 'failed' in page.evaluate('alerts[0]')
    assert 'checklist' not in page.evaluate('alerts[0]')
    assert 'No response text' not in page.inner_text('#ventureTurns')
    assert 'Continue from saved work' in page.inner_text('[data-v-action="recover"]')
    page.locator('[data-v-action="recover"]').evaluate('(e)=>Promise.allSettled(e.getAnimations().map(a=>a.finished))')
    page.screenshot(path=str(shots/f'failure-{width}.png'))
    page.click('[data-v-action="recover"]')
    assert 'API credits' in page.inner_text('.venture-recovery-dialog')
    page.fill('.venture-recovery-dialog textarea', 'Discard this instruction.')
    page.click('.venture-recovery-dialog [type=reset]')
    assert page.input_value('.venture-recovery-dialog textarea') == ''
    page.click('.venture-recovery-dialog [type=button]')
    assert not page.evaluate('requests.length')
    page.click('[data-v-action="recover"]')
    assert page.input_value('.venture-recovery-dialog textarea') == ''
    page.fill('.venture-recovery-dialog textarea', 'Check the draft first.')
    page.screenshot(path=str(shots/f'recovery-{width}.png'))
    page.click('.venture-recovery-dialog [type=submit]')
    assert page.evaluate('requests.length') == 1
    assert page.evaluate("requests[0].method") == 'POST'
    assert page.evaluate("requests[0].path") == '/venture/conversations/example/runs/example-run/recover'
    assert page.evaluate("requests[0].body.message") == 'Check the draft first.'
    assert page.evaluate("requests[0].body.confirmed")
    assert page.evaluate("Object.keys(requests[0].body).sort()") == ['clientRequestId','confirmed','message']
    assert page.evaluate('!venture.pending && venture.runs.length===1')
    assert 'preferences changed' in page.inner_text('#ventureNotice')
    assert page.input_value('#ventureMessage') == 'Follow-up draft.'
    # Neither another conversation nor another failed turn inherits these instructions.
    for cid, rid in [('other-chat','example-run'),('example','different-run')]:
        page.evaluate("""([cid,rid])=>{
          venture.current.id=cid;
          venture.runs=[{...run,ventureId:cid,runId:rid}];venturePaint();
        }""",[cid,rid])
        page.click('[data-v-action="recover"]')
        assert page.input_value('.venture-recovery-dialog textarea') == ''
        page.click('.venture-recovery-dialog [type=button]')
    page.evaluate("venture.current.id='example';venture.runs=[run];venturePaint()")
    page.click('[data-v-action="recover"]')
    assert page.input_value('.venture-recovery-dialog textarea') == 'Check the draft first.'
    assert page.evaluate('requests.length===1')
    page.click('.venture-recovery-dialog [type=submit]')
    assert page.evaluate('requests.length===2 && requests[0].body.clientRequestId!==requests[1].body.clientRequestId')
    assert page.evaluate("requests[1].body.message") == 'Check the draft first.'
    assert 'Check the draft' not in page.evaluate('JSON.stringify([localStorage,sessionStorage])')
    page.click('#ventureCheck')
    assert page.evaluate('requests.length===3&&requests[1].body.clientRequestId===requests[2].body.clientRequestId')
    assert page.evaluate('!venture.pending && venture.runs.length===2')
    assert page.input_value('#ventureMessage') == 'Follow-up draft.'
    assert 'Recovery request' in page.inner_text('#ventureTurns')
    page.evaluate("""()=>{
     venture.runs=[run]; delete run.checkpoint;run.artifacts=[];run.text='';venturePaint();
    }""")
    assert 'Restart from original' in page.inner_text('[data-v-action="recover"]')
    page.click('[data-v-action="recover"]')
    assert page.input_value('.venture-recovery-dialog textarea') == ''
    page.fill('.venture-recovery-dialog textarea', 'Private notes.')
    page.click('.venture-recovery-dialog [type=button]')
    page.click('[data-v-action="recover"]')
    assert page.input_value('.venture-recovery-dialog textarea') == 'Private notes.'
    page.click('.venture-recovery-dialog [type=button]')
    page.evaluate("run.canRecover=false;venturePaint()")
    assert not page.locator('[data-v-action=recover]').count()
    page.evaluate("run.canRecover=true;venturePaint()")
    page.click('[data-v-action="recover"]')
    page.evaluate("window.testSignOut()")
    assert page.evaluate('ventureRecoveryDrafts.size===0')
    assert not page.locator('.venture-recovery-dialog').count()
    assert not errors, errors
    page.close()


with sync_playwright() as pw:
    engine = os.environ.get('VISION_CHECKPOINT_BROWSER','chromium')
    browser = getattr(pw, engine).launch(headless=True, **(
        {'executable_path': os.environ['CHROMIUM_PATH']} if engine=='chromium' and os.environ.get('CHROMIUM_PATH') else {}))
    for width in (320, 390, 1280):
        exercise(browser,width)
        print(f'{engine} {width}px checkpoint activity, downloads, alerts and consented recovery passed')
    browser.close()
