// Vortex uses the saved media-import queue; closing a dialog never cancels Apply.
let vortexLookup=null,vortexChoice=null,vortexDestination=null,vortexApplying=false;
function normalizeVortexURL(value){
 const raw=String(value||'').trim();let url;
 if(vortexIsMediaInput(raw))throw new Error('Save the complete video in Vortex first, then add the saved file to your board. Direct playback links stay on this device.');
 try{url=new URL(/^https?:\/\//i.test(raw)?raw:'https://'+raw);}catch{throw new Error('Paste a video or audio link.');}
 if(!['http:','https:'].includes(url.protocol)||url.username||url.password||raw.length>2000||!url.hostname.includes('.'))throw new Error('Paste a public video or audio link.');
 return url.href;
}
const vortexDialog=document.createElement('dialog');vortexDialog.id='vortexImportDialog';vortexDialog.setAttribute('aria-labelledby','vortexImportTitle');
vortexDialog.innerHTML='<div class="row spread"><h2 id="vortexImportTitle">Vortex</h2><button id="closeVortexImport" class="dialog-close" type="button" aria-label="Close Vortex import">×</button></div><p class="intro">Bring a video or audio link straight onto your board.</p><label for="vortexImportURL">Video or audio URL</label><div class="vortex-import-orbit"><form id="vortexImportFindForm"><input id="vortexImportURL" type="url" inputmode="url" placeholder="Paste a media link…" autocomplete="off" maxlength="2000"><button id="vortexImportFind" type="submit">Find</button></form></div><p id="vortexImportStatus" class="mini-note" role="status" aria-live="polite">Video when available. Audio for music and audio-only links.</p><div id="vortexImportSelection" hidden><strong id="vortexImportName"></strong><span id="vortexImportType"></span></div><details id="vortexImportControls"><summary>Controls</summary><label class="youtube-target"><input id="vortexImportNewModule" type="checkbox"> Add as a new module</label><div id="vortexImportProviderAnchor"></div></details><div class="dialog-actions"><button id="vortexImportApply" class="primary" type="button" disabled>Apply</button></div>';
document.body.appendChild(vortexDialog);
const vortexRecovery=document.createElement('div');vortexRecovery.id='vortexImportRecovery';$('vortexImportStatus').after(vortexRecovery);
function resetVortexChoice(){
 vortexChoice=null;vortexRecovery.replaceChildren();$('vortexImportSelection').hidden=true;
 $('vortexImportName').textContent='';$('vortexImportType').textContent='';
}
function offerVortexOriginal(post,destination){
 const native=typeof window.VisionNative?.openVortexPost==='function';
 $('vortexImportStatus').textContent='Open the post and sign in on '+post.provider+' if asked. '+(native
  ?'Use the iPhone viewer’s save option if available, then choose the saved video to import it.'
  :'Signing in won’t give the Vortex server access to private posts. Use Download if offered, or ask for the original video.');
 const link=document.createElement('a');link.href=post.url;link.target='_blank';link.rel='noopener noreferrer';link.textContent='Open on '+post.provider+' ↗';
 const current=()=>link.isConnected&&vortexDialog.open&&vortexDestination===destination&&vortexDestinationCurrent(destination);
 link.onclick=event=>{
  if(!current()){event.preventDefault();return;}
  vortexOpenPost(post,event,message=>{if(current()&&!vortexChoice)$('vortexImportStatus').textContent=message;});
 };
 const choose=document.createElement('button');choose.type='button';choose.className='ghost';choose.textContent='Choose saved video';
 const picker=document.createElement('input');picker.type='file';picker.accept='video/*,.mp4,.mov,.m4v,.webm,.mkv,.avi';picker.hidden=true;
 choose.onclick=()=>picker.click();
 picker.onchange=()=>{
  // A native picker can outlive this lookup, the project or the account.
  if(!current())return;
  const file=picker.files[0];if(!file)return;
  if(!file.size||!videoFile(file)){
   vortexChoice=null;$('vortexImportSelection').hidden=true;$('vortexImportStatus').textContent='Choose a video file that contains data.';syncVortexImport();return;
  }
  vortexChoice={file};$('vortexImportName').textContent=file.name;$('vortexImportType').textContent='Video from this device';
  $('vortexImportSelection').hidden=false;$('vortexImportStatus').textContent='Apply imports this file into Vision for processing. Only use videos you have permission to share.';
  syncVortexImport();
 };
 vortexRecovery.replaceChildren(link,choose,picker);
}
const vortexProvider=providerChoice(transcriptionProvider(),setTranscriptionProvider,'New transcriptions');vortexProvider.id='vortexImportProvider';$('vortexImportProviderAnchor').after(vortexProvider);vortexProvider.after(soundEventsChoice('vortexImportProviderSounds'));
const vortexBoardButton=document.createElement('button');vortexBoardButton.type='button';vortexBoardButton.id='boardAddVortex';vortexBoardButton.innerHTML='<strong>Vortex</strong><span>Import a video or audio link</span>';$('boardAddAudio').after(vortexBoardButton);
const vortexFilesButton=document.createElement('button');vortexFilesButton.type='button';vortexFilesButton.id='addAttachmentsVortex';vortexFilesButton.className='ghost';vortexFilesButton.textContent='+ Vortex';$('youtubeButton').after(vortexFilesButton);
function syncVortexImport(){
 $('vortexImportApply').disabled=vortexApplying||!!vortexLookup||!vortexChoice;
 $('vortexImportFind').disabled=vortexApplying||!!vortexLookup||!$('vortexImportURL').value.trim();
 $('vortexImportFind').textContent=vortexLookup?'Finding…':'Find';
 $('vortexImportApply').textContent=vortexApplying?'Applying…':'Apply';
 $('vortexImportURL').disabled=vortexApplying;
 vortexDialog.setAttribute('aria-busy',String(!!vortexLookup||vortexApplying));
}
function cancelVortexLookup(){vortexLookup?.controller.abort();vortexLookup=null;resetVortexChoice();syncVortexImport();}
function cancelVortexImportDialog(){cancelVortexLookup();vortexDestination=null;$('vortexImportURL').value='';vortexDialog.close();}
function openVortexImport(newModule=false){
 if(!accountSignedIn()||cloudAuth?.kind!=='firebase-google'){openAccountDialog('Sign in to use Vortex.');return;}
 cancelVortexLookup();
 vortexDestination={context:boardAsyncContext(),targetId:newModule?null:selected};
 $('vortexImportNewModule').checked=newModule||!nodeById(selected);$('vortexImportNewModule').disabled=newModule||!nodeById(selected);
 $('vortexImportSelection').hidden=true;$('vortexImportControls').open=false;
 $('vortexImportStatus').textContent='Video when available. Audio for music and audio-only links.';
 syncTranscriptionProviderUI();syncVortexImport();vortexDialog.showModal();$('vortexImportURL').focus();
}
function vortexDestinationCurrent(destination){return destination&&boardAsyncCurrent(destination.context)&&accountSignedIn()&&cloudAuth?.kind==='firebase-google';}
async function findVortexMedia(){
 if(vortexLookup||vortexApplying)return;const destination=vortexDestination;let url;
 try{url=normalizeVortexURL($('vortexImportURL').value);}catch(error){$('vortexImportStatus').textContent=error.message;return;}
 if(!vortexDestinationCurrent(destination))return;
 const run={controller:new AbortController(),destination};vortexLookup=run;resetVortexChoice();
 const current=()=>vortexLookup===run&&vortexDestinationCurrent(destination)&&vortexDialog.open;
 syncVortexImport();$('vortexImportStatus').textContent='Finding media…';let remoteId;
 try{
  const caps=await youtubeAPI('vortex/capabilities',{signal:run.controller.signal});if(!current())return;
  if(!caps.visionImport)throw new Error('Update FUPCJ Server to use Vortex imports in Vision.');
  const accepted=await youtubeAPI('vortex/jobs',{method:'POST',signal:run.controller.signal,body:JSON.stringify({input:url,kind:'inspect',quality:'small',requestId:'vision-find-'+uid()})});remoteId=accepted.id;
  const deadline=Date.now()+190000;
  while(current()){
   const job=await youtubeAPI('vortex/jobs/'+encodeURIComponent(remoteId),{signal:run.controller.signal});if(!current())return;
   if(job.status==='error'){
    const post=vortexRestrictedPost(url,job.error||'');if(post){offerVortexOriginal(post,destination);return;}
   }
   if(['error','cancelled','expired'].includes(job.status))throw new Error(job.error||'This media could not be found. Try another link.');
   if(job.status==='complete'){
    const media=job.media;if(!media||(!['video','audio','unknown'].includes(media.mediaType)||Number(media.itemCount||1)>1))throw new Error('Paste a single video or audio link.');
    vortexChoice={url,title:String(media.title||'Vortex media').slice(0,150),mediaType:media.mediaType};
    $('vortexImportName').textContent=vortexChoice.title;$('vortexImportType').textContent=media.mediaType==='audio'?'Audio · transcript':'Video · snapshots and transcript';
    $('vortexImportSelection').hidden=false;$('vortexImportStatus').textContent='Ready. Apply to add this media and process it in the background.';return;
   }
   if(Date.now()>deadline)throw new Error('Finding this media took too long. Try again.');
   $('vortexImportStatus').textContent=job.phase||'Finding media…';await new Promise(resolve=>setTimeout(resolve,1200));
  }
 }catch(error){if(current()&&error.name!=='AbortError')$('vortexImportStatus').textContent=error.message;}
 finally{
  // Never clean up a receipt using a different account's session.
  if(remoteId&&vortexDestinationCurrent(destination))void youtubeAPI('vortex/jobs/'+encodeURIComponent(remoteId),{method:'DELETE'}).catch(()=>{});
  if(vortexLookup===run){vortexLookup=null;syncVortexImport();}
 }
}
async function applyVortexMedia(){
 if(vortexApplying||!vortexChoice||busy||ioBusy)return;
 const destination=vortexDestination,choice={...vortexChoice},newModule=$('vortexImportNewModule').checked;
 const provider=transcriptionProvider(),includeSoundEvents=soundEventsSelected(provider);
 if(!vortexDestinationCurrent(destination))return;
 if(choice.file){
  if(boardImportRunning){$('vortexImportStatus').textContent='Finish the current import first.';return;}
  if(!newModule&&!nodeById(destination.targetId)){$('vortexImportStatus').textContent='The selected module was removed. Open Vortex again.';return;}
  // Use Vision’s normal video import paths. Never resubmit the restricted URL.
  vortexChoice=null;vortexDialog.close();
  if(newModule)await importBoardFiles([choice.file],undefined,{provider,includeSoundEvents});
  else await attachFiles(destination.targetId,[choice.file]);
  return;
 }
 let staged=false;vortexApplying=true;syncVortexImport();
 try{
  const meta=await ensureRemoteProject();if(!vortexDestinationCurrent(destination))return;
  const capabilities=await projectCapabilities();if(!vortexDestinationCurrent(destination))return;
  if(!capabilities.capabilities?.frameCollectionsV1)
   throw new Error('Update FUPCJ Server to enable Vortex screenshot presets and AI descriptions.');
  if(!newModule&&!nodeById(destination.targetId))throw new Error('The selected module was removed. Open Vortex again.');
  const n=newModule?await createModuleNode('video',choice.title):nodeById(destination.targetId);if(!vortexDestinationCurrent(destination)||!n)return;
  // Pending sources use Vision's resumable video placeholder; audio-only sources
  // become audio metadata when the complete transcript has arrived.
  const source={id:uid(),name:choice.title+'.mp4',mime:'video/mp4',size:0,metadataOnly:true,role:'video',status:'pending',snapshotsStatus:'pending',transcriptionStatus:'pending',createdAt:new Date().toISOString()};
  checkpoint();n.attachments.push(source);if(newModule)n.videoSourceId=source.id;
  const job={sourceKind:'vortex',url:choice.url,provider,includeSoundEvents,processing:processingSettings(),projectId:meta.id,clientRequestId:uid(),backendUrl:cloudConfig.backendUrl,targetId:n.id,sourceId:source.id,remoteId:'',createdAt:source.createdAt,status:'queued'};
  state.youtubeImports=state.youtubeImports||[];state.youtubeImports.push(job);staged=true;vortexChoice=null;youtubeTask(job);markDirty();updateVideoAttachments(n);renderActivity();
  // Persist the target/receipt before polling so reopening resumes this import.
  await projectBackup();if(!vortexDestinationCurrent(destination))return;
  await projectPerformSave();if(!vortexDestinationCurrent(destination))return;
  const accepted=await youtubeAPI('vortex/import',{method:'POST',body:JSON.stringify({url:job.url,projectId:job.projectId,provider,includeSoundEvents,processing:job.processing,clientRequestId:job.clientRequestId})});if(!vortexDestinationCurrent(destination))return;
  if(!accepted.id)throw new Error('The server did not return an import ID.');
  job.remoteId=String(accepted.id);markDirty();await projectBackup();
  vortexDialog.close();scheduleYouTubeImports();toast('Vortex import queued. Processing will continue on FUPCJ Server.');
 }catch(error){if(vortexDestinationCurrent(destination)){if(staged)toast('Vortex import saved. It will retry when the server is available.');else $('vortexImportStatus').textContent=error.message;}}
 finally{if(staged&&vortexDestinationCurrent(destination)){vortexDialog.close();scheduleYouTubeImports();}vortexApplying=false;syncVortexImport();}
}
async function applyVortexImportResult(n,source,job,result,check){
 if(!['video','audio'].includes(result.mediaType)||!Number.isFinite(result.duration)||result.duration<=0||result.duration>7200||!Array.isArray(result.frames)||result.frames.length>1200)throw new Error('FUPCJ Server returned incomplete media results.');
 const audio=result.mediaType==='audio',title=String(result.title||'Vortex media').slice(0,150);
 if(!audio&&!result.frames.length)throw new Error('No video snapshots were returned.');
 // Imported video frames must participate in the same background description
 // worker as uploads and YouTube. Audio-only Vortex items need no collection.
 if(!audio&&job.processing&&!/^[0-9a-f]{24}$/.test(result.frameCollection||''))
  throw new Error('Update FUPCJ Server: Vortex did not return a frame collection for AI descriptions.');
 let total=0;const frames=result.frames.map((frame,index)=>{
  if(!Number.isFinite(frame.timestamp)||frame.timestamp<0||frame.timestamp>result.duration)
   throw new Error('A video snapshot has an invalid timestamp.');
  if(frame.frameRef)return frameAttachment(frame,source,index);
  total+=String(frame.data||'').length;
  if(total>25*1024*1024||!/^data:image\/jpeg;base64,[A-Za-z0-9+/]+=*$/.test(frame.data||'')||!Number.isFinite(frame.timestamp)||frame.timestamp<0||frame.timestamp>result.duration)throw new Error('A video snapshot could not be read.');
  return{id:source.id+'-frame-'+index,name:String(frame.name||'frame.jpg'),mime:'image/jpeg',size:bytesFromDataURL(frame.data).length,data:frame.data,timestamp:frame.timestamp,requestedTimestamp:frame.timestamp,role:'video-frame',videoOf:source.id,generated:true,status:'complete',createdAt:new Date().toISOString()};
 });
 const text=result.hasAudio?soundResultText(result.transcription?.text):'';
 const soundJob={includeSoundEvents:job.includeSoundEvents,sourceKind:audio?'audio':'video',offsetSeconds:0,sections:[{start:0,end:result.duration}]};
 if(result.hasAudio&&job.includeSoundEvents)soundJob.soundResult=validateSoundResult(result.transcription,soundJob);
 check();if(result.sourceAsset){if(!/^[0-9a-f]{24}$/.test(result.sourceAsset.id||''))throw new Error('Invalid retained source reference.');source.ownedAssetId=result.sourceAsset.id;source.sourceRepresentation='acquired-analysis-proxy';}
 source.name=title+(audio?'.m4a':'.mp4');source.mime=audio?'audio/mp4':'video/mp4';source.role=audio?'audio':'video';source.transcriptionProvider=job.provider;source.videoDuration=result.duration;source.videoHasAudio=!!result.hasAudio;source.snapshotsStatus='complete';if(!audio){source.snapshotInterval=result.snapshotInterval;attachFrameCollection(source,result);}
 n.attachments=n.attachments.filter(a=>!(a.videoOf===source.id&&a.role==='video-frame'));n.attachments.push(...frames);
 if(n.videoSourceId===source.id){
  n.title=title;
  if(audio){n.videoSourceId=null;n.kind='node';n.fileType='Audio';}
  else{n.src=result.thumbnail||frames[0].data||(await frameData(frames[0]));check();const img=await R.loadImage(n.src);check();n.width=img.naturalWidth;n.height=img.naturalHeight;}
  await renderNode(n);check();
 }
 if(result.hasAudio){if(audio){saveTranscript(n,source,text,'complete');source.transcriptionStatus='complete';}else storeVideoTranscript(n,source,text,'complete');if(soundJob.soundResult)saveSoundSubtitles(n,source,soundJob);}
 else storeVideoTranscript(n,source,'No audio track was detected. Review the timestamped snapshots.','no-audio');
 const warning=soundJob.soundResult?.warnings?.join(' ');recordActivity(title,warning||'Vortex import complete');toast(warning||'Vortex import complete.',!!warning);
}
vortexBoardButton.onclick=()=>{boardAddDialog.close();openVortexImport(true);};vortexFilesButton.onclick=()=>openVortexImport(false);
$('closeVortexImport').onclick=()=>vortexDialog.close();vortexDialog.addEventListener('close',()=>{if(!vortexDialog.open)cancelVortexLookup();});
$('vortexImportURL').addEventListener('input',()=>{cancelVortexLookup();$('vortexImportStatus').textContent='Video when available. Audio for music and audio-only links.';});
$('vortexImportFindForm').onsubmit=event=>{event.preventDefault();void findVortexMedia();};$('vortexImportApply').onclick=()=>void applyVortexMedia();
