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
