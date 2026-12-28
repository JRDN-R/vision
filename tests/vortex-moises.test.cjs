// Actual Vortex modules with deterministic DOM/auth fixtures. Native sharing
// and shortcut launching are mocked; installed Moises/iOS still needs a device.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {randomUUID} = require('node:crypto');
const ROOT = path.resolve(__dirname, '..');
const BACKEND = 'https://desktop-vjt2br2.tail385c9d.ts.net';
const LIMIT = 32 * 1024 * 1024;
const tick = () => new Promise(resolve => setImmediate(resolve));

function element() {
  const attributes = new Map(), classes = new Set();
  return {hidden:false, disabled:false, textContent:'', value:'', dataset:{}, children:[], style:{},
    classList:{toggle(name,on) { if (on) classes.add(name); else classes.delete(name); }, add:name=>classes.add(name), remove:name=>classes.delete(name)},
    setAttribute:(k,v)=>attributes.set(k,v), getAttribute:k=>attributes.get(k) ?? null, removeAttribute:k=>attributes.delete(k),
    addEventListener() {}, remove() {}, click() {}, showModal() { this.open = true; }, close() { this.open = false; },
    replaceChildren(...children) { this.children = children; }, append(...children) { this.children.push(...children); }};
}
function harness({ios=false, configured=false, storage=new Map()}={}) {
  let identity = {uid:'alice'}, epoch = 1, serial = 0, handler = async () => new Blob(['media'], {type:'application/octet-stream'});
  let ticketHandler = async route => ({url:BACKEND+'/api'+route.replace('/ticket','/file')+'?ticket=fixture',expiresAt:Date.now()/1000+300});
  const elements = new Map(), calls = [], shared = [], saved = [], launched = [];
  if (configured) storage.set('vortex:moises-shortcut:v1','ready');
  const node = id => { if (!elements.has(id)) elements.set(id, element()); return elements.get(id); };
  const document = {hidden:false, getElementById:node, querySelector:()=>null, querySelectorAll:()=>[], addEventListener() {}, body:element(), createElement:element};
  const sandbox = {URL, Blob, File, atob, AbortController, crypto:{randomUUID}, document,
    navigator:{userAgent:ios?'iPhone':'',canShare:()=>true, share:async data=>shared.push(data)}, matchMedia:()=>({matches:true,addEventListener(){}}),
    setTimeout:()=>1, clearTimeout() {}, request:async (route, options={}) => {
      calls.push({route, options});
      if (options.binary) return handler(route, options);
      if (route === '/vortex/capabilities') return {videoFormats:['mp4','mov'], audioFormats:['m4a','mp3','wav']};
      if (route === '/vortex/jobs' && options.method === 'POST') return {id:'queued-'+(++serial), status:'queued', ...options.body};
      if (route.endsWith('/ticket')) return ticketHandler(route, options);
      throw new Error('Unexpected request: '+route);
    }, user:()=>identity, accountEpoch:()=>epoch, initAuth:()=>new Promise(()=>{}), authError:error=>error.message,
    signOut:async()=>{}, BACKEND, fetch:async()=>({ok:false}), sessionStorage:{getItem:()=>null,setItem(){}},
    localStorage:{getItem:key=>storage.get(key),setItem:(key,value)=>storage.set(key,value)},console};
  sandbox.window = {addEventListener() {},location:{assign:url=>launched.push(url)}};
  const context = vm.createContext(sandbox);
  // Auth is supplied by this fixture; load the real side-effect dependency
  // before executing the module body in Node's script-only VM.
  vm.runInContext(fs.readFileSync(path.join(ROOT,'web/mobile-menu-swipe.js'),'utf8'), context);
  vm.runInContext(fs.readFileSync(path.join(ROOT,'web/vortex-post.js'),'utf8'), context);
  const source = fs.readFileSync(path.join(ROOT,'web/vortex/app.js'),'utf8').replace(/^import .*;\r?\n/gm, '');
  vm.runInContext(source, context);
  vm.runInContext('triggerBrowserSave = (url, filename) => fixtureSaved.push({url, filename});', Object.assign(context,{fixtureSaved:saved}));
  const evaluate = source => vm.runInContext(source, context);
  function ready(ext='mp4', fields={}) {
    const media = {mediaType:['mp4','mov'].includes(ext)?'video':'audio',url:'https://example.test/media',title:'Fixture'};
    const job = {id:'ready-1',kind:'download',status:'complete',resultReady:true,size:5,filename:'fixture.'+ext,expiresAt:Date.now()/1000+86400,...fields};
    sandbox.fixtureMedia = media; sandbox.fixtureJob = job;
    evaluate("state.selected=fixtureMedia; state.jobs=[fixtureJob]; state.downloadMode=fixtureMedia.mediaType; state.videoFormat='mp4'; state.audioFormat='m4a'; state.readyDownload={key:currentDownloadKey(),url:BACKEND+'/api/vortex/jobs/'+fixtureJob.id+'/file?ticket=fixture',filename:fixtureJob.filename,expiresAt:Date.now()/1000+300}; renderDownloadStatus();");
    return job;
  }
  return {node,calls,shared,saved,launched,storage,sandbox,evaluate,ready,
    click:()=>evaluate('openInMoises()'),
    setBinary:fn=>{handler=fn;}, setTicket:fn=>{ticketHandler=fn;},
    switchAccount:uid=>{identity=uid?{uid}:null;epoch++;evaluate('renderDownloadStatus()');},
    binaryCalls:()=>calls.filter(call=>call.options.binary)};
}

// Complete a normal Download request through the same queue the website polls.
async function finishSafariVideo(h, ext='mp4', size=5) {
  h.ready(ext);
  h.sandbox.fixtureFormat = ext;
  h.evaluate('state.readyDownload=null; state.jobs=[]; state.videoFormat=fixtureFormat; downloadSelected()');
  await tick();
  const job = h.evaluate('state.jobs[0]');
  assert.equal(job.status, 'queued');
  assert.equal(job.downloadMode, 'video');
  Object.assign(job, {status:'complete', resultReady:true, filename:'fixture.'+ext, size, expiresAt:Date.now()/1000+86400});
  h.evaluate('checkAutoSaves()');
  await tick();
  assert.equal(h.saved.length, 0, 'completion should not send a video straight to Files');
  assert.equal(h.shared.length, 0, 'opening the Share Sheet requires a fresh tap');
  return job;
}

test('Safari prepares each video for Save Video and shares only the typed File on a fresh tap', async () => {
  for (const [ext, mime] of [['mp4','video/mp4'], ['mov','video/quicktime']]) {
    const h = harness({ios:true});
    if (ext === 'mov') Object.assign(h.sandbox.navigator, {userAgent:'Macintosh', platform:'MacIntel', maxTouchPoints:5});
    const job = await finishSafariVideo(h, ext);
    assert.equal(h.node('downloadLabel').textContent, 'Save to Photos');
    assert.equal(h.binaryCalls().length, 1);
    assert.equal(h.binaryCalls()[0].route, '/vortex/jobs/'+job.id+'/file');
    h.evaluate('downloadSelected()');
    assert.equal(h.shared.length, 1, 'share should run synchronously in the tap handler');
    const payload = h.shared[0];
    assert.deepEqual(Object.keys(payload), ['files']);
    assert.equal(payload.files.length, 1);
    const file = payload.files[0];
    assert.ok(file instanceof File);
    assert.equal(file.name, job.filename);
    assert.equal(file.type, mime);
    assert.equal(await file.text(), 'media');
    assert.equal(h.saved.length, 0);
    assert.equal(h.binaryCalls().length, 1);
  }
});

test('cancelling the iPhone video Share Sheet never starts a Files download', async () => {
  const h = harness({ios:true});
  await finishSafariVideo(h);
  let attempts = 0;
  h.sandbox.navigator.share = async () => {
    attempts++;
    throw Object.assign(new Error('Cancelled'), {name:'AbortError'});
  };
  h.evaluate('downloadSelected()');
  await tick();
  assert.equal(attempts, 1);
  assert.equal(h.saved.length, 0);
  assert.equal(h.node('downloadButton').disabled, false);
});

test('Safari discards a late video response after sign-out', async () => {
  const h = harness({ios:true});
  let release;
  h.setBinary(() => new Promise(resolve => { release = resolve; }));
  await finishSafariVideo(h);
  assert.equal(typeof release, 'function');
  h.sandbox.location = {replace() {}};
  h.sandbox.document.querySelector = selector => selector === '.topbar' ? element() : null;
  h.switchAccount(null);
  await h.evaluate('accountChanged(null)');
  release(new Blob(['media']));
  await tick();
  assert.equal(h.evaluate('state.readyDownload'), null);
  assert.equal(h.node('downloadFallback').hidden, true);
  assert.equal(h.node('downloadStatus').hidden, true);
  assert.equal(h.saved.length, 0);
  assert.equal(h.shared.length, 0);
});

test('Safari keeps video sharing opt-in if the device rejects a file or the response exceeds the size cap', async () => {
  for (const reason of ['unsupported', 'too large']) {
    const h = harness({ios:true});
    if (reason === 'unsupported') h.sandbox.navigator.canShare = () => false;
    else h.setBinary(async () => ({size:LIMIT+1}));
    await finishSafariVideo(h);
    assert.equal(h.node('downloadLabel').textContent, 'Video options');
    assert.equal(h.node('downloadFallback').hidden, false);
    assert.equal(h.node('downloadFallback').textContent, 'Save to Files');
    assert.equal(h.evaluate('state.readyDownload.photoFile'), null);
  }
});

test('Safari offers an explicit file link for oversized video without fetching or auto-saving it', async () => {
  const h = harness({ios:true});
  const job = await finishSafariVideo(h, 'mp4', LIMIT+1);
  assert.equal(h.binaryCalls().length, 0);
  const fallback = h.node('downloadFallback');
  assert.equal(fallback.hidden, false);
  assert.equal(fallback.textContent, 'Save to Files');
  assert.equal(fallback.download, job.filename);
  assert.equal(fallback.href, BACKEND+'/api/vortex/jobs/'+job.id+'/file?ticket=fixture');
  assert.equal(h.node('downloadLabel').textContent, 'Video options');
  h.evaluate('downloadSelected()');
  await tick();
  assert.equal(h.node('actionDialog').open, true);
  assert.equal(h.saved.length, 0);
  assert.equal(h.binaryCalls().length, 0);
});

test('each Vortex audio/video format hands off a File with an explicit MIME type on a fresh tap', async () => {
  for (const [ext,type] of Object.entries({mp4:'video/mp4',mov:'video/quicktime',m4a:'audio/mp4',mp3:'audio/mpeg',wav:'audio/wav'})) {
    const h = harness(); h.ready(ext);
    await h.click();
    assert.equal(h.shared.length, 0);
    assert.equal(h.node('moisesOpenButton').disabled, false);
    assert.match(h.node('moisesStatus').textContent,/Ready/);
    await h.click();
    assert.equal(h.shared.length, 1);
    const data = h.shared[0];
    assert.deepEqual(Object.keys(data), ['files']);
    assert.equal(data.files[0].name, 'fixture.'+ext);
    assert.equal(data.files[0].type, type);
    assert.equal(data.files[0].size, 5);
    assert.equal(h.binaryCalls().length, 1);
    assert.equal(h.binaryCalls()[0].route, '/vortex/jobs/ready-1/file');
    assert.equal(h.binaryCalls()[0].options.timeout, 90000);
    assert.equal(h.evaluate('state.moisesPrepared'), null);
  }
});

test('iOS setup is required once, persists only the preference, and never starts an export or app itself', async () => {
  const h = harness({ios:true}); h.ready('mp3'); await h.click();
  assert.equal(h.node('moisesSetupDialog').open,true);
  assert.equal(h.node('moisesSetupButton').hidden,false);
  assert.equal(h.calls.length,0); assert.equal(h.launched.length,0);
  h.node('moisesSetupDone').onclick();
  assert.equal(h.node('moisesSetupDialog').open,false);
  assert.deepEqual([...h.storage],[['vortex:moises-shortcut:v1','ready']]);
  assert.equal(h.launched.length,0);
  const next = harness({ios:true,storage:h.storage}); next.ready('mp3'); await next.click();
  assert.equal(next.launched.length,1);
  assert.equal(next.node('moisesSetupDialog').open,undefined);
});

test('iPhone and desktop-mode iPad dispatch the scoped URL synchronously without sharing, fetching bytes, or a page size cap', async () => {
  for (const ipad of [false,true]) {
    const h = harness({ios:!ipad,configured:true});
    if (ipad) Object.assign(h.sandbox.navigator,{userAgent:'Macintosh',platform:'MacIntel',maxTouchPoints:5});
    h.ready('mp3',{size:LIMIT+1});
    h.sandbox.navigator.share = undefined;
    const pending = h.click();
    assert.equal(h.launched.length,1,'launch must happen before awaiting a network response');
    await pending;
    const url = new URL(h.launched[0]);
    assert.equal(url.protocol,'shortcuts:'); assert.equal(url.host,'run-shortcut');
    assert.deepEqual([...url.searchParams],[['name','Vortex to Moises'],['input','text'],['text',BACKEND+'/api/vortex/jobs/ready-1/file?ticket=fixture']]);
    assert.equal(h.calls.length,0); assert.equal(h.shared.length,0); assert.equal(h.saved.length,0);
  }
});

test('iOS reuses the export queue but never launches Shortcuts from background completion', async () => {
  const h = harness({ios:true,configured:true}); h.ready('mp3'); h.evaluate('state.readyDownload=null');
  await h.click(); await h.click(); await tick();
  assert.equal(h.calls.filter(call=>call.route==='/vortex/jobs').length,1);
  h.evaluate("Object.assign(state.jobs[0],{status:'complete',resultReady:true,filename:'fixture.mp3',size:5,expiresAt:Date.now()/1000+86400}); checkAutoSaves();");
  await tick();
  assert.equal(h.saved.length,0); assert.equal(h.launched.length,0); assert.equal(h.binaryCalls().length,0);
  assert.match(h.node('moisesStatus').textContent,/run your shortcut/);
  await h.click(); assert.equal(h.launched.length,1);
});

test('iOS refreshes expiring tickets once and waits for another tap before launching', async () => {
  const h = harness({ios:true,configured:true}); h.ready('mp3'); h.evaluate('state.readyDownload.expiresAt=Date.now()/1000+30');
  let release;
  h.setTicket(()=>new Promise(resolve=>release=resolve));
  const pending = h.click(); await h.click();
  assert.equal(h.calls.length,1); assert.equal(h.calls[0].route,'/vortex/jobs/ready-1/ticket');
  assert.equal(h.calls[0].options.method,'POST'); assert.equal(h.node('moisesOpenButton').disabled,true);
  release({url:BACKEND+'/api/vortex/jobs/ready-1/file?ticket=renewed_token.sig',expiresAt:Date.now()/1000+300});
  await pending;
  assert.equal(h.launched.length,0); assert.equal(h.node('moisesOpenButton').disabled,false);
  assert.match(h.node('moisesStatus').textContent,/Ready\. Tap/);
  await h.click(); assert.equal(h.launched.length,1);
  assert.equal(new URL(h.launched[0]).searchParams.get('text'),BACKEND+'/api/vortex/jobs/ready-1/file?ticket=renewed_token.sig');
  assert.equal(h.calls.length,1);
});

test('iOS rejects unsafe URLs, unavailable results, and failed refreshes without launching or stranding the button', async () => {
  const file = BACKEND+'/api/vortex/jobs/ready-1/file';
  for (const url of [file,file+'?ticket=',file+'?ticket=a&ticket=b',file+'?ticket=a&token=secret',file+'?ticket=a#fragment',
    file+'?ticket='+encodeURIComponent('a&b'),file.replace('https:','http:')+'?ticket=a',
    file.replace('https://','https://user:password@')+'?ticket=a',
    'https://example.test/api/vortex/jobs/ready-1/file?ticket=a',BACKEND+'/api/vortex/jobs/missing/file?ticket=a']) {
    const h = harness({ios:true,configured:true}); h.ready('mp3'); h.sandbox.fixtureURL=url;
    h.evaluate('state.readyDownload.url=fixtureURL'); await h.click();
    assert.equal(h.launched.length,0); assert.equal(h.calls.length,0);
    assert.equal(h.node('moisesOpenButton').disabled,false); assert.ok(h.node('moisesStatus').textContent);
  }
  for (const fields of [{size:0},{size:Infinity},{status:'expired'},{resultReady:false},{kind:'inspect'},{expiresAt:1},{filename:'file.zip'}]) {
    const h = harness({ios:true,configured:true}); h.ready('mp3',fields); await h.click();
    assert.equal(h.launched.length,0); assert.equal(h.calls.length,0);
  }
  for (const response of [new Error('offline'),{url:file+'?ticket=a',expiresAt:Date.now()/1000+30},
    {url:'https://example.test/file?ticket=a',expiresAt:Date.now()/1000+300}]) {
    const h = harness({ios:true,configured:true}); h.ready('mp3'); h.evaluate('state.readyDownload.expiresAt=1');
    h.setTicket(async()=>{if(response instanceof Error)throw response;return response;});
    await h.click(); assert.equal(h.launched.length,0); assert.equal(h.node('moisesOpenButton').disabled,false);
    assert.equal(h.node('moisesOpenButton').getAttribute('aria-busy'),null);
    assert.equal(h.evaluate('state.readyDownload.expiresAt'),1);
  }
});

test('iOS ticket refresh aborts across account, selection and result changes and ignores late responses', async () => {
  for (const change of [h=>h.switchAccount('bob'),h=>h.switchAccount('alice'),h=>h.switchAccount(null),
    h=>h.evaluate("discardQueuedDownload(); state.selected.url='https://example.test/other'; renderDownloadStatus(); state.selected.url='https://example.test/media'; renderDownloadStatus()"),
    h=>h.evaluate("state.jobs[0].resultReady=false; renderDownloadStatus()")]) {
    const h = harness({ios:true,configured:true}); h.ready('mp3'); h.evaluate('state.readyDownload.expiresAt=1');
    let release, signal;
    h.setTicket((_,options)=>{signal=options.signal;return new Promise(resolve=>release=resolve);});
    const pending=h.click(); change(h); assert.equal(signal.aborted,true);
    release({url:BACKEND+'/api/vortex/jobs/ready-1/file?ticket=stale',expiresAt:Date.now()/1000+300});
    await pending;
    assert.equal(h.launched.length,0); assert.equal(h.evaluate('state.moisesShortcutRequest'),null);
    assert.equal(h.node('moisesStatus').textContent,''); assert.equal(h.node('moisesOpenButton').disabled,false);
    assert.ok(!h.evaluate('state.readyDownload?.url.includes("stale")'));
  }
});

test('a blocked shortcut launch leaves setup help and manual saving available', async () => {
  const h = harness({ios:true,configured:true}); h.ready('mp3');
  h.sandbox.window.location.assign=()=>{throw new Error('blocked');};
  await h.click(); assert.match(h.node('moisesStatus').textContent,/Could not open Shortcuts/);
  assert.equal(h.node('moisesOpenButton').disabled,false);
  assert.equal(h.node('moisesSetupButton').hidden,false); assert.equal(h.node('downloadFallback').hidden,false);
});

test('Moises uses the existing queue once, skips automatic saves, and allows an explicit Download upgrade', async () => {
  for (const upgrade of [false,true]) {
    const h = harness(); h.ready(); h.evaluate('state.readyDownload=null');
    await h.click(); await h.click(); await tick();
    assert.equal(h.calls.filter(call=>call.route==='/vortex/jobs').length,1);
    assert.equal(h.binaryCalls().length,0);
    if (upgrade) h.evaluate('downloadSelected()');
    h.evaluate("Object.assign(state.jobs[0],{status:'complete',resultReady:true,filename:'fixture.mp4',size:5,expiresAt:Date.now()/1000+86400}); checkAutoSaves();");
    await tick();
    assert.equal(h.saved.length,upgrade?1:0);
    assert.equal(h.shared.length,0);
    assert.equal(h.calls.filter(call=>call.route.endsWith('/ticket')).length,1);
    h.evaluate('checkAutoSaves()'); await tick();
    assert.equal(h.saved.length,upgrade?1:0);
    await h.click(); await h.click();
    assert.equal(h.shared.length,1);
    h.evaluate('downloadSelected()');
    assert.equal(h.saved.length,upgrade?2:1);
  }
});

test('unsupported sharing and image/gallery selections do not retrieve files', async () => {
  const h = harness(); h.ready(); h.sandbox.navigator.share = undefined;
  await h.click(); assert.equal(h.binaryCalls().length,0); assert.match(h.node('moisesStatus').textContent,/Save to Files/);
  for (const kind of ['image','gallery']) {
    h.evaluate(`state.selected.mediaType='${kind}'; renderDownloadStatus()`);
    assert.equal(h.node('moisesOpenButton').hidden,true);
    await h.click(); assert.equal(h.binaryCalls().length,0);
  }
});

test('invalid size metadata and unavailable results are rejected before fetching', async () => {
  for (const fields of [{size:0},{size:-1},{size:LIMIT+1},{size:NaN},{size:Infinity},{status:'expired'},{resultReady:false},{kind:'inspect'},{expiresAt:1}]) {
    const h = harness(); h.ready('mp4',fields); await h.click();
    assert.equal(h.binaryCalls().length,0); assert.equal(h.shared.length,0);
  }
});

test('received bytes, formats, and browser file capability are checked', async () => {
  for (const blob of [{size:LIMIT+1},new Blob([])]) {
    const h = harness(); h.ready(); h.setBinary(async()=>blob); await h.click();
    assert.equal(h.shared.length,0); assert.equal(h.evaluate('state.moisesPrepared'),null);
    assert.equal(h.node('moisesOpenButton').disabled,false); assert.match(h.node('moisesStatus').textContent,/32 MB/);
  }
  const atLimit = harness(); atLimit.ready('mp4',{size:LIMIT}); await atLimit.click(); assert.ok(atLimit.evaluate('state.moisesPrepared'));
  const unsupported = harness(); unsupported.ready(); unsupported.sandbox.navigator.canShare=()=>false; await unsupported.click();
  assert.equal(unsupported.evaluate('state.moisesPrepared'),null); assert.match(unsupported.node('moisesStatus').textContent,/cannot share/);
  const wrongFormat = harness(); wrongFormat.ready('zip'); await wrongFormat.click(); assert.equal(wrongFormat.evaluate('state.moisesPrepared'),null);
});

test('foreign, credential-bearing, mismatched, and malformed secure URLs cannot be fetched', async () => {
  for (const url of ['https://example.test/api/vortex/jobs/ready-1/file',BACKEND.replace('https://','https://user:password@')+'/api/vortex/jobs/ready-1/file',BACKEND+'/api/vortex/jobs/missing/file',BACKEND+'/api/vortex/jobs/ready-1/other','http://[bad']) {
    const h = harness(); h.ready(); h.sandbox.fixtureURL=url; h.evaluate('state.readyDownload.url=fixtureURL'); await h.click();
    assert.equal(h.binaryCalls().length,0); assert.equal(h.shared.length,0);
  }
});

test('an expired ticket still uses the authenticated completed job without re-exporting', async () => {
  const h = harness(); h.ready(); h.evaluate('state.readyDownload.expiresAt=1'); await h.click(); await h.click();
  assert.equal(h.binaryCalls().length,1); assert.equal(h.shared.length,1);
  assert.equal(h.calls.filter(call=>call.route==='/vortex/jobs').length,0);
});

test('preparation deduplicates taps and aborts when the selection changes, including A to B to A', async () => {
  const h = harness(); h.ready(); let release, signal;
  h.setBinary((_,options)=>{signal=options.signal;return new Promise(resolve=>release=resolve);});
  const pending=h.click(); await h.click(); assert.equal(h.binaryCalls().length,1); assert.equal(h.node('moisesOpenButton').disabled,true);
  h.evaluate("discardQueuedDownload(); state.selected.url='https://example.test/other'; renderDownloadStatus(); state.selected.url='https://example.test/media'; renderDownloadStatus()");
  assert.equal(signal.aborted,true); release(new Blob(['media'])); await pending;
  assert.equal(h.evaluate('state.moisesPrepared'),null); assert.equal(h.node('moisesOpenButton').disabled,false);
  assert.equal(h.node('moisesStatus').textContent,'');
});

test('late account responses and cached files cannot cross account epochs or selections', async () => {
  for (const uid of ['bob','alice',null]) {
    const h = harness(); h.ready(); let release, signal;
    h.setBinary((_,options)=>{signal=options.signal;return new Promise(resolve=>release=resolve);});
    const pending=h.click(); h.switchAccount(uid); assert.equal(signal.aborted,true); release(new Blob(['old file'])); await pending;
    assert.equal(h.evaluate('state.moisesPrepared'),null); assert.equal(h.shared.length,0); assert.equal(h.node('moisesStatus').textContent,'');
  }
  for (const change of ["state.audioFormat='mp3'", "state.videoFormat='mov'", "state.downloadMode='audio'", "state.quality='max'", "state.jobs=[]", "state.jobs[0].status='expired'", "state.jobs[0].resultReady=false"]) {
    const h = harness(); h.ready(); await h.click(); assert.ok(h.evaluate('state.moisesPrepared'));
    h.evaluate(change+'; renderDownloadStatus()'); assert.equal(h.evaluate('state.moisesPrepared'),null);
  }
});

test('share cancellation retries the prepared bytes and errors do not strand the control', async () => {
  for (const name of ['AbortError','NotAllowedError']) {
    const h = harness(); h.ready(); await h.click(); h.sandbox.navigator.share=async()=>{throw Object.assign(new Error('fixture'),{name});};
    await h.click(); assert.ok(h.evaluate('state.moisesPrepared')); assert.equal(h.node('moisesOpenButton').disabled,false);
    assert.equal(h.node('moisesOpenButton').getAttribute('aria-busy'),null);
    h.sandbox.navigator.share=async data=>h.shared.push(data); await h.click(); assert.equal(h.shared.length,1); assert.equal(h.binaryCalls().length,1);
  }
  const h = harness(); h.ready(); h.setBinary(async()=>{throw new Error('offline fixture');}); await h.click();
  assert.match(h.node('moisesStatus').textContent,/offline fixture/); assert.equal(h.node('moisesOpenButton').disabled,false);
});

test('the real auth request retains owner authorization and cancels its fetch with the handoff signal', async () => {
  const identity={uid:'alice',getIdToken:async()=> 'fixture-alice'}, auth={currentUser:identity,authStateReady:async()=>{}};
  const calls=[];
  const sandbox={URL,AbortController,setTimeout,clearTimeout,console,
    window:{VisionFirebaseSDK:{app:{getApps:()=>[],initializeApp:()=>({})},auth:{initializeAuth:()=>auth,useDeviceLanguage(){},onAuthStateChanged(){}}}},
    fetch:(_,options)=>{calls.push(options);return new Promise((_,reject)=>{if(options.signal.aborted)reject(Object.assign(new Error('aborted'),{name:'AbortError'}));else options.signal.addEventListener('abort',()=>reject(Object.assign(new Error('aborted'),{name:'AbortError'})),{once:true});});}};
  const context=vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(ROOT,'web/vortex/auth.js'),'utf8').replace(/^export /gm,''),context);
  await vm.runInContext('initAuth(()=>{})',context);
  const controller=new AbortController(); sandbox.fixtureSignal=controller.signal;
  const pending=vm.runInContext("request('/vortex/jobs/ready-1/file',{binary:true,timeout:90000,signal:fixtureSignal})",context);
  await tick(); assert.equal(calls.length,1);
  assert.equal(calls[0].headers.Authorization,'Bearer fixture-alice'); assert.equal(calls[0].credentials,'omit'); assert.equal(calls[0].cache,'no-store');
  controller.abort(); await assert.rejects(pending,/did not reply in time/); assert.equal(calls[0].signal.aborted,true);
});

test('a failed post offers the local viewer once, with no automatic authorization or public retry', async () => {
  const h = harness(), calls = [];
  h.sandbox.window.VisionNative = {openVortexPost:async url=>calls.push(url)};
  const url = 'https://www.facebook.com/share/v/abc123/';
  h.node('sourceInput').value = url;
  h.sandbox.receipt = {id:'lookup-post', input:url, status:'error', kind:'inspect', error:'The media website requires sign-in.'};
  h.evaluate("state.jobs=[receipt];rememberInspection(receipt.id,receipt.input);applyInspection()");
  const dialog = h.node('postDialog');
  assert.equal(dialog.open, true);
  assert.equal(h.node('openPost').href, url);
  assert.match(h.node('postDescription').textContent, /play the video/);
  assert.deepEqual(calls, []);
  let prevented = false;
  h.node('openPost').onclick({preventDefault(){prevented=true;}});
  assert.equal(prevented,true);
  assert.deepEqual(calls, [url]);
  dialog.close();
  h.evaluate('applyInspection()');
  assert.equal(dialog.open, false);
  h.node('postHelp').onclick();
  assert.equal(dialog.open, true);
  h.evaluate('clearPostHelp()');
  assert.equal(dialog.open, false);
  assert.equal(h.node('postHelp').hidden, true);
  h.node('sourceInput').value = 'https://www.instagram.com/reel/other/';
  h.evaluate("state.appliedInspect='';applyInspection()");
  assert.equal(dialog.open, false);
  assert.equal(h.calls.length, 0);
});

test('a failed native download can offer the original post without resubmitting a job', () => {
  const h = harness();
  const url = 'https://www.instagram.com/reel/abc/';
  h.ready(); h.sandbox.fixtureMedia.url = url;
  h.evaluate("state.nativePostJob={id:'ready-1',input:fixtureMedia.url,key:currentDownloadKey()}; fixtureJob.status='error';fixtureJob.error='Instagram requires a signed-in session';checkAutoSaves()");
  assert.equal(h.node('postDialog').open, true);
  assert.equal(h.node('openPost').href, url);
  h.node('postDialog').close();
  h.evaluate('checkAutoSaves()');
  assert.equal(h.node('postDialog').open, false);
  assert.equal(h.calls.length, 0);
});

test('a native failure replaces the acceptance notice and a later local save stays separate from the server job', async () => {
  const h = harness({ios:true}), checks = [], adoptions = [];
  h.sandbox.window.VisionNative = {isNative:true, adoptVortexJob:async id=>adoptions.push(id),
    checkInstagramPost:async url=>checks.push(url)};
  h.ready();
  h.sandbox.fixtureMedia.url = 'https://www.instagram.com/reel/abc/';
  h.evaluate("renderJobs=()=>{}; state.readyDownload=null; state.jobs=[]; downloadSelected()");
  await tick();
  const job = h.evaluate('state.jobs[0]');
  assert.match(h.node('notice').textContent,/Download accepted/);
  h.evaluate('downloadSelected()');
  await tick();
  assert.deepEqual(adoptions, [job.id]);
  job.status = 'error';
  job.error = 'The server could not start its Instagram browser.';
  h.evaluate('checkAutoSaves()');
  assert.equal(h.node('notice').textContent, job.error);
  assert.equal(h.node('postHelp').hidden, false);
  for (const [status, expected] of [['recovering', /Checking Instagram/], ['photos', /Saved to Photos/]]) {
    h.sandbox.window.VisionNative.vortexJobStatuses = async ids => {
      assert.deepEqual([...ids], [job.id]);
      return {[job.id]:status};
    };
    await h.evaluate('checkNativeTransfers()');
    assert.match(h.node('notice').textContent, expected);
    assert.match(h.evaluate('historyStatus(state.jobs[0])'), expected);
  }
  assert.equal(job.status, 'error');
  assert.equal(h.node('postHelp').hidden, true);
  assert.equal(h.calls.filter(call=>call.route==='/vortex/jobs').length, 1);
  assert.deepEqual(checks, []);
  assert.deepEqual(h.saved, []);
});

test('a watched iPhone save can finish while the server snapshot still says queued', async () => {
  const h = harness({ios:true});
  h.sandbox.window.VisionNative = {isNative:true, adoptVortexJob:async()=>{},
    vortexJobStatuses:async ids=>({[ids[0]]:'photos'})};
  h.ready();
  h.evaluate("renderJobs=()=>{}; state.readyDownload=null; state.jobs=[]; downloadSelected()");
  await tick();
  const job = h.evaluate('state.jobs[0]');
  job.status = 'queued';
  await h.evaluate('checkNativeTransfers()');
  assert.equal(job.status, 'queued');
  assert.equal(h.node('processing').hidden, true);
  assert.match(h.node('notice').textContent, /Saved to Photos/);
  assert.match(h.evaluate('historyStatus(state.jobs[0])'), /Saved to Photos/);
  await h.evaluate('openActions(state.jobs[0].id)');
  assert.equal(h.node('cancelJob').hidden, true);
  assert.equal(h.node('actionStatus').textContent, 'Saved to Photos on this iPhone.');
});

test('confirmed local outcomes take precedence in Actions without changing server history', async () => {
  for (const [status, text] of [['photosDenied', 'Allow Vision to add to Photos in Settings.'],
    ['photosRestricted', 'Photos access is restricted on this device.'], ['photos', 'Saved to Photos on this iPhone.']]) {
    const h = harness({ios:true});
    h.sandbox.window.VisionNative = {isNative:true, vortexJobStatuses:async ids=>({[ids[0]]:status})};
    const job = h.ready('mp4', {error:'The server could not start its Instagram browser.'});
    h.evaluate('renderJobs=()=>{}');
    await h.evaluate('checkNativeTransfers()');
    for (const server of ['complete','error']) {
      job.status = server;
      await h.evaluate('openActions(fixtureJob.id)');
      assert.ok(h.node('actionStatus').textContent.endsWith(text));
      assert.equal(h.node('postAction').hidden, true);
      assert.equal(job.status, server);
      assert.ok(job.error);
    }
  }
});

test('a bridge interruption does not let a second tap duplicate the native transfer', async () => {
  const h = harness({ios:true}), adoptions = [];
  h.sandbox.window.VisionNative = {isNative:true, adoptVortexJob:async id=>adoptions.push(id),
    vortexJobStatuses:async ()=>{ throw Error('Bridge interrupted'); }};
  h.ready();
  h.evaluate("renderJobs=()=>{}; state.readyDownload=null; state.jobs=[]; downloadSelected()");
  await tick();
  h.evaluate("state.jobs[0].status='complete'");
  await h.evaluate('checkNativeTransfers()');
  h.evaluate('downloadSelected()');
  await tick();
  assert.equal(adoptions.length, 1);
  assert.equal(h.calls.filter(call=>call.route==='/vortex/jobs').length, 1);
});

test('Download adopts an in-progress Moises job on iPhone without submitting or saving twice', async () => {
  const h = harness({ios:true}), adoptions = [];
  h.sandbox.window.VisionNative = {isNative:true, adoptVortexJob:async id=>adoptions.push(id)};
  h.ready();
  h.evaluate("renderJobs=()=>{}; state.readyDownload=null; state.jobs=[]");
  await h.click(); await tick();
  h.evaluate("downloadSelected(); downloadSelected()");
  await tick();
  h.evaluate("Object.assign(state.jobs[0],{status:'complete',resultReady:true}); checkAutoSaves()");
  await tick();
  assert.deepEqual(adoptions, ['queued-1']);
  assert.equal(h.calls.filter(c=>c.route==='/vortex/jobs').length, 1);
  assert.deepEqual(h.saved, []);
});

test('Download adopts a prepared Moises job on iPhone without a browser save', async () => {
  const h = harness({ios:true}), adoptions = [];
  h.sandbox.window.VisionNative = {isNative:true, adoptVortexJob:async id=>adoptions.push(id)};
  const job = h.ready();
  h.evaluate("renderJobs=()=>{}; Object.assign(state.readyDownload,{delivery:'moises',id:fixtureJob.id}); downloadSelected(); downloadSelected()");
  await tick();
  assert.deepEqual(adoptions, [job.id]);
  assert.deepEqual(h.calls, []);
  assert.deepEqual(h.saved, []);
});

test('only the exact relay startup error qualifies for an Instagram retry despite protected wording', async () => {
  const h = harness({ios:true}), checks = [];
  h.sandbox.window.VisionNative = {isNative:true,checkInstagramPost:async url=>{checks.push(url);return 'cancelled';}};
  const post = 'https://www.instagram.com/reel/abc/';
  const error = 'The server could not start its Instagram browser. The protected network relay failed its startup check.';
  for (const message of [error, error+' DRM: did not return this media.', 'Protected stream did not return this media.']) {
    h.sandbox.failure = message;
    await h.evaluate("offerPostHelp('https://www.instagram.com/reel/abc/',failure,true,true)");
  }
  assert.deepEqual(checks,[post]);
});

test('old iPhone responses cannot report a Photos save for a replacement account', async () => {
  const h = harness({ios:true});
  let release;
  h.sandbox.window.VisionNative = {isNative:true, vortexJobStatuses:()=>new Promise(resolve=>{release=resolve;})};
  const job = h.ready();
  h.evaluate("state.nativePostJob={id:fixtureJob.id,key:currentDownloadKey()}; checkAutoSaves()");
  assert.doesNotMatch(h.node('notice').textContent, /Saved to Photos|Download accepted/);
  h.switchAccount('bob');
  release({[job.id]:'photos'});
  await tick();
  assert.equal(h.evaluate('state.nativeStatuses.size'), 0);
  assert.doesNotMatch(h.node('notice').textContent, /Saved to Photos/);
});

test('iPhone browser handoff prefills only a post, never a signed playback URL or Vision token', () => {
  const h = harness({ios:true});
  const post = 'https://www.facebook.com/watch/?v=49';
  h.sandbox.input = post + '&fbclid=tracking';
  h.evaluate("offerPostHelp(input,'Sign in required',true)");
  const link = h.node('postInPhone');
  assert.equal(link.hidden, false);
  assert.equal(link.href, 'visionapp://downloads?post=' + encodeURIComponent(post));
  assert.match(h.node('postDescription').textContent, /Share → Vortex Safari/);
  assert.match(h.node('postDetails').textContent, /No Vision app needed/);
  assert.equal(h.node('postNativeOptions').open, false);
  assert.equal(h.node('openPost').hidden, true);
  assert.equal(h.node('openPost').onclick, null);
  assert.equal(h.calls.length, 0);
  h.evaluate('clearPostHelp()');
  assert.equal(link.hidden, true);
});

test('Safari only copies the sanitized post following a tap, with a manual fallback', async () => {
  const h = harness({ios:true}), copied = [];
  h.sandbox.navigator.clipboard = {writeText: async url=>copied.push(url)};
  const post = 'https://www.facebook.com/share/v/abc/';
  h.node('sourceInput').value = post + '?tracking=extra';
  h.evaluate('submitSource(true)');
  h.node('privateOptions').onclick();
  assert.deepEqual(copied, []);
  await h.node('copyPost').onclick();
  assert.deepEqual(copied, [post]);
  assert.equal(h.node('postCopyFallback').hidden, true);
  delete h.sandbox.navigator.clipboard;
  const fallback = h.node('postCopyFallback');
  fallback.focus = fallback.select = () => {};
  await h.node('copyPost').onclick();
  assert.equal(fallback.hidden, false);
  assert.equal(fallback.value, post);
  assert.equal(h.calls.length, 0);
  h.evaluate('clearPostHelp()');
  assert.equal(fallback.value, '');
  assert.equal(h.node('copyPost').onclick, null);
});

test('iPhone and iPad paste stays on Vortex and Enter looks up only the clean post', async () => {
  for (const [phone, post] of [[true, 'https://www.facebook.com/share/v/Abcd/'], [false, 'https://www.instagram.com/reel/xyz/']]) {
    const h = harness({ios:phone});
    if (!phone) Object.assign(h.sandbox.navigator, {userAgent:'Macintosh',platform:'MacIntel',maxTouchPoints:5});
    h.node('sourceInput').value = post + '?igsh=tracking';
    h.evaluate('submitSource(true)');
    assert.ok(!h.node('postDialog').open);
    assert.equal(h.node('postHint').hidden, false);
    assert.equal(h.calls.length, 0);
    assert.equal(h.launched.length, 0);
    h.node('sourceForm').onsubmit({preventDefault(){}});
    await tick();
    assert.ok(!h.node('postDialog').open);
    assert.equal(h.node('postHint').hidden, true);
    assert.equal(h.calls.length, 1);
    assert.equal(h.calls[0].options.body.input, post);
    assert.equal(h.calls[0].options.body.kind, 'inspect');
    assert.equal(h.node('sourceInput').value, post);
  }
});

test('an explicit private choice never launches the social app or queues a request', () => {
  for (const change of ['close','edit','account']) {
    const h = harness({ios:true});
    const url = 'https://facebook.com/watch/?v=123';
    h.node('sourceInput').value = url;
    h.evaluate('submitSource(true)');
    h.node('privateOptions').onclick();
    assert.ok(h.node('postDialog').open);
    assert.equal(h.node('openPost').hidden,true);
    assert.equal(h.node('postInPhone').href,'visionapp://downloads?post=' + encodeURIComponent(url));
    if (change === 'close') h.node('postDialog').close();
    if (change === 'edit') h.node('sourceInput').value = 'https://www.instagram.com/reel/zxc/';
    if (change === 'account') h.switchAccount('bob');
    let blocked = false;
    h.node('postInPhone').onclick({preventDefault(){ blocked = true; }});
    assert.equal(blocked, true);
    assert.equal(h.calls.length, 0);
    assert.equal(h.launched.length, 0);
  }
});

test('generic provider errors do not present a login dialog', () => {
  const h = harness({ios:true});
  h.evaluate("offerPostHelp('https://facebook.com/reel/123/', 'Vortex could not retrieve this media.', true)");
  assert.ok(!h.node('postDialog').open);
  assert.equal(h.node('postHelp').hidden, false);
  h.evaluate("offerPostHelp('https://facebook.com/reel/123/', 'The media website requires sign-in for this request.', true)");
  assert.ok(h.node('postDialog').open);
  assert.equal(h.node('openPost').hidden,true);
});

test('signed Meta videos stay in the browser on paste and manual submission', async () => {
  const info = btoa(JSON.stringify({vencode_tag:'xpv_progressive.FACEBOOK.sd'}));
  const files = [
    'https://video.test.fbcdn.net/v/movie.mp4?oh=a%2Bb%2Fc%3D&oe=FFFFFFFF&tag=sd&efg='+encodeURIComponent(info),
    'https://scontent-a.cdninstagram.com/video.MOV?token='+'a'.repeat(2600),
    'https://video.test.fbcdn.net/movie.m4v'
  ];
  for (const ios of [false,true]) for (const file of files) for (const pasted of [true,false]) {
    const h = harness({ios});
    h.node('sourceInput').value = file;
    h.evaluate('submitSource('+pasted+')');
    const dialog = h.node('localVideoDialog');
    assert.equal(dialog.open,true);
    assert.equal(h.node('sourceInput').value,'');
    assert.equal(h.node('localVideoLink').href,file);
    assert.match(h.node('localVideoInstructions').textContent,ios ? /hold/ : /Right-click/);
    h.sandbox.file = file;
    await assert.rejects(h.evaluate("submitJob('download', file)"), /browser/);
    assert.equal(h.calls.length,0);
    assert.equal(h.launched.length,0);
    h.evaluate('clearPostHelp()');
    assert.equal(dialog.open,false);
  }
});

test('invalid, partial, DASH and expired Meta addresses never become public jobs', async () => {
  const h = harness();
  const root = 'https://video.xx.fbcdn.net/';
  const dash = btoa(JSON.stringify({vencode_tag:'dash_h264'}));
  for (const file of [
    root+'clip.mp4?byte%73tart=0&byteend=993', root+'clip.mp4?range=0-32',
    root+'chunk42.mp4', root+'clip.mp4?tag=dash_h264', root+'clip.mp4?efg='+encodeURIComponent(dash),
    root+'clip.mp4?oe=00000001', root+'clip.mp4?bad=%', root+'clip.mp4#x',
    root+'clip.mp4?token='+'a'.repeat(8192), root+'video.mp4?byte_end=3',
    'https://user@video.fbcdn.net/file.mp4', 'https://video.fbcdn.net:444/file.mp4',
    'https://video.fbcdn.net.evil.invalid/a.mp4', 'https://video.fbcdn.net:x/a.mp4',
    'http://scontent.cdninstagram.com/v.mp4','https://scontent.cdninstagram.com/v.m3u8'
  ]) {
    h.node('sourceInput').value = file;
    h.evaluate('submitSource()');
    assert.ok(!h.node('localVideoDialog').open);
    assert.equal(h.node('sourceInput').value,'');
    assert.match(h.node('notice').textContent,/complete|expired/);
  }
  await tick();
  assert.equal(h.calls.length,0);
});

test('the existing explicit Instagram download wrapper still reaches its adapter unchanged', async () => {
  const h = harness();
  const file = 'https://scontent.cdninstagram.com/movie.mp4?oh=a%2Bb&oe=FFFFFFFF';
  const wrapper = 'https://dl.videodropper.app/?url='+encodeURIComponent(file);
  h.node('sourceInput').value = wrapper;
  h.evaluate('submitSource(true)');
  await tick();
  assert.equal(h.calls.length,1);
  assert.equal(h.calls[0].options.body.input,wrapper);
});

test('ordinary links, desktop and the native app keep automatic paste lookup', async () => {
  for (const mode of ['ordinary','desktop','native']) {
    const h = harness({ios:mode !== 'desktop'});
    if (mode === 'native') h.sandbox.window.VisionNative = {isNative:true};
    const source = mode === 'ordinary' ? 'https://example.org/video.mp4' : 'https://www.facebook.com/reel/123/';
    h.node('sourceInput').value = source;
    h.evaluate('submitSource(true)');
    await tick();
    assert.equal(h.calls.length, 1);
    assert.equal(h.calls[0].options.body.input, source);
    assert.ok(!h.node('postDialog').open);
  }
});

test('paired Safari explains the server lookup and keeps provider sign-in on the PC', async () => {
  const h = harness({ios:true});
  const post = 'https://www.facebook.com/share/v/clip/';
  h.node('sourceInput').value = post;
  h.evaluate("state.browserProfiles=['facebook'];submitSource(true)");
  assert.equal(h.calls.length, 0);
  assert.match(h.node('postLookupInfo').textContent,/saved Facebook browser/);
  assert.match(h.node('privateOptions').textContent,/Manage saved browser/);
  h.evaluate('submitSource()');
  await tick();
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0].options.body.input, post);
  assert.equal(h.calls[0].options.body.profileMedia, undefined);
  h.evaluate("offerPostHelp($('sourceInput').value,'Sign in again on the server PC.',true)");
  assert.equal(h.node('safariActions').hidden, true);
  assert.equal(h.node('openPost').hidden, true);
  assert.match(h.node('postDescription').textContent,/reconnect on the server PC/);
});
