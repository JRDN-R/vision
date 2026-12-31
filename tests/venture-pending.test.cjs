const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const test=require('node:test');

function fixture({persistentStorage=new Map()}={}){
 const storage=new Map(),elements=new Map();
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',hidden:true,disabled:false,textContent:'',innerHTML:'',classList:{toggle(){}},parentElement:{classList:{toggle(){}}},replaceChildren(){},focus(){}});return elements.get(id);};
 const c={console,Map,Set,FormData,Blob,File,URLSearchParams,AbortController,DOMException,crypto:require('node:crypto').webcrypto,
  $:element,sessionStorage:{getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},
  localStorage:{getItem:k=>persistentStorage.get(k)??null,setItem:(k,v)=>persistentStorage.set(k,v),removeItem:k=>persistentStorage.delete(k)},
  normalizeRunOptions:o=>o,
  accountUpdateGate(){},openVisionConsole(){},consoleArtifactBlob(){},
  clearTimeout(){},setTimeout(){},matchMedia:()=>({matches:false})};
 vm.createContext(c);
 vm.runInContext(fs.readFileSync('web/model-parameters.js','utf8').replace('/* VISION_PARAMETERS */ {}',fs.readFileSync('vision-pc/model-parameters.json','utf8')),c);
 vm.runInContext(fs.readFileSync('web/venture-models.js','utf8'),c);
 vm.runInContext(fs.readFileSync('web/venture-astra.js','utf8'),c);
 vm.runInContext(fs.readFileSync('web/venture-ultra.js','utf8'),c);
 vm.runInContext(fs.readFileSync('web/venture-uploads.js','utf8'),c);
 const source=fs.readFileSync('web/venture.js','utf8');
 assert.ok(source.includes('ventureInstall();$(\'runProjectBtn\').onclick=openVisionConsole;'));
 vm.runInContext(source.replace("ventureInstall();$('runProjectBtn').onclick=openVisionConsole;",'')+'\nglobalThis.state=venture;',c);
 Object.assign(c,{venturePaint(){c.venturePaintStatus();c.venturePaintAttachments();},ventureStopDictation(){},venturePaintModelPicker(){},ventureDictationBusy:()=>false,ventureIsLocal:()=>true,ventureLocalVisionReady:()=>false,escapeHTML:String,ventureSchedule(){}});
 Object.assign(c.state,{uid:'owner',epoch:1,selection:1,ready:true,current:{id:'old-conversation'},settings:{model:'qwen3.8-local',runOptions:{}}});
 c.element=element;c.storage=storage;c.persistentStorage=persistentStorage;
 c.restorePending=()=>{c.ventureRemember('pending-old-conversation',{cid:'old-conversation',clientRequestId:'original-request'});c.state.pending=c.ventureRecall('pending-old-conversation');};
 return c;
}

test('restored submission without upload gets a safe escape, not an automatic retry or erase',async()=>{
 const c=fixture();c.restorePending();let gets=0;
 c.ventureJSON=async(path,method)=>{assert.equal(path,'/projects/old-conversation/runs');assert.equal(method,undefined);gets++;return {runs:[]};};
 await c.ventureCheckPending();assert.equal(gets,1);
 assert.equal(c.state.pending.clientRequestId,'original-request');
 assert.match(c.state.notice,/no longer has its upload/);
 assert.equal(c.element('venturePendingNew').hidden,false);
 c.ventureAddFiles([{name:'photo.jpg',size:20}]);assert.equal(c.state.files.length,0);
 assert.match(c.state.notice,/Start new venture/);
 await c.ventureNew();
 assert.equal(c.state.pending,null);assert.equal(c.state.current,null);
 assert.equal(c.ventureRecall('pending-old-conversation').clientRequestId,'original-request','old request remains recoverable if accepted late');
 c.ventureAddFiles([{name:'photo.jpg',size:20}]);assert.equal(c.state.files.length,1);
 assert.equal(c.element('ventureSend').disabled,false);
});

test('status check finds accepted work outside the conversation page without submitting again',async()=>{
 const c=fixture();c.restorePending();
 c.ventureJSON=async()=>({runs:[{clientRequestId:'original-request',runId:'accepted',status:'queued',createdAt:'2026-10-12T00:00:00Z'}]});
 await c.ventureCheckPending();
 assert.equal(c.state.pending,null);assert.equal(c.state.runs[0].runId,'accepted');
 assert.equal(c.ventureRecall('pending-old-conversation'),null);
 assert.equal(c.element('venturePendingNew').hidden,true);
 assert.equal(c.element('ventureStop').hidden,false);
});

test('status replies cannot overwrite a different account or conversation',async()=>{
 for(const change of ['epoch','selection']){
  const c=fixture();c.restorePending();let resolve;
  c.ventureJSON=()=>new Promise(r=>resolve=r);
  const request=c.ventureCheckPending();c.state[change]++;
  resolve({runs:[{clientRequestId:'original-request',runId:'accepted'}]});await request;
  assert.equal(c.state.runs.length,0);assert.equal(c.state.pending.clientRequestId,'original-request');
  assert.equal(c.state.notice,'');
 }
});

test('offline checks preserve pending work and in-memory retries retain their original form',async()=>{
 const c=fixture();c.restorePending();
 c.ventureJSON=async()=>{throw Error('Offline');};await c.ventureCheckPending();
 assert.equal(c.state.notice,'Offline');assert.ok(c.state.pending);
 const form=new FormData();form.append('options',JSON.stringify({clientRequestId:'original-request'}));c.state.pending.form=form;
 c.ventureFetch=async(path,options)=>{assert.equal(options.body,form);assert.equal(path,'/projects/old-conversation/runs');throw Error('Offline');};
 await c.ventureCheckPending();assert.equal(c.state.pending.form,form);
 assert.equal(c.element('venturePendingNew').hidden,true);
 assert.equal(c.element('ventureCheck').textContent,'Retry same submission');
});

test('an active upload cannot switch conversations or change attachments',async()=>{
 const c=fixture();c.restorePending();c.state.sending=true;
 c.ventureJSON=async()=>{throw Error('Should not check during upload');};
 await c.ventureCheckPending();await c.ventureNew();c.ventureAddFiles([{name:'new.png',size:5}]);
 assert.equal(c.state.current.id,'old-conversation');assert.ok(c.state.pending);assert.equal(c.state.files.length,0);
});

test('a paused transfer retains files until cancelled and has no queued request to restore',async()=>{
 const c=fixture(),file=Object.assign(new Blob(['source']),{name:'project.zip'});
 c.state.transferSupported=true;c.state.files=[file];c.element('ventureMessage').value='Please review';
 c.state.pending=c.venturePrepareSubmission(c.state.current.id,{clientRequestId:'one'},[file]);
 c.ventureFetch=async()=>{throw Error('Offline');};
 const deletes=[];c.ventureJSON=async(path,method)=>deletes.push([method,path]);
 await c.venturePostPending();
 assert.equal(c.element('ventureCheck').textContent,'Resume upload');
 assert.equal(c.ventureRecall('pending-old-conversation'),null);
 await c.ventureNew();await c.ventureSelect('another-chat');
 assert.equal(c.state.current.id,'old-conversation');
 assert.equal(c.state.pending.form.files[0],file);
 c.ventureCancelTransfer();
 assert.equal(c.state.pending,null);
 assert.equal(c.state.files[0],file);
 assert.equal(c.element('ventureMessage').value,'Please review');
 assert.equal(c.element('ventureMessage').readOnly,false);
 assert.equal(c.element('ventureSend').disabled,false);
 assert.deepEqual(deletes,[['DELETE','/venture/conversations/old-conversation/transfers/one']]);
});

const MiB=1024**2,GiB=1024**3;
test('the PC advertises the message limit only for staged uploads, clamped at 20 GB',()=>{
 const c=fixture();
 for(const caps of [{},{ventureMaxUploadBytes:20*GiB},{ventureUploadsV1:true},
                    ...[0,-1,Infinity,2.5,'200',Number.MAX_SAFE_INTEGER+1].map(ventureMaxUploadBytes=>({ventureUploadsV1:true,ventureMaxUploadBytes}))]){
  c.ventureConfigureUploads(caps);
  assert.equal(c.ventureUploadLimit(),128*MiB);
 }
 c.ventureAddFiles([{name:'too-large.zip',size:128*MiB+1}]);
 assert.equal(c.state.files.length,0);assert.match(c.state.notice,/128 MB/);
 c.ventureConfigureUploads({ventureUploadsV1:true,ventureMaxUploadBytes:2*GiB});
 assert.equal(c.ventureUploadLimit(),2*GiB);
 c.ventureConfigureUploads({ventureUploadsV1:true,ventureMaxUploadBytes:40*GiB});
 assert.equal(c.ventureUploadLimit(),20*GiB);
 const archive={name:'Project.ZIP',size:20*GiB-1};
 c.ventureAddFiles([archive]);
 assert.equal(c.state.files.length,1);
 assert.match(c.element('ventureFootnote').textContent,/20 GB total.*organizes source ZIPs.*Astra.*Keep this page open/);
 const planned=c.venturePrepareSubmission('chat',{clientRequestId:'test'},[archive],new Blob(['a']));
 assert.equal(planned.form.options.stagedFiles[0].name,'vision-board.zip');
 assert.equal(planned.form.options.stagedFiles[1].size,20*GiB-1);
 assert.throws(()=>c.venturePrepareSubmission('chat',{},[archive],new Blob(['ab'])),/20 GB total/);
 c.ventureAddFiles([{name:'one',size:1},{name:'two',size:1}]);
 assert.equal(c.state.files.length,2);assert.match(c.state.notice,/20 GB total/);
});

test('large transfers report acknowledged per-file bytes even below one percent',()=>{
 const c=fixture(),pending={form:{files:[{size:8*MiB},{size:20*GiB-8*MiB}]}};
 c.ventureTransferProgress(pending,16*MiB,20*GiB,1,8*MiB);
 assert.match(c.element('ventureActivity').textContent,/Uploading to PC.*File 2 of 2.*8 MB.*<1% total/);
 const meter=c.element('ventureUploadProgress');
 assert.equal(meter.hidden,false);assert.ok(meter.value>0&&meter.value<1);
});

test('20 GB offsets survive a lost chunk receipt, then final verification gets a long timeout',async()=>{
 const c=fixture(),size=20*GiB,chunk=8*MiB,reads=[],puts=[];
 c.ventureConfigureUploads({ventureUploadsV1:true,ventureMaxUploadBytes:size});
 const archive={name:'large.zip',size,slice(start,end){
  reads.push([start,end]);assert.ok(end-start<=chunk);
  return {arrayBuffer:async()=>new ArrayBuffer(end-start)};
 }};
 c.state.pending=c.venturePrepareSubmission(c.state.current.id,{clientRequestId:'large'},[archive]);
 let offset=size-2*chunk,starts=0,sends=0;
 c.ventureFetch=async(path,options)=>{
  if(options.method==='POST'&&path.includes('/transfers/')){
   starts++;assert.equal(JSON.parse(options.body).files[0].size,size);
   return {json:async()=>({received:[offset],chunkBytes:chunk})};
  }
  if(options.method==='PUT'){
   const from=Number(new URL(path,'https://pc.example').searchParams.get('offset'));
   assert.equal(from,offset);puts.push(from);offset+=options.body.byteLength;
   if(puts.length===1)throw Object.assign(Error('Lost receipt'),{status:503});
   return {json:async()=>({received:offset})};
  }
  sends++;assert.equal(options.method,'POST');assert.equal(path,'/projects/old-conversation/runs');
  assert.equal(options.timeoutMs,720000);assert.match(c.element('ventureActivity').textContent,/Verifying files/);
  return {json:async()=>({clientRequestId:'large',runId:'run',status:'completed'})};
 };
 c.ventureLoadHistory=()=>{};
 await c.venturePostPending();
 assert.equal(c.element('ventureCheck').textContent,'Resume upload');
 assert.equal(starts,1);assert.equal(sends,0);
 await c.ventureCheckPending();
 assert.equal(starts,2);assert.equal(sends,1);assert.equal(c.state.pending,null);
 assert.deepEqual(puts,[size-2*chunk,size-chunk]);
 assert.deepEqual(reads,[[size-2*chunk,size-chunk],[size-chunk,size]]);
});

test('an ambiguous final receipt reconciles the request ID before retry without re-uploading',async()=>{
 for(const accepted of [true,false]){
  const c=fixture(),archive=new File(['saved'],'project.zip');
  c.ventureConfigureUploads({ventureUploadsV1:true,ventureMaxUploadBytes:20*GiB});
  c.state.pending=c.venturePrepareSubmission(c.state.current.id,{clientRequestId:'recover'},[archive]);
  let starts=0;
  c.ventureFetch=async()=>{
   starts++;return {json:async()=>({received:[archive.size],chunkBytes:8*MiB})};
  };
  const calls=[],run={clientRequestId:'recover',runId:'saved',status:'completed'};
  c.ventureJSON=async(path,method='GET',body)=>{
   calls.push(method);
   if(method==='GET')return {runs:accepted?[run]:[]};
   assert.equal(body.clientRequestId,'recover');
   if(calls.length===1)throw new DOMException('Timed out','AbortError');
   return run;
  };
  c.ventureLoadHistory=()=>{};
  await c.venturePostPending();
  assert.deepEqual(calls,['POST']);
  assert.equal(c.element('ventureCheck').textContent,'Retry same submission');
  await c.ventureCheckPending();
  assert.equal(starts,1);
  assert.deepEqual(calls,accepted?['POST','GET']:['POST','GET','POST']);
  assert.equal(c.state.pending,null);assert.equal(c.state.runs.length,1);
 }
});

test('a lost final receipt retries the same JSON without changing settings or duplicating a run',async()=>{
 const c=fixture(),sends=[],options={clientRequestId:'same',runOptions:{codeInterpreter:true}};
 c.state.transferSupported=true;
 c.state.pending=c.venturePrepareSubmission(c.state.current.id,options,[]);
 options.runOptions.codeInterpreter=false;
 c.ventureJSON=async(path,method,body)=>{
  sends.push([path,method,body.clientRequestId,body.runOptions.codeInterpreter]);
  if(sends.length===1)throw Error('No receipt');
  return {clientRequestId:'same',runId:'accepted',status:'queued'};
 };
 c.ventureLoadHistory=()=>{};c.ventureLoadingLabels=()=>['Waiting for the PC'];
 await c.venturePostPending();
 assert.equal(c.ventureRecall('pending-old-conversation').clientRequestId,'same');
 assert.equal(c.element('ventureCheck').textContent,'Retry same submission');
 await c.ventureCheckPending();
 assert.deepEqual(sends,Array(2).fill(['/projects/old-conversation/runs','POST','same',true]));
 assert.equal(c.state.pending,null);
 assert.equal(c.state.runs.length,1);
});

test('closing the browser restores the selected server job and reconciles its request ID',async()=>{
 const persistentStorage=new Map(),original=fixture({persistentStorage});
 original.ventureRemember('selection','old-conversation');
 original.ventureRemember('pending-old-conversation',{cid:'old-conversation',clientRequestId:'original-request'});
 original.ventureRemember('funding-return',{temporary:'session-only'});
 const reopened=fixture({persistentStorage}); // a new page session, with fresh sessionStorage
 assert.equal(reopened.ventureRecall('selection'),'old-conversation');
 assert.equal(reopened.ventureRecall('pending-old-conversation').clientRequestId,'original-request');
 assert.equal(reopened.ventureRecall('funding-return'),null,'only IDs, not unrelated session data, survive');
 reopened.state.current=null;reopened.state.runs=[];
 reopened.ventureAcceptLocalCapability=()=>{};reopened.ventureClosePopover=()=>{};reopened.venturePaintSettings=()=>{};reopened.venturePaint=()=>{};reopened.ventureSchedule=()=>{};
 const calls=[];
 reopened.ventureJSON=async(path,method)=>{
  calls.push([path,method]);
  if(path==='/venture/conversations/old-conversation')return {conversation:{id:'old-conversation',title:'Ongoing answer',settings:{model:'qwen3.8-local',runOptions:{}},revision:1},runs:[],cursor:0,nextCursor:null};
  if(path==='/projects/old-conversation/runs')return {runs:[{clientRequestId:'original-request',runId:'accepted',status:'in_progress',createdAt:'2026-10-14T12:00:00Z',text:'Saved so far.'}]};
  throw Error('Unexpected request: '+path);
 };
 await reopened.ventureSelect(reopened.ventureRecall('selection'));
 await new Promise(resolve=>setImmediate(resolve)); // let automatic server reconciliation settle
 assert.equal(reopened.state.current.id,'old-conversation');
 assert.equal(reopened.state.runs[0].runId,'accepted');
 assert.equal(reopened.state.runs[0].text,'Saved so far.');
 assert.equal(reopened.state.pending,null);
 assert.equal(reopened.ventureRecall('pending-old-conversation'),null);
 assert.ok(calls.some(([path])=>path==='/projects/old-conversation/runs'));
 assert.ok(calls.every(([,method])=>method===undefined),'reopening must never resubmit a model request');
 reopened.state.uid='another-account';
 assert.equal(reopened.ventureRecall('selection'),null,'another account cannot inherit the last selected conversation');
 reopened.state.uid='owner';
 reopened.ventureRemember('selection',null);
 assert.equal(fixture({persistentStorage}).ventureRecall('selection'),null,'new conversation clears durable selection');
});

test('browser storage restrictions fall back to the existing session behavior',()=>{
 const c=fixture();
 Object.defineProperty(c,'localStorage',{get(){throw Error('Storage disabled');},configurable:true});
 c.ventureRemember('selection','old-conversation');
 assert.equal(c.ventureRecall('selection'),'old-conversation');
 c.ventureRemember('selection',null);
 assert.equal(c.ventureRecall('selection'),null);
});
