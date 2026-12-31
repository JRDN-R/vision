/* Source of truth is vision-pc/model-parameters.json, injected by the builder. */
const VENTURE_PARAMETER_REGISTRY = /* VISION_PARAMETERS */ {};
function ventureParameterProfile(model=venture.settings.model){return VENTURE_PARAMETER_REGISTRY.models?.[model]||null;}
function ventureParameterLimit(model){return ventureParameterProfile(model)?.maxOutput||(/^(?:gpt-6(?:[.-]|$)|gpt-5\.6(?:[.-]|$))/.test(String(model||''))?128000:64000);}
function ventureNormalizeParameterChoice(){
 const p=ventureParameterProfile(),o=venture.settings.runOptions;
 if(!p?.pro&&!p?.modes?.includes(o.mode))o.mode='auto';
 if(!(p?.efforts||['auto']).includes(o.effort))o.effort='auto';
 if(!p?.verbosity)o.verbosity='auto';
}
function venturePaintParameterDetails(){
 const p=ventureParameterProfile();
 const showDial=(id,show)=>{const input=$(id);for(const element of [document.querySelector('label[for="'+id+'"]'),input,input?.nextElementSibling])if(element)element.hidden=!show;};
 const advanced=!!p?.serviceTiers&&venture.advanced;
 showDial('ventureEffort',!advanced&&!!p&&p.efforts.length>1);
 showDial('ventureVerbosity',!advanced&&!!p?.verbosity);
 let note=$('ventureParameterDetails');if(!note){note=document.createElement('p');note.id='ventureParameterDetails';note.className='venture-fine-print';$('ventureMaxTokens').nextElementSibling.after(note);}
 note.hidden=!!p?.serviceTiers;if(note.hidden)return;
 if(venture.settings.model==='qwen-ultra-local'){
  const selected=venture.settings.qwenUltra?.contextTokens;
  const verified=Number(ventureUltraCapability()?.contextTokens)||8192;
  const context=selected==='max-tested'?verified:(Number(selected)||8192);
  const extended=ventureUltraCapability()?.capabilities?.longResponses===true&&venture.settings.qwenUltra?.longResponses!==false;
  const deep=ventureUltraCapability()?.capabilities?.deepReasoning===true&&ventureUltraOptions(venture.settings.qwenUltra).reasoningMode==='deep';
  if(deep){
   note.textContent='Deep request: reserves up to '+ventureModelTokenLimit().toLocaleString()+' final-answer tokens per pass within '+context.toLocaleString()+' context tokens. Drafting, review and native thinking have separate bounded budgets. '+(extended?'Unfinished final answers can continue across passes.':'The final answer uses one pass.')+' Every stage must fit the verified context.';
   return;
  }
  note.textContent='Ultra request: up to '+ventureModelTokenLimit().toLocaleString()+' output tokens within '+context.toLocaleString()+' context tokens. '+(extended?'Long responses reserve this answer space per pass; multistep thinking can use the remaining tested context.':'In single-pass mode, thinking and the answer share the output limit.')+' The context selector shows only verified server limits.';
  return;
 }
 note.textContent=p?.localProfile?'Installed local profile: '+p.maxOutput.toLocaleString()+' output tokens, '+p.context.toLocaleString()+' context tokens. Thinking shares the output budget. Text and extracted evidence only.':p?'Provider maximum: '+p.maxOutput.toLocaleString()+' output tokens. Context window: '+p.context.toLocaleString()+'. Vision uses a 512 minimum and 16,000 starting budget; these are app settings, not provider defaults. Reasoning shares the output budget.':
 'Parameter capabilities have not been verified for this exact model ID. The slider shows a Vision safety cap, not a confirmed API maximum. Only model-default reasoning controls are shown.';
}
