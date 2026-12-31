/* The registry drives the picker and the server allowlist. Older processors
 * can still run 6.3 with Venture's existing effort, verbosity and tool fields. */
const VENTURE_ASTRA_FIELDS=[
 ['serviceTier','Service tier','serviceTiers',{auto:'Project default',default:'Standard',fast:'Fast · 2× cost'}],
 ['textFormat','Text format','textFormats',{auto:'Model default',text:'Text',json_object:'JSON object'}],
 ['mode','Reasoning mode','modes',{auto:'Model default',standard:'Standard',persistent:'Persistent · 24h'}],
 ['effort','Reasoning effort','efforts',{}],
 ['verbosity','Verbosity',null,{}],
 ['summary','Reasoning summary','summaries',{auto:'Auto',off:'Off'}]
];
function ventureAstraChoices(field,profile){
 return field ? profile[field] : ['auto','low','medium','high'];
}
function ventureAdvancedOptions(model,raw,options){
 if(model!==VENTURE_ASTRA)return;
 const profile=ventureParameterProfile(model);
 for(const [key,,field] of VENTURE_ASTRA_FIELDS){
  const value=raw[key];
  if(ventureAstraChoices(field,profile).includes(value))options[key]=value;
 }
 if(options.mode==='persistent')options.effort='auto';
 if(raw.variables && typeof raw.variables==='object' && Object.keys(raw.variables).length)
  options.variables={...raw.variables};
}
function ventureAstraControls(){
 const profile=ventureParameterProfile(VENTURE_ASTRA);
 const rows=VENTURE_ASTRA_FIELDS.map(([key,label,field,names])=>{
  const options=ventureAstraChoices(field,profile).map(v=>'<option value="'+v+'">'+(names[v]||ventureChoiceLabel(v))+'</option>').join('');
  return '<label class="v-astra-row"><span>'+label+'</span><select id="ventureAstra-'+key+'">'+options+'</select></label>';
 }).join('');
 return `<section class="venture-output" id="ventureOutput" hidden>
  <label class="venture-pro-toggle"><span>Save to PC <small>AI Output</small></span>
   <input id="ventureSaveToPC" type="checkbox" role="switch" aria-describedby="ventureOutputHelp"><span class="venture-switch-track" aria-hidden="true"></span>
  </label>
  <p id="ventureOutputHelp"></p>
 </section>
 <section id="ventureAstraPanel" hidden>
  <div id="ventureUsage"><div><span>Context window</span><strong id="ventureContextCount"></strong></div>
   <progress id="ventureContextGauge" aria-label="Context used by last request" hidden></progress>
   <p id="ventureContextHint"></p>
  </div>
  <p id="ventureServerUpdate" hidden>Update the FUPCJ Server to enable advanced controls and AI Output.</p>
  <details id="ventureAstraControls" open>
   <summary>Model controls</summary>
   ${rows}
   <p id="ventureAstraWarning" role="status" hidden></p>
  </details>
  <details id="ventureVariables">
   <summary>Prompt variables <span id="ventureVariableCount"></span></summary>
   <p>Use <code>{{project}}</code> in a message to insert its saved value. Variables are saved to your account. Keep passwords and keys out.</p>
   <div id="ventureVariableList"></div>
   <button type="button" id="ventureVariableAdd">+ Add variable</button>
   <div id="ventureVariableEditor" hidden>
    <label>Name<input id="ventureVariableName" placeholder="project" maxlength="32" autocapitalize="off" autocomplete="off" spellcheck="false"></label>
    <label>Value<textarea id="ventureVariableValue" rows="2" maxlength="500" placeholder="Weekly report"></textarea></label>
    <p id="ventureVariableError" role="alert"></p>
    <button type="button" id="ventureVariableCancel">Cancel</button>
    <button type="button" id="ventureVariableSave">Save variable</button>
   </div>
  </details>
 </section>`;
}
function venturePaintTokenUsage(){
 const profile=ventureParameterProfile();
 if(venture.settings.model!==VENTURE_ASTRA)return;
 const run=venture.runs.at(-1),usage=run?.model===VENTURE_ASTRA?run.tokenUsage:null;
 const input=usage?.inputTokens,output=usage?.outputTokens,gauge=$('ventureContextGauge');
 const counted=Number.isSafeInteger(input)&&input>=0;
 const hasOutput=Number.isSafeInteger(output)&&output>=0;
 const total=counted?input+(hasOutput?output:0):0;
 gauge.hidden=!counted;gauge.max=profile.context;gauge.value=total;
 $('ventureContextCount').textContent=(counted?total.toLocaleString()+' / ':'')+profile.context.toLocaleString();
 const note=counted?[(ventureActive(run)?'Current':'Last')+' request · '+input.toLocaleString()+' in']:[profile.maxInput.toLocaleString()+' max input','Reasoning counts toward output'];
 if(counted&&hasOutput)note.push(output.toLocaleString()+' out');
 if(counted&&Number.isSafeInteger(usage.reasoningTokens))note.push(usage.reasoningTokens.toLocaleString()+' reasoning');
 $('ventureContextHint').textContent=note.join(' · ');
}
function ventureAstraWarnings(){
 const o=venture.settings.runOptions,notes=[];
 const persistent=o.mode==='persistent';
 $('ventureAstra-effort').disabled=persistent;
 if(persistent)notes.push('Persistent reasoning can run for up to 24 hours and cost more. Astra manages effort within the output limit.');
 if(persistent&&o.codeInterpreter&&venture.checkpoints)notes.push('Code & files opens a workspace at the start. Keeping it active for automatic backups can add OpenAI container charges.');
 if(o.serviceTier==='fast')notes.push('Fast uses twice the Standard token rate.');
 if(o.textFormat==='json_object')notes.push('Replies use a JSON object. Generated files still appear below the reply.');
 const warning=$('ventureAstraWarning');warning.hidden=!notes.length;warning.textContent=notes.join(' ');
}
function venturePaintOutput(){
 const supported=venture.advanced && !ventureIsLocal() && !$('ventureCode').disabled;
 $('ventureOutput').hidden=!supported;
 const save=$('ventureSaveToPC'),o=venture.settings.runOptions;
 save.disabled=!o.codeInterpreter;save.checked=supported&&o.codeInterpreter&&o.saveToPC===true;
 $('ventureOutputHelp').textContent=save.disabled?'Turn on Code & files to save copies on this PC.':save.checked?
  'New files are copied to AI Output by chat on FUPCJ. Deleting the chat removes its copies. PC administrators can access them.':
  'Keep a separate copy by chat on FUPCJ. You can download files on your phone either way.';
 if(!save.disabled&&venture.checkpoints)$('ventureOutputHelp').textContent+=' Venture automatically backs up available files in this private chat even with the extra copy off.';
}
function venturePaintAdvanced(){
 const astra=venture.settings.model===VENTURE_ASTRA,advanced=astra&&venture.advanced;
 $('ventureSettings').classList.toggle('has-astra',astra);
 $('ventureAstraPanel').hidden=!astra;
 $('ventureAstraControls').hidden=$('ventureVariables').hidden=!advanced;
 $('ventureServerUpdate').hidden=!!venture.advanced;
 venturePaintOutput();
 ventureCloseVariableEditor();
 venturePaintVariables();
 if(!astra)return;
 venturePaintTokenUsage();
 if(advanced){
  for(const [key] of VENTURE_ASTRA_FIELDS)$('ventureAstra-'+key).value=venture.settings.runOptions[key]||'auto';
  ventureAstraWarnings();
 }
}
function ventureReadAdvanced(){
 const options={};
 if(venture.advanced&&$('ventureCode').checked&&!ventureIsLocal()&&$('ventureSaveToPC').checked)options.saveToPC=true;
 if(venture.settings.model===VENTURE_ASTRA&&venture.advanced){
  for(const [key] of VENTURE_ASTRA_FIELDS)options[key]=$('ventureAstra-'+key).value;
  if(options.mode==='persistent')options.effort='auto';
  options.variables=venture.settings.runOptions.variables;
 }
 return options;
}
function venturePaintVariables(){
 const list=$('ventureVariableList'),entries=Object.entries(venture.settings.runOptions.variables||{});
 list.replaceChildren();
 $('ventureVariableCount').textContent=entries.length?'('+entries.length+')':'';
 $('ventureVariableAdd').disabled=entries.length>=12;
 for(const [name,value] of entries){
  const row=document.createElement('div'),edit=document.createElement('button'),remove=document.createElement('button');
  edit.type=remove.type='button';
  edit.textContent='{{'+name+'}}';edit.setAttribute('aria-label','Edit '+name);
  edit.onclick=()=>ventureEditVariable(name,value);
  remove.textContent='Remove';remove.setAttribute('aria-label','Remove '+name);
  remove.onclick=()=>{
   const variables={...venture.settings.runOptions.variables};delete variables[name];
   ventureCommitVariables(variables);
  };
  row.append(edit,remove);list.append(row);
 }
}
function ventureCloseVariableEditor(){
 const editor=$('ventureVariableEditor');editor.hidden=true;delete editor.dataset.editing;
 $('ventureVariableName').value=$('ventureVariableValue').value=$('ventureVariableError').textContent='';
 $('ventureVariableAdd').hidden=false;
}
function ventureEditVariable(name='',value=''){
 const editor=$('ventureVariableEditor');editor.hidden=false;editor.dataset.editing=name;
 $('ventureVariableAdd').hidden=true;$('ventureVariableError').textContent='';
 $('ventureVariableName').value=name;$('ventureVariableValue').value=value;$('ventureVariableName').focus();
}
function ventureCommitVariables(variables){
 const next={...venture.settings.runOptions,variables};
 ventureCloseVariableEditor();
 ventureChangedSettings({target:$('ventureVariableSave')},next);
 venturePaintVariables();$('ventureVariableAdd').focus();
}
function ventureInstallAdvanced(){
 $('ventureVariableAdd').onclick=()=>ventureEditVariable();
 $('ventureVariableCancel').onclick=()=>{ventureCloseVariableEditor();$('ventureVariableAdd').focus();};
 $('ventureVariableSave').onclick=()=>{
  const key=$('ventureVariableName').value.trim(),value=$('ventureVariableValue').value;
  const editing=$('ventureVariableEditor').dataset.editing,variables={...venture.settings.runOptions.variables};
  const error=$('ventureVariableError');
  if(!/^[A-Za-z_][A-Za-z0-9_]{0,31}$/.test(key)){error.textContent='Use letters, numbers and underscores. Start with a letter or underscore.';return;}
  if(key!==editing && Object.hasOwn(variables,key)){error.textContent='That name is already in use.';return;}
  if(!value.trim()){error.textContent='Enter a value.';return;}
  if(editing)delete variables[editing];
  ventureCommitVariables({...variables,[key]:value});
 };
}

// Display what the processor actually captured. A deadline is a time limit,
// and a successful poll is not evidence of additional model output.
function ventureCheckpointTime(value){
 const ms=Date.parse(value);
 return Number.isFinite(ms)?new Date(ms).toLocaleTimeString([], {hour:'numeric',minute:'2-digit',second:'2-digit'}):'';
}
function ventureElapsed(seconds){
 const s=Math.max(0,Math.floor(seconds));
 return s<3600?ventureLocalDuration(s):Math.floor(s/3600)+'h '+String(Math.floor(s/60)%60).padStart(2,'0')+'m';
}
function ventureCheckpointCounts(run){
 const cp=run.checkpoint||{},files=(run.artifacts||[]).filter(f=>f.ready);
 return {
  saved:Math.max(files.length,Number(cp.savedFiles)||0),
  bytes:Number(cp.savedBytes)||files.reduce((sum,f)=>sum+(Number(f.size)||0),0),
  text:Math.max(run.text?.length||0,Number(cp.textChars)||0)
 };
}
function ventureHasSavedWork(run){
 const counts=ventureCheckpointCounts(run);
 return counts.saved>0||counts.text>0;
}
function ventureCheckpointTitle(run){
 if(!ventureActive(run))return {error:'Run failed',incomplete:'Partial response',cancelled:'Run stopped',completed:'Complete'}[run.status];
 return run.checkpoint?.activity||run.phase||'Working';
}
function ventureCheckpointHTML(run){
 const cp=run.checkpoint||{},active=ventureActive(run),done=run.status==='completed';
 const {saved,bytes,text}=ventureCheckpointCounts(run);
 const savedLabel=saved+' file'+(saved===1?'':'s')+' saved'+(bytes?' · '+ventureUploadSize(bytes):'');
 const stored=[saved?savedLabel:'',text&&!done?text.toLocaleString()+' characters saved':''].filter(Boolean).join(' · ');
 const elapsedStart=Date.parse(run.createdAt),elapsedEnd=active?Date.now():Date.parse(run.updatedAt);
 const elapsed=Number.isFinite(elapsedEnd-elapsedStart)?Math.max(0,(elapsedEnd-elapsedStart)/1000):null;
 const duration=elapsed===null?'':ventureElapsed(elapsed);
 const when=ventureCheckpointTime;
 const steps=(cp.events||[]).slice(-12).reverse().map(step=>'<li><time>'+escapeHTML(when(step.at))+'</time><span>'+escapeHTML(step.label)+'</span></li>').join('');
 const metrics=[['code','Code runs'],['web','Web searches'],['files','File lookups']].filter(([key])=>Number.isSafeInteger(cp.tools?.[key])&&cp.tools[key]>0).map(([key,label])=>label+' · '+cp.tools[key]);
 const persistent=cp.persistent||run.runOptions?.mode==='persistent';
 const timings=[
  ['Started',when(run.createdAt)],['Last API contact',when(cp.lastContactAt)],
  ['Files checked',when(cp.lastCheckedAt)],['Latest save',when(cp.lastSavedAt)]
 ].filter(([,v])=>v).map(([k,v])=>'<div><dt>'+k+'</dt><dd>'+escapeHTML(v)+'</dd></div>').join('');
 const detail='<details class="v-checkpoint-log"><summary>'+(done?['Activity',duration,saved?savedLabel:''].filter(Boolean).join(' · '):'Activity & backups')+'</summary>'+
  (persistent&&elapsed!==null?'<div class="v-checkpoint-limit">Time used · '+duration+' of up to 24h<meter aria-label="Elapsed time against 24-hour limit" min="0" max="86400" value="'+Math.min(86400,Math.floor(elapsed))+'"></meter>Time includes setup and waiting.'+(active?' Completion time is unknown.':'')+'</div>':'')+
  (timings?'<dl>'+timings+'</dl>':'')+(metrics.length?'<p>'+metrics.join(' · ')+'</p>':'')+
  (cp.backups?'<p>The PC saves files it can retrieve. Downloads stay with this chat until you delete it or edit the original prompt.</p>':'')+
  (cp.summary&&cp.summary!==run.reasoningSummary?'<p class="v-checkpoint-summary"><strong>Latest summary</strong><br>'+escapeHTML(cp.summary)+'</p>':'')+
  (steps?'<ol aria-label="Latest events first">'+steps+'</ol>':'')+'</details>';
 const warning='<p class="v-checkpoint-warning"'+(cp.warning?'':' hidden')+'>'+escapeHTML(cp.warning||'')+'</p>';
 if(done)return '<div class="v-checkpoint is-done">'+detail+warning+'</div>';
 const waiting=cp.backups?'Automatic backups on · Waiting for output':'Waiting for response text.';
 const unavailable=run.attachments?.length?'No output is available. The original uploads are listed above.':'No output is available for this run.';
 const contact='<div class="v-checkpoint-contact"'+(active&&when(cp.lastContactAt)?'':' hidden')+'>Last API contact · '+escapeHTML(when(cp.lastContactAt))+'</div>';
 const label=active&&persistent?'Persistent · ':'';
 const recovering=run.canRecover===true&&!active;
 const watched=ventureAlerts.has(run.runId);
 const apple=active&&ventureDeviceAlerts?.runId===run.runId?ventureDeviceAlerts:null;
 const registered=apple?.available||apple?.enabled;
 const device=registered?'<button type="button" data-v-action="notify-apple" aria-pressed="'+!!apple.enabled+'"'+(apple.loading?' disabled':'')+'>'+(apple.enabled?'Apple alerts on':'Notify iPhone or iPad')+'</button>':'';
 const alertStatus=[watched?ventureAlerts.get(run.runId).label:'',apple?.enabled?'Enabled for registered Apple devices, even if you close this page.':'',apple?.error].filter(Boolean).join(' ');
 const controls=active?'<button type="button" data-v-action="follow-up">Draft follow-up</button><button type="button" data-v-action="alert" aria-pressed="'+watched+'">'+(watched?'Page alerts on':registered?'Alert this page':'Notify me')+'</button>'+device:
   recovering?'<button type="button" data-v-action="recover">'+(saved||text?'Continue from saved work':'Restart from original')+'</button>':'';
 const action=controls+(run.text?'<button type="button" data-v-action="draft-download">Download partial text</button>':'');
 return '<section class="v-checkpoint '+(active?'is-active':'is-stopped')+'" aria-label="Run progress">'+
  '<div class="v-checkpoint-heading">'+(active?'<venture-loading-symbol aria-hidden="true"></venture-loading-symbol>':'')+
  '<strong role="status">'+escapeHTML(label+ventureCheckpointTitle(run))+'</strong><span data-elapsed aria-label="Elapsed time">'+duration+'</span></div>'+
  '<div class="venture-progress-track" role="progressbar" aria-label="Request in progress"'+(active?'':' hidden')+'><span></span></div>'+
  '<p class="v-checkpoint-saved">'+(stored||escapeHTML(active?waiting:unavailable))+'</p>'+contact+warning+detail+
  (action?'<div class="v-checkpoint-actions">'+action+'</div>':'')+
  '<p class="v-checkpoint-alert" role="status">'+escapeHTML(alertStatus)+'</p></section>';
}
function ventureRefreshElapsed(){
 const run=venture.runs.find(r=>r.checkpoint&&ventureActive(r));
 if(!run)return;
 const elapsed=(Date.now()-Date.parse(run.createdAt))/1000;
 const clock=$('ventureTurns').querySelector('.v-checkpoint.is-active [data-elapsed]');
 if(clock&&Number.isFinite(elapsed))clock.textContent=ventureElapsed(elapsed);
}
function ventureEmptyReply(run){
 if(ventureActive(run)||run.status==='error'||run.canRecover||ventureHasSavedWork(run))return '';
 return '<p class="venture-placeholder">'+(run.status==='cancelled'?'Stopped.':'No response text.')+'</p>';
}
function ventureArtifactLabel(file){
 if(!file.ready)return escapeHTML(file.error||'Saving file…');
 const when=ventureCheckpointTime(file.backupAt);
 const saved=file.savedToPC?'Saved to AI Output on PC':file.savedToPC===false?'Download ready · PC copy failed':'Saved on FUPCJ Server';
 return escapeHTML(saved+(when?' · '+when:'')+(file.error?' · '+file.error:''));
}

// This opt-in lasts for the current page. Background watches only check the
// requested run. Notifications never contain chat titles, prompts or filenames.
const ventureAlerts=new Map();
let ventureDeviceAlerts=null;
function ventureClearAlerts(){
 for(const entry of ventureAlerts.values())clearTimeout(entry.timer);
 ventureAlerts.clear();ventureDeviceAlerts=null;
 for(const dialog of document.querySelectorAll('.venture-recovery-dialog')){dialog.close();dialog.remove();}
}
// Check eligibility once per open chat. A GET never enrolls a device.
async function ventureSyncDeviceAlerts(toggle=false){
 const run=venture.runs.find(ventureActive),cid=venture.current?.id,selection=venture.selection;
 if(!run?.checkpoint||!venture.checkpoints||!cid){ventureDeviceAlerts=null;return;}
 const runId=run.runId,previous=ventureDeviceAlerts;
 const same=previous?.runId===runId&&previous.selection===selection;
 if(toggle){
  if(!same||previous.loading||(!previous.available&&!previous.enabled))return;
  if(!previous.enabled&&!confirm('Send a status alert to all registered iPhones and iPads on this account ('+previous.devices+') when this run ends? Delivery is best effort. The alert omits your messages and files.'))return;
 }else if(same)return;
 const state=ventureDeviceAlerts={...(same?previous:{}),runId,selection,loading:true,error:''};
 if(toggle){venture.rendered.delete(runId);venturePaintTurns();}
 try{
  const path=venturePath(cid)+'/runs/'+encodeURIComponent(runId)+'/alerts';
  const data=toggle?await ventureJSON(path,'PUT',{enabled:!previous.enabled}):await ventureJSON(path);
  state.enabled=data.enabled===true;
  state.available=data.available===true;
  state.devices=Number(data.devices)||0;
  if(toggle&&!previous.enabled&&!state.enabled)state.error='Apple alerts are unavailable. Use page alerts instead.';
 }catch{
  if(toggle)state.error='Could not confirm Apple alerts. Reopen the chat to check.';
 }finally{
  state.loading=false;
  if(ventureDeviceAlerts===state&&selection===venture.selection&&cid===venture.current?.id){
   venture.rendered.delete(runId);venturePaintTurns();
  }
 }
}
function ventureFinishAlert(run){
 const entry=ventureAlerts.get(run.runId);
 if(!entry||ventureActive(run))return;
 clearTimeout(entry.timer);ventureAlerts.delete(run.runId);
 if(entry.epoch!==venture.epoch)return;
 const message=run.status==='completed'?'Your Venture response is ready.':'A Venture run '+({error:'failed',incomplete:'ended early',cancelled:'stopped'}[run.status]||'ended')+'. '+(ventureHasSavedWork(run)?'Saved work is available.':'Open the chat for details.');
 toast(message,run.status==='error');
 if(entry.system&&typeof Notification!=='undefined'&&Notification.permission==='granted'){
  try{
   const notice=new Notification('Venture',{body:message,tag:'venture-'+run.runId});
   notice.onclick=()=>{window.focus();notice.close();if(entry.epoch===venture.epoch&&venture.open&&venture.current?.id!==entry.cid)void ventureSelect(entry.cid);};
  }catch{/* Mobile browsers may support only in-app alerts. */}
 }
}
function ventureWatchAlert(id,entry){
 if(ventureAlerts.get(id)!==entry)return;
 entry.timer=setTimeout(async()=>{
  if(ventureAlerts.get(id)!==entry)return;
  if(!venture.open||venture.current?.id!==entry.cid){
   try{
    const run=await ventureJSON(ventureRunPath(entry.cid)+'/'+encodeURIComponent(id));
    if(ventureAlerts.get(id)===entry&&run.runId===id)ventureFinishAlert(run);
   }catch(error){
    if([401,403,404,410].includes(error.status)&&ventureAlerts.get(id)===entry)ventureAlerts.delete(id);
   }
  }
  ventureWatchAlert(id,entry);
 },20000);
}
async function ventureToggleAlert(run){
 const id=run.runId,epoch=venture.epoch,cid=venture.current?.id;
 if(!cid||!ventureActive(run))return;
 if(ventureAlerts.has(id)){
  clearTimeout(ventureAlerts.get(id).timer);ventureAlerts.delete(id);
 }else{
  let system=false;
  if(typeof Notification!=='undefined')try{
   system=(Notification.permission==='default'?await Notification.requestPermission():Notification.permission)==='granted';
  }catch{/* Permission unavailable. */}
  if(epoch!==venture.epoch||cid!==venture.current?.id)return;
  const latest=venture.runs.find(r=>r.runId===id);
  if(!latest)return;
  const entry={epoch,cid,system,label:system?'Alerts enabled while this page stays open.':'In-app alerts only. Keep this page open.'};
  ventureAlerts.set(id,entry);
  if(ventureActive(latest))ventureWatchAlert(id,entry);else ventureFinishAlert(latest);
 }
 venture.rendered.delete(id);venturePaintTurns();
}

// Keep optional instructions separate from the next chat message. Never persist
// this map with the submission ID or include another turn's draft in a retry.
const ventureRecoveryDrafts=new Map();
function ventureRecoveryDraftKey(cid,rid){return JSON.stringify([venture.uid,cid,rid]);}
function ventureOpenRecovery(run){
 if(!venture.current||run.ventureId!==venture.current.id)return;
 if(!run.canRecover||ventureActive(run)||!venture.ready||venture.pending||venture.sending||venture.runs.some(ventureActive)||ventureDictationBusy()){
  ventureSetNotice('Finish the current request before starting recovery.');return;
 }
 const epoch=venture.epoch,cid=venture.current.id,saved=ventureHasSavedWork(run);
 const draftKey=ventureRecoveryDraftKey(cid,run.runId);
 const dialog=document.createElement('dialog');
 dialog.className='venture-modal venture-recovery-dialog';dialog.setAttribute('aria-labelledby','ventureRecoveryTitle');
 dialog.innerHTML='<form><h2 id="ventureRecoveryTitle">'+(saved?'Continue from saved work?':'Restart from the original?')+'</h2>'+
  '<p>'+(saved?'The new request will use the original prompt, available files and saved work.':'There is no saved output. The new request starts over with the original prompt and available uploads.')+'</p>'+
  '<p class="v-recovery-cost">This starts a new '+escapeHTML(ventureModelIdentity(run.model,run.runOptions?.mode).name)+' request with the original settings and uses API credits. The previous run stays saved.</p>'+
  '<label>Additional instructions (optional)<textarea autocomplete="off" rows="3" maxlength="4000" placeholder="What should change this time?"></textarea></label>'+
  '<div data-draft hidden><small>Draft kept in this tab.</small> <button type="reset">Discard draft</button></div>'+
  '<div class="dialog-actions"><button type="button" autofocus>Cancel</button><button type="submit" class="primary">Start new request</button></div></form>';
 document.body.appendChild(dialog);
 const input=dialog.querySelector('textarea');
 const draft=dialog.querySelector('[data-draft]');
 input.value=ventureRecoveryDrafts.get(draftKey)||'';
 draft.hidden=!input.value;
 input.oninput=()=>{
  if(!dialog.open||epoch!==venture.epoch||cid!==venture.current?.id)return;
  if(input.value)ventureRecoveryDrafts.set(draftKey,input.value);
  else ventureRecoveryDrafts.delete(draftKey);
  draft.hidden=!input.value;
 };
 dialog.querySelector('form').onreset=()=>{
  if(epoch!==venture.epoch||cid!==venture.current?.id)return;
  ventureRecoveryDrafts.delete(draftKey);draft.hidden=true;input.focus();
 };
 dialog.querySelector('[type="button"]').onclick=()=>dialog.close();
 dialog.querySelector('form').onsubmit=event=>{
  event.preventDefault();
  if(!dialog.open)return;
  dialog.close();
  if(epoch!==venture.epoch||cid!==venture.current?.id||venture.sending||venture.pending||venture.runs.some(ventureActive))return;
  // Only IDs are durable. A lost acknowledgment may be retried manually
  // with this same ID, without a second paid submission or disappearing draft.
  const clientRequestId=ventureId(),options={clientRequestId,confirmed:true,message:input.value.trim()};
  ventureRemember('pending-'+cid,{cid,clientRequestId,recoveryOf:run.runId});
  venture.pending={cid,clientRequestId,recoveryOf:run.runId,form:{options},submitted:true,progress:'Starting a new request…'};
  void venturePostPending();
 };
 dialog.addEventListener('close',()=>dialog.remove(),{once:true});
 dialog.showModal();
}
