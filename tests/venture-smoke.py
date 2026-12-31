"""Actual Venture modules in Chromium, with deterministic non-billable service fixtures."""
from pathlib import Path
import json
import base64
import os
import re
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
def read(name):return (ROOT/name).read_text()
base=read('web/base.js');download=base[base.index('function download('):].split('\n')[0]
plain_dictation=base[base.index('function plainDictationText('):base.index('function finishQueuedTranscript(')]
setup=r'''
let fixtureUUIDCounter=0;if(!crypto.randomUUID)crypto.randomUUID=()=>('10000000-1000-4000-8000-'+String(++fixtureUUIDCounter).padStart(12,'0'));
const mobileQuery=window.matchMedia('(max-width:760px), (hover:none) and (pointer:coarse)');
const $=id=>document.getElementById(id), state={title:'Unchanged board',nodes:[],settings:{},consoleSession:null};let busy=false,ioBusy=false;
const R={safeFilename:n=>n};function escapeHTML(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function bytesFromDataURL(s){return Uint8Array.from(atob(s.split(',')[1]),c=>c.charCodeAt(0));}
function markDirty(){}function toast(s){window.testToast=s;}function checkpoint(){}function refreshExport(){}function renderAll(){renderConsole();}
let accountFirebase={currentUser:{uid:'test-user',displayName:'Jordan Rapp',email:'jordan@example.test'}};
const accountContinueURL='';
function accountSignedIn(){return !!accountFirebase.currentUser;}function accountUpdateGate(){}function accountGoogleSignOut(){accountFirebase.currentUser=null;accountUpdateGate();}
function openAccountDialog(){}function openCloudSettings(){}function trialActive(){return false;}
async function cloudFetch(path,opts={}){if(window.ventureHTTPToken){const headers=new Headers(opts.headers||{});headers.set('Authorization','Bearer '+window.ventureHTTPToken);return fetch('/api'+path,{...opts,headers});}const result=await window.ventureTestAPI(path,opts.method||'GET',typeof opts.body==='string'?opts.body:null);return new Response(result.body,{status:result.status,headers:{'Content-Type':result.type}});}
'''
code=setup+download+'\n'+plain_dictation+'\n'+read('web/console.js')+'\n'+read('web/run-tools.js')+'\n'+read('web/model-parameters.js').replace('/* VISION_PARAMETERS */ {}', read('vision-pc/model-parameters.json'))+'\n'+read('web/venture-controls.js')+'\n'+read('web/venture-models.js')+'\n'+read('web/venture-local.js')+'\n'+read('web/venture-ultra.js').replace("/* VISION_ULTRA_COFFEE_IMAGE */ './qwen-ultra-coffee.png'", json.dumps('data:image/png;base64,'+base64.b64encode((ROOT/'web/qwen-ultra-coffee.png').read_bytes()).decode()))+'\n'+read('web/venture-images.js')+'\n'+read('web/venture-funding.js')+'\n'+read('web/venture-astra.js')+'\n'+read('web/venture-uploads.js')+'\n'+read('web/venture.js')+r'''
window.testState=()=>({board:state.title,settings:venture.settings,current:venture.current?.id,pending:!!venture.pending});
window.testSignOut=()=>accountGoogleSignOut();
'''
# Use the real inert artwork template rather than duplicating obsolete page markup.
brand_template=re.search(r'<template id="visionBrandSource">.*?</template>', read('web/document.html'), re.S)
assert brand_template, 'The production document must supply the Venture artwork template'
brand_template=brand_template.group().replace('{{VISION_HEADER_LOGO}}', 'data:image/png;base64,'+base64.b64encode((ROOT/'logo or node.PNG').read_bytes()).decode())
fixture='<html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+''.join(read('web/'+f) for f in ['styles.css','console.css','run-tools.css','venture.css'])+'</style></head><body>'+brand_template+'<button id="runProjectBtn">Run</button><input id="screenshotMode" hidden><section id="visionConsole" hidden></section><script>'+code+'</script></body></html>'
settings={'model':'gpt-6-astra','maxOutputTokens':16000,'memoryEnabled':False,'runOptions':{'mode':'auto','effort':'auto','verbosity':'auto','webSearch':False,'codeInterpreter':True}}
shots=ROOT/'tests/venture-screenshots';shots.mkdir(exist_ok=True)
def run():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,**({'executable_path':os.environ['CHROMIUM_PATH']} if os.environ.get('CHROMIUM_PATH') else {}))
        try:
            for width in [int(value) for value in os.environ.get('VISION_TEST_WIDTHS', '390,1280').split(',')]:
                conversations=[dict(id='v-test-conversation-001',title='Cowling inspection report',settings=settings,revision=1,createdAt=1791320000,updatedAt=1791320000,boardProject=False)]
                runs=[dict(runId='run-001',status='completed',model='gpt-6-astra',message='Create an inspection report and save the HTML.',text='## Your inspection report\n\nThe measurements are organized by panel and location.\n\n[Download the report](sandbox:/mnt/data/report.html)',artifacts=[dict(id='a-001',name='report.html',mime='text/html',ready=True,size=50)],attachments=[],runOptions=settings['runOptions'],createdAt='2026-10-06T17:00:00Z',updatedAt='2026-10-06T17:01:00Z',sequence=2)]
                funding=dict(provider='estimate',status='available',fraction=.76,revision=1,updatedAt=1791320000,issues=[],liveMeterVersion=1)
                submitted=[];funding_posts=[];conversation_posts=[]
                def api(url,method,raw):
                    if url.endswith('/artifacts/a-001'):
                        return {'status':200,'type':'text/html','body':'<h1>Retained report</h1><script>parent.hacked=true</script>'}
                    path=url.split('?')[0];body=json.loads(raw or '{}');data={}
                    if path=='/health':data={'capabilities':{'ventureV1':True,'ventureV2':True}}
                    elif path=='/venture/models':data={'status':'available','models':[{'id':id} for id in ['gpt-6-astra','gpt-6.1-sol','gpt-6-sol','gpt-5.6-terra','gpt-6-luna','gpt-4.1','text-embedding-3-small']]}
                    elif path=='/venture/profile':data={'hasAvatar':False,'avatarVersion':None}
                    elif path=='/venture/preferences':data={'settings':body if method=='PUT' else settings}
                    elif path=='/venture/funding':
                        if method=='POST':
                            funding_posts.append(body);funding.update(fraction=1,revision=funding['revision']+1)
                        data=funding
                    elif path=='/venture/conversations':
                        if method=='POST':
                            conversation_posts.append(body)
                            new=dict(conversations[0],id=body['id'],title='New venture',settings=body['settings']);conversations.append(new);data={'conversation':new}
                        else:data={'conversations':conversations,'nextCursor':None}
                    elif path.startswith('/venture/conversations/'):
                        cid=path.split('/')[-1];item=next(c for c in conversations if c['id']==cid)
                        if method=='PATCH':
                            item.update({k:v for k,v in body.items() if k!='revision'});item['revision']+=1
                        data={'conversation':item,'runs':runs if cid=='v-test-conversation-001' else [],'cursor':1791320060,'nextCursor':None}
                    elif path.endswith('/runs') and method=='POST':
                        submitted.append(raw);data=dict(runs[0],runId='run-002',status='queued',text='',artifacts=[],clientRequestId='accepted')
                    else:return {'status':404,'type':'application/json','body':json.dumps({'error':'Unexpected fixture request '+path})}
                    return {'status':202 if method=='POST' and path.endswith('/runs') else 200,'type':'application/json','body':json.dumps(data)}
                context=browser.new_context(viewport={'width':width,'height':844},accept_downloads=True)
                context.route('**/*',lambda r:r.abort());p=context.new_page();p.expose_function('ventureTestAPI',api);errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
                p.set_content(fixture,wait_until='load');assert not errors,errors
                assert p.evaluate("plainDictationText('[00:00:01.000] Alpha.\\n[00:00:03.500] Beta.')")=='Alpha. Beta.'
                p.locator('#runProjectBtn').click();p.wait_for_timeout(400)
                assert p.locator('#visionVenture').is_visible()
                assert p.locator('.venture-monocle image').count()>=2
                assert p.locator('body > svg.vision-header-head').count()==0, 'Source artwork must remain inert'
                assert p.locator('.venture-brand-fallback').count()==0, 'Real artwork was not cloned'
                assert 'Vision Venture' not in p.locator('#visionVenture').inner_text()
                if width<761:p.locator('#ventureHistoryToggle').click()
                p.locator('[data-conversation="v-test-conversation-001"]').first.click();p.wait_for_timeout(200)
                assert 'Your inspection report' in p.locator('#ventureTurns').inner_text()
                assert p.evaluate('testState().board')=='Unchanged board'
                # Opening history/settings must retain explicit saved opt-outs.
                assert p.evaluate('testState().settings.runOptions.webSearch') is False
                assert p.evaluate('testState().settings.runOptions.codeInterpreter') is True
                assert p.evaluate('testState().settings.memoryEnabled') is False
                p.screenshot(path=str(shots/f'venture-{width}.png'))
                p.locator('#ventureSettingsToggle').click();p.wait_for_timeout(2200)
                assert p.locator('#ventureSettings').is_visible(),'Settings closed automatically'
                # The settings dialog should fit an actual mobile Safari viewport.
                assert not p.locator('#ventureSettings').get_by_text('Set your course').count()
                assert p.locator('.venture-feature-grid label').count()==3
                assert p.evaluate('ventureSettings(venture.settings).memoryEnabled') is False
                assert p.evaluate('ventureSettings(venture.settings).runOptions.webSearch') is False
                assert p.evaluate('ventureSettings().runOptions.codeInterpreter') is True
                if width<761:
                    p.set_viewport_size({'width':width,'height':640})
                    metrics=p.locator('#ventureSettings').evaluate('(el)=>({scroll:el.scrollHeight,client:el.clientHeight,width:el.scrollWidth,inner:el.clientWidth})')
                    assert metrics['scroll']<=metrics['client']+1, f'Mobile settings require vertical scrolling: {metrics}'
                    assert metrics['width']<=metrics['inner']+1, f'Mobile settings overflow horizontally: {metrics}'
                    p.set_viewport_size({'width':width,'height':844})
                p.locator('#ventureModel').click();p.wait_for_timeout(2200)
                assert p.locator('#ventureSettings').is_visible(),'Settings closed while choosing a model'
                assert p.locator('input#ventureModel').count()==0
                assert p.evaluate('VENTURE_DEFAULTS.model')=='gpt-6.3-astra'
                assert p.evaluate('testState().settings.model')=='gpt-6-astra','Saved model choice was not retained'
                assert p.locator('.venture-model-group').first.locator('.venture-model-name').all_inner_texts()==['Astra Pro','Astra','6.1 Sol','Sol','Terra','Luna']
                assert p.locator('#ventureMaxTokens').get_attribute('type')=='range'
                assert p.locator('#ventureMaxTokens').get_attribute('max')=='128000'
                assert p.locator('#ventureMaxTokensEnd').inner_text()=='128,000'
                assert p.locator('#ventureMaxTokensValue').inner_text()=='16,000'
                assert p.locator('#ventureProRow').is_hidden()
                p.locator('[data-model="gpt-6-astra"][data-mode="pro"]').click()
                assert p.locator('#ventureModelLabel').inner_text()=='Astra Pro'
                assert p.evaluate('testState().settings.model')=='gpt-6-astra'
                assert p.evaluate('testState().settings.runOptions.mode')=='pro'
                assert p.locator('#ventureProRow').is_hidden()
                p.locator('#ventureModel').click();p.locator('[data-model="gpt-6.1-sol"]').click()
                assert p.locator('#ventureModelLabel').inner_text()=='6.1 Sol'
                assert p.locator('#ventureProRow').is_visible()
                p.locator('#venturePro').check()
                assert p.evaluate('testState().settings.runOptions.mode')=='pro'
                p.locator('#venturePro').uncheck()
                p.locator('#ventureModel').click()
                assert p.locator('[data-model="text-embedding-3-small"]').is_disabled()
                p.locator('[data-model="gpt-6-astra"][data-mode="standard"]').click()
                assert p.locator('#ventureModelLabel').inner_text()=='Astra'
                p.locator('#ventureModel').click()
                p.screenshot(path=str(shots/f'venture-models-{width}.png'))
                p.keyboard.press('End');assert p.locator('[data-model="gpt-4.1"]').evaluate('(el)=>el===document.activeElement')
                p.keyboard.press('Escape');assert p.locator('#ventureModelsPanel').is_hidden()
                p.locator('#ventureMaxTokens').fill('128000');assert p.locator('#ventureMaxTokensValue').inner_text()=='128,000'
                p.locator('#ventureModel').click();p.locator('[data-model="gpt-4.1"]').click()
                assert p.locator('#ventureMaxTokens').get_attribute('max')=='32768'
                assert p.locator('#ventureMaxTokens').input_value()=='32768'
                assert p.locator('#ventureMaxTokensEnd').inner_text()=='32,768'
                p.locator('#ventureModel').click();p.locator('[data-model="gpt-6-astra"][data-mode="standard"]').click()
                assert p.locator('#ventureMaxTokens').get_attribute('max')=='128000'
                assert p.locator('#ventureMaxTokensEnd').inner_text()=='128,000'
                p.locator('#ventureMemory').check()
                p.locator('#ventureVerbosity').fill('3');p.locator('#ventureSettingsClose').click();p.wait_for_timeout(800)
                assert p.evaluate('testState().settings.runOptions.verbosity')=='high'
                assert p.evaluate('testState().settings.memoryEnabled') is True
                p.locator('#ventureAvatar').click();assert 'Estimated API balance' in p.locator('#ventureAccount').inner_text()
                assert '$' not in p.locator('#ventureAccount').inner_text()
                assert p.locator('#ventureBattery').get_attribute('aria-valuenow')=='76'
                assert p.locator('#ventureFundingPercent').inner_text()=='76.0% remaining'
                # Change the server fixture while the menu stays open. No user
                # click, conversation update or completed response triggers this.
                funding.update(fraction=.975,activeRuns=1,usage=dict(inputTokens=1234,outputTokens=567,models=['gpt-5.6-terra'],scope='active',kind='live-estimate'))
                p.wait_for_function("document.getElementById('ventureFundingPercent').textContent==='97.5% remaining'")
                assert p.locator('#ventureFundingStatus').inner_text()=='Live estimate'
                assert 'Terra' in p.locator('#ventureFundingUsage').inner_text()
                funding['fraction']=.97499
                p.wait_for_function("document.getElementById('ventureFundingPercent').textContent==='97.499% remaining'")
                assert abs(float(p.locator('#ventureBattery').get_attribute('aria-valuenow'))-97.499)<.00001
                p.screenshot(path=str(shots/f'venture-live-funding-{width}.png'))
                funding.update(activeRuns=0,usage=None)
                p.locator('#ventureCalibrate').click();p.locator('#ventureBalanceAmount').fill('25');p.locator('#ventureBalanceForm [type=submit]').click();p.wait_for_timeout(200)
                assert p.locator('#ventureBattery').get_attribute('aria-valuenow')=='100',p.locator('#ventureBalanceStatus').inner_text()
                assert funding_posts[-1]['kind']=='set'
                assert p.locator('#ventureBalanceKind').count()==0
                p.locator('#ventureAddFunding').evaluate("el=>el.addEventListener('click',e=>e.preventDefault(),{once:true})")
                p.locator('#ventureAddFunding').click()
                assert p.locator('#ventureBalanceDialog').is_visible()
                assert len(funding_posts)==1,'Opening billing must not credit the meter'
                p.locator('#ventureBalanceAmount').fill('5');p.locator('#ventureBalanceSubmit').click();p.wait_for_timeout(200)
                assert funding_posts[-1]['kind']=='add'
                assert funding_posts[-1]['amount']=='5'
                assert len(funding_posts)==2
                p.locator('#ventureAccountClose').click()
                # Original file link routes to the authorized retained server copy.
                with p.expect_download() as inline:p.locator('.console-artifact-link').click()
                assert inline.value.suggested_filename=='report.html'
                assert b'Retained report' in inline.value.path().read_bytes()
                p.locator('.venture-file-card [data-v-action="preview"]').click();p.wait_for_timeout(100)
                assert p.frame_locator('#consolePreviewBody iframe').locator('h1').inner_text()=='Retained report'
                assert p.locator('#consolePreviewBody iframe').get_attribute('sandbox')==''
                assert not p.evaluate('!!window.hacked')
                with p.expect_download() as dl:p.locator('#consolePreviewDownload').click()
                assert dl.value.suggested_filename=='report.html'
                p.locator('#consolePreviewClose').click()
                if width<761:p.locator('#ventureHistoryToggle').click()
                p.locator('[data-rename="v-test-conversation-001"]').click();p.locator('#ventureRenameValue').fill('My adventure');p.locator('#ventureRenameForm [type=submit]').click();p.wait_for_timeout(200)
                assert p.locator('#ventureTitle').inner_text()=='My adventure'
                if width<761:p.locator('#ventureHistoryClose').click()
                assert p.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
                p.locator('#ventureNewCompact').click();p.wait_for_timeout(150)
                assert not conversation_posts,'New venture must not save an empty conversation'
                assert p.evaluate('testState().current') is None
                p.evaluate('testSignOut()');assert not p.locator('#visionVenture').is_visible()
                assert p.locator('#ventureTurns').inner_text()==''
                assert not errors,errors
                context.close()
            print('Venture: history, rename, model settings, persistent settings, calibration, durable download, sandbox isolation and account reset passed at '+os.environ.get('VISION_TEST_WIDTHS', '390,1280')+'px.')
        finally:browser.close()

if __name__=='__main__':run()
