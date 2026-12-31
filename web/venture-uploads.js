/* Keep native file handles out of the final request. The processor acknowledges
 * each byte range, then accepts the complete set and message under one ID. */
const VENTURE_LEGACY_UPLOAD_BYTES=128*1024**2;
const VENTURE_MAX_UPLOAD_BYTES=20*1024**3;
function ventureConfigureUploads(capabilities={}){
 venture.transferSupported=capabilities.ventureUploadsV1===true;
 const advertised=capabilities.ventureMaxUploadBytes;
 venture.uploadLimit=venture.transferSupported&&Number.isSafeInteger(advertised)&&advertised>0?
  Math.min(advertised,VENTURE_MAX_UPLOAD_BYTES):VENTURE_LEGACY_UPLOAD_BYTES;
}
function ventureUploadLimit(){return venture.uploadLimit||VENTURE_LEGACY_UPLOAD_BYTES;}
function ventureUploadSize(bytes){
 const unit=bytes>=1024**3?3:bytes>=1024**2?2:bytes>=1024?1:0;
 const size=bytes/1024**unit;
 return Number(size.toFixed(unit===3?3:2))+' '+['B','KB','MB','GB'][unit];
}
function ventureCheckAttachments(files,boardFile){
 if(files.length+(boardFile?1:0)>20)throw new Error('Send up to 20 files, including the board.');
 const total=files.reduce((sum,f)=>sum+f.size,boardFile?.size||0);
 if(!Number.isSafeInteger(total)||total<0||total>ventureUploadLimit())
  throw new Error('The PC accepts up to '+ventureUploadSize(ventureUploadLimit())+' total per message, including the board.');
}
function ventureAttachmentGuide(){
 const total=venture.files.reduce((sum,file)=>sum+file.size,0),limit=ventureUploadLimit();
 const zip=venture.files.some(file=>/\.zip$/i.test(file.name));
 const guide=limit>VENTURE_LEGACY_UPLOAD_BYTES&&(zip||total>VENTURE_LEGACY_UPLOAD_BYTES)?
  (zip?'The PC organizes source ZIPs and keeps large originals. ':'Large originals stay on the PC. ')+
  'Astra can read selected parts with Code & files. ':'';
 return ventureUploadSize(total)+' of '+ventureUploadSize(limit)+' total · '+guide+'Keep this page open until submitted.';
}
function ventureTransferPath(pending){
 return venturePath(pending.cid)+'/transfers/'+encodeURIComponent(pending.clientRequestId);
}
function ventureUploadActive(pending){
 return !!pending?.form?.files?.length&&!pending.submitted;
}
function ventureTransferCheck(pending,epoch){
 if(venture.epoch!==epoch||venture.pending!==pending||pending.cancelled)throw new DOMException('Upload stopped','AbortError');
}
function ventureTransferProgress(pending,received,total,index,offset){
 const files=pending.form.files,file=files[index],pct=total?100*received/total:100;
 const progress=pct>0&&pct<1?'<1%':Math.floor(pct)+'%';
 pending.progress='Uploading to PC · File '+(index+1)+' of '+files.length+' · '+
  ventureUploadSize(offset)+' / '+ventureUploadSize(file.size)+' · '+progress+(files.length>1?' total':'');
 const meter=$('ventureUploadProgress');
 meter.hidden=false;meter.value=pct;
 $('ventureActivity').textContent=pending.progress;
}
function ventureDiscardTransfer(pending){
 if(pending.form?.files?.length)void ventureJSON(ventureTransferPath(pending),'DELETE').catch(()=>{});
}
function ventureCancelTransfer(){
 const pending=venture.pending;
 if(!ventureUploadActive(pending))return;
 pending.cancelled=true;
 pending.controller?.abort();
 venture.pending=null;
 ventureDiscardTransfer(pending);
 $('ventureUploadProgress').hidden=true;
 ventureSetNotice('Upload cancelled. Your message and file selection are still here.');
 venturePaintStatus();
}
async function ventureReadChunk(file,start,end){
 try{
  const bytes=await file.slice(start,end).arrayBuffer();
  if(bytes.byteLength===end-start)return bytes;
 }catch{}
 const error=new Error('Could not read '+file.name+'. Download it to your device, remove the attachment and select it again.');
 error.status=400;
 throw error;
}
async function ventureStageFiles(pending,epoch){
 const {files,options}=pending.form,path=ventureTransferPath(pending);
 const signal=pending.controller.signal;
 const json=async(url,init)=>{
  ventureTransferCheck(pending,epoch);
  const response=await ventureFetch(url,{...init,signal,timeoutMs:180000});
  const data=await response.json();
  ventureTransferCheck(pending,epoch);
  return data;
 };
 const total=files.reduce((n,file)=>n+file.size,0);
 const state=await json(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({files:options.stagedFiles})});
 if(state.accepted){pending.submitted=true;return;}
 const {chunkBytes,received}=state;
 if(!Number.isSafeInteger(chunkBytes)||chunkBytes<1||chunkBytes>8*1024*1024||
    !Array.isArray(received)||received.length!==files.length||
    received.some((n,i)=>!Number.isSafeInteger(n)||n<0||n>files[i].size))
  throw new Error('The PC could not confirm the upload position.');
 let done=received.reduce((a,b)=>a+b,0);
 for(const [index,file] of files.entries()){
  let offset=received[index];
  ventureTransferProgress(pending,done,total,index,offset);
  while(offset<file.size){
   const end=Math.min(offset+chunkBytes,file.size);
   const bytes=await ventureReadChunk(file,offset,end);
   // Older embedded web views can lack Web Crypto. The PC always hashes
   // each piece and verifies its stored bytes before acknowledging it.
   const digest=crypto.subtle?await crypto.subtle.digest('SHA-256',bytes):null;
   const checksum=digest?'&sha256='+Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,'0')).join(''):'';
   const reply=await json(path+'/'+index+'?offset='+offset+checksum,
     {method:'PUT',headers:{'Content-Type':'application/octet-stream'},body:bytes});
   if(reply.received!==end)throw new Error('The PC could not confirm this file. Resume to verify it.');
   done+=end-offset;offset=end;
   ventureTransferProgress(pending,done,total,index,offset);
  }
 }
}
async function ventureSubmitTransfer(pending,epoch){
 const {files,options}=pending.form;
 if(files.length&&pending.submitted){
  // A lost final receipt is ambiguous. Reconcile first on explicit retry.
  // The PC has every chunk, so never reread a multi-GB file from the phone.
  pending.progress='Checking the saved message on the PC…';
  venturePaintStatus();
  const {runs}=await ventureJSON(ventureRunPath(pending.cid));
  ventureTransferCheck(pending,epoch);
  const accepted=runs?.find(run=>run.clientRequestId===pending.clientRequestId);
  if(accepted)return accepted;
 }else if(files.length){
  pending.controller=new AbortController();
  try{await ventureStageFiles(pending,epoch);}
  finally{if(epoch===venture.epoch)$('ventureUploadProgress').hidden=true;}
 }
 ventureTransferCheck(pending,epoch);
 // Only persist an ID once a model request might be accepted. Before that a
 // cancelled or interrupted transfer can never create a paid request.
 pending.submitted=true;
 pending.progress=files.length?'Verifying files on the PC · Sending message…':'Sending message…';
 ventureRemember('pending-'+pending.cid,{clientRequestId:pending.clientRequestId,cid:pending.cid});
 venturePaintStatus();
 // The PC verifies and assembles all staged pieces before accepting the run.
 return ventureJSON(ventureRunPath(pending.cid),'POST',options,files.length?720000:undefined);
}
function venturePrepareSubmission(cid,options,files,boardFile){
 ventureCheckAttachments(files,boardFile);
 if(venture.transferSupported){
  const inputs=boardFile?[new File([boardFile],'vision-board.zip',{type:'application/zip'}),...files]:files;
  const snapshot=JSON.parse(JSON.stringify(options));
  if(inputs.length)snapshot.stagedFiles=inputs.map(file=>({name:file.name,size:file.size,mime:file.type||'application/octet-stream'}));
  return {cid,clientRequestId:options.clientRequestId,form:{options:snapshot,files:inputs},submitted:false};
 }
 // Older processors only understand multipart submissions.
 const form=new FormData();
 form.append('options',JSON.stringify(options));
 if(boardFile)form.append('file',boardFile,'vision-board.zip');
 for(const file of files)form.append('attachments',file,file.name);
 ventureRemember('pending-'+cid,{clientRequestId:options.clientRequestId,cid});
 return {cid,clientRequestId:options.clientRequestId,form,submitted:true};
}
