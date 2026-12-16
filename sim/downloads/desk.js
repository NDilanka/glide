'use strict';
// The page sees selected file metadata or a generated queue. The host owns
// the file bytes. Changing a request retires even an approved transfer.
const by = id => document.getElementById(id);
let generation=0, armed=false, planning=false, task='', stage='idle';
let expires=0, readyAt=0, selected='', folder='', interval=0, reviewedRow=null;
let documentsEnabled=false, claimedSource=null, savedSource=null, documentRequested=false, documentDraft=null;
let documentEngine='';
let copying=false, fileReview=null, pickedRow=null;
let guided=null, pendingReference=null;
let paused=null; // File identity only. Pause always retires the approval and browser blob.
const rows = by('rows');
const preparing = () => ['pending','holding','writing'].includes(stage);
function showDocumentOption(show) {
  by('make-document').hidden=by('document-hint').hidden=!show;
}
function forgetSource() {
  savedSource=null;
  showDocumentOption(false);
}
function phase(name) {
  stage=name; document.body.dataset.phase=name;
  by('pause').hidden=documentRequested || !['pending','holding'].includes(name);
  by('resume').hidden=name!=='paused';
  if(name==='pending' && !documentRequested)by('pause').focus({preventScroll:true});
  if(preparing() && by('takeover').checked)
    addEventListener('pointermove',mouseTakeover,{capture:true,passive:true});
  else removeEventListener('pointermove',mouseTakeover,true);
}
function mouseTakeover(e) {
  // Use only the browser's indication of displacement. A stationary pointer
  // can receive an event as rows rotate; no pointer position is needed.
  if(e.isTrusted && e.pointerType==='mouse' && (e.movementX || e.movementY))
    cancel(documentRequested?'Mouse moved. Document cancelled.':'Mouse moved. Save cancelled.');
}
const visible = () => !document.hidden && document.hasFocus();
const request = () => by('request').value;
const destination = () => by('folder').value;
function mark(key, state='review') {
  for(const row of rows.children) {
    const active = row.dataset.key===key;
    row.dataset.state=active ? state : '';
    row.setAttribute('aria-current', String(active));
  }
}
function cancel(message) {
  if(stage==='committing') return; // The host took the final snapshot.
  window.voice?.clear();
  paused=null;
  fileReview=null;
  pickedRow=null;
  guided=pendingReference=null;
  by('row-location').hidden=true;
  generation++; task=''; armed=planning=false; selected=folder='';reviewedRow=null;
  expires=readyAt=0;
  documentRequested=false;documentDraft=null;
  by('document-details').hidden=true;
  by('work').textContent='Your request';
  showDocumentOption(currentSource());
  mark(''); phase('idle');
  by('save').disabled=true;
  by('save').textContent='Save file';
  by('filename').hidden=true;
  by('copy-destination').hidden=true;
  by('review').textContent=message;
}
function available() {
  return Array.from(rows.children).filter(el=>el.isConnected && el.checkVisibility({opacityProperty:true,visibilityProperty:true}))
    .map(el=>[el.dataset.key,el.querySelector('b')?.textContent,el.dataset.file]);
}
function valid(g, key) {
  const identities = available().filter(r=>r[0]===key);
  return g===generation && visible() && identities.length===1 &&
    (!folder || folder===destination()) && (!expires || performance.now()<expires);
}
function stillHere(item) {
  if(!item || performance.now()>=item.until || !visible() ||
      item.row.parentElement!==rows || item.row.dataset.key!==item.key ||
      item.row.dataset.file!==item.file || item.row.querySelector('b')?.textContent!==item.label ||
      item.destination!==destination() || item.option!==by('folder').selectedOptions[0] ||
      item.destinationText!==item.option.text)return false;
  const matches=available().filter(r=>r[0]===item.key || r[1]===item.label);
  return matches.length===1 && matches[0][0]===item.key;
}
function trackGuide() {
  if(!guided)return;
  const at=available().findIndex(row=>row[0]===guided.key);
  if(at<0 || !stillHere(guided) || guided.row.dataset.state!=='guide')
    return cancel('The highlighted file changed. Ask again.');
  by('row-location').textContent='Row '+(at+1)+' of '+available().length;
}
function guideFile({g,key,label,file,suggested}) {
  if(!planning || !valid(g,key) || documentRequested || paused || pickedRow)return false;
  const row=Array.from(rows.children).find(el=>el.dataset.key===key);
  const option=by('folder').selectedOptions[0];
  expires=performance.now()+45000;
  const item={g,row,key,label,file,until:expires,destination:destination(),
    option,destinationText:option.text};
  if(!stillHere(item))return false;
  pendingReference=null;guided=item;
  planning=armed=false;
  mark(key,'guide');phase('guided');
  by('save').disabled=true;
  by('work').textContent='File location';
  by('filename').textContent=file;by('filename').hidden=false;
  by('row-location').hidden=false;trackGuide();
  by('review').textContent=suggested
    ? 'Possible match from the name alone. Check the blue row. Type “Save it” only if this is the right file.'
    : 'Highlighted in blue. Type “Save it” to review this file. Nothing has been saved.';
  by('request').focus({preventScroll:true});by('request').select();
  if(copying)row.scrollIntoView({block:'nearest'});
  return true;
}
function currentSource() {
  if(!documentsEnabled || !savedSource || savedSource.folder!==destination())return false;
  const {key,row,file,label}=savedSource;
  return row.parentElement===rows && row.dataset.key===key && row.dataset.file===file &&
    row.querySelector('b')?.textContent===label &&
    available().filter(item=>item[0]===key || item[1]===label).length===1 &&
    row.checkVisibility({opacityProperty:true,visibilityProperty:true});
}
function samePausedFile() {
  const p=paused;
  return p && p.row.parentElement===rows && p.row.dataset.key===p.key &&
    p.row.dataset.file===p.file && p.row.querySelector('b')?.textContent===p.label &&
    p.row.checkVisibility({opacityProperty:true,visibilityProperty:true}) &&
    destination()===p.folder && by('folder').selectedOptions[0]===p.option &&
    p.option.text===p.destination && request()===p.request &&
    available().filter(row=>row[0]===p.key || row[1]===p.label).length===1;
}
function pauseSave() {
  if(documentRequested || !['pending','holding'].includes(stage))return;
  if(!validFile(generation,selected))return stopNow();
  const option=by('folder').selectedOptions[0];
  const item={row:reviewedRow,key:selected,label:reviewedRow.querySelector('b')?.textContent,
    file:reviewedRow.dataset.file,folder,option,destination:option.text,request:request()};
  cancel('Save paused. Review the file again to continue.');
  paused=item;
  if(!samePausedFile())return cancel('The paused file or destination changed.');
  phase('paused');
  by('resume').focus({preventScroll:true});
}
by('pause').onclick=e=>{if(e.isTrusted)pauseSave();};
by('resume').onclick=e=>{
  if(!e.isTrusted || stage!=='paused')return;
  if(!visible() || !samePausedFile())return cancel('The paused file or destination changed.');
  planning=true;task=copying?'pick':'prepare';phase('reading');
  if(copying){pickedRow=paused.row;selected=paused.key;}
  by('review').textContent='Checking the paused file and destination…';
};
// Moving the original node is allowed. Losing the row, substituting it,
// or changing the selected item's name invalidates the review.
new MutationObserver(records=>{
  const reference=guided || pendingReference;
  if(reference && (!stillHere(reference) || records.some(r=>reference.row.contains(r.target))))
    return cancel('The highlighted file changed. Ask again.');
  if(guided)trackGuide();
  if(paused && (!samePausedFile() || records.some(r=>paused.row.contains(r.target))))
    return cancel('The paused file or destination changed.');
  if(savedSource && (!currentSource() || records.some(r=>savedSource.row.contains(r.target)))) {
    forgetSource();
    if(documentRequested)cancel('The saved source changed. Document cancelled.');
  }
  if(!reviewedRow || !['review','pending','holding','writing'].includes(stage))return;
  if(!reviewedRow.isConnected || !valid(generation,selected) ||
      records.some(record=>reviewedRow.contains(record.target)) ||
      available().filter(r=>r[1]===reviewedRow.querySelector('b')?.textContent).length!==1)
    cancel('The selected file changed. Review again.');
}).observe(rows,{childList:true,subtree:true,characterData:true,attributes:true,
  attributeFilter:['data-key','data-file','hidden','style']});
by('command').onsubmit=e=>{
  e.preventDefault();
  if(!e.isTrusted || !visible() || stage==='committing')return;
  const reference=stillHere(guided) && guided.row.dataset.state==='guide' ? guided : null;
  cancel('Checking the current queue…');
  pendingReference=reference;
  showDocumentOption(false);
  planning=true;task=documentsEnabled?'route':'prepare';phase('reading');
};
by('describe').onclick=e=>{
  if(!e.isTrusted || !visible() || by('search-options').hidden || stage==='committing')return;
  cancel('Looking for one matching name on this computer…');
  forgetSource();
  planning=true;task='describe';phase('reading');
};
// The host interprets the instruction. Recheck its exact text and generation
// before using the saved reference or clearing it for a new file request.
function routeRequest({g,text,documentFollowup}) {
  if(g!==generation || !planning || stage!=='reading' || text!==request() || !visible())return null;
  if(documentFollowup)requestDocument();
  else {forgetSource();task='prepare';}
  return poll();
}
function edited(field){
  if(stage==='guided' && field==='Request')return;
  if(stage==='idle' && !armed && !planning){
    by('review').textContent='Choose Review file to check the request.';
    return;
  }
  cancel(field+' changed. Review again.');
}
by('request').oninput=()=>edited('Request');
by('folder').onchange=()=>{forgetSource();edited('Destination');};
by('speak').addEventListener('click',e=>{if(e.isTrusted)forgetSource();},true);
by('takeover').onchange=()=>{
  if(preparing())stopNow();
};
function bindSave(g,key,nextTask='save') {
  // Do not reuse a pressed control for a replacement review. In particular
  // releasing a pointer held across Escape must not approve the next file.
  const previous=by('save'), button=previous.cloneNode(false);
  previous.replaceWith(button);
  button.onclick=e=>{
    if(!e.isTrusted || button!==by('save') || !armed || !valid(g,key))return;
    if(nextTask==='save' && (!validFile(g,key) || button.textContent!=='Save '+fileReview.file)){
      cancel('File review changed. Review again.');
      return;
    }
    if(nextTask==='createDocument' && !validDocument(g,key,folder)) {
      cancel('Document review changed. Review again.');
      return;
    }
    button.disabled=true;
    armed=false;task=nextTask;phase('pending');
  };
}
function stopNow() {
  if(stage!=='complete')cancel(documentRequested?'Stopped. Document cancelled.':'Stopped. No further file will be saved.');
}
by('stop').onclick=stopNow;
addEventListener('keydown',e=>{
  if(e.key==='Escape') cancel('Stopped by Escape.');
  if(e.key==='Enter' && e.repeat) e.preventDefault();
},true);
for(const name of ['pointerdown','touchstart','wheel','keydown']){
  addEventListener(name,e=>{
    if(!e.isTrusted || e.key==='Escape' || (e.key==='F8' && !visible()))return;
    // A button click occurs on release. Stop must work on the press, even
    // when a pointer or Space is held past the last possible save time.
    if(preparing()){
      const shortcut=name==='keydown' && e.key==='F8';
      const onPause=e.target.closest?.('#pause') &&
        (name==='pointerdown' || name==='touchstart' || (name==='keydown' && ['Enter',' '].includes(e.key)));
      if(!by('pause').hidden && (shortcut || onPause)){
        e.preventDefault();
        return pauseSave();
      }
      return stopNow();
    }
    if(!armed && !planning)return;
    if(e.key==='Tab' || e.key==='Shift')return;
    if(e.target.closest?.('#stop'))return stopNow();
    if(armed && e.target.closest?.('#takeover-option') &&
       (name==='pointerdown'||name==='touchstart'||e.key===' '))return;
    if(armed && e.target===by('save') && !by('save').disabled &&
       (name==='pointerdown'||name==='touchstart'||e.key==='Enter'||e.key===' '))return;
    if(!window.voice?.isFinishGesture(e))cancel('Manual input. Review again.');
  },true);
}
addEventListener('blur',()=>{if(stage!=='complete'&&!window.voice?.prompting())cancel('Focus changed. Review again.');});
document.addEventListener('visibilitychange',()=>{if(document.hidden&&stage!=='complete')cancel('Window hidden. Review again.');});
function rotate() {
  if(rows.childElementCount>1)rows.append(rows.firstElementChild);
}
function addRowReview(row, key, label, filename) {
  // A filename can itself contain a veto such as "Do Not Distribute".
  // A physical selection identifies the file without interpreting its name.
  const pick=document.createElement('button');
  pick.type='button';pick.className='pick';pick.textContent='Review';
  pick.setAttribute('aria-label','Review '+filename);
  let pressed=null;
  const remember=e=>{
    if(e.isTrusted && !e.repeat)pressed=generation;
  };
  pick.onpointerdown=remember;
  pick.onkeydown=e=>{if(e.key===' '||e.key==='Enter')remember(e);};
  pick.onclick=e=>{
    if(!e.isTrusted || stage==='committing' || !visible() || (e.detail && pressed===null))return;
    const previous=pressed;pressed=null;
    if(previous!==null && previous!==generation)return;
    if(!copying || row.parentElement!==rows || pick.parentElement!==row ||
        row.dataset.key!==key || row.dataset.file!==filename ||
        row.querySelector('b')?.textContent!==label || !valid(generation,key))return;
    cancel('Checking the selected original and destination…');
    by('request').value=filename;
    pickedRow=row;selected=key;planning=true;task='pick';phase('reading');
  };
  row.append(pick);
}
function setup({catalog,folders,note,reorder,voiceEnabled,voiceUnavailable,documentEnabled,portable,localFiles,searchEnabled}) {
  documentsEnabled=documentEnabled===true;
  copying=localFiles===true;
  if(copying){
    document.title='Glide · Selected files';
    document.querySelector('.identity span').textContent='Local copy';
    by('heading').textContent='Save a copy of a selected file';
    by('description').textContent='Choose Review beside a file or type its name. Check the copy and destination before saving.';
    by('scope').textContent='Only the files you selected are available. Their contents stay outside the browser.';
    by('available').textContent='Selected files';
    rows.setAttribute('aria-label','Selected files');
    by('voice-help').textContent='Say “Show” followed by one of the names on this page. Voice selection stays local.';
  }
  documentEngine=portable?'Glide’s built-in DOCX writer':'LibreOffice Writer';
  for(const {key,label,filename,size} of catalog) {
    const el=document.createElement('div');
    el.className='row'; el.setAttribute('role','listitem');
    el.dataset.key=key;el.dataset.file=filename;
    el.innerHTML='<span class="icon"><svg width="18" height="20" viewBox="0 0 18 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" aria-hidden="true"><path d="M3 1h8l4 4v14H3Z M11 1v5h4M6 10h6M6 14h5"/></svg></span><b></b><small></small>';
    el.querySelector('b').textContent=label;
    el.querySelector('small').textContent=filename.split('.').pop().toUpperCase()+' · '+size+' B';
    if(copying) {
      el.querySelector('small').textContent=filename+' · '+size+' B';
      addRowReview(el,key,label,filename);
    }
    rows.append(el);
  }
  for(const [key,label] of folders) by('folder').add(new Option(label,key));
  by('note').textContent=note;
  by('search-options').hidden=!searchEnabled;
  if(reorder) interval=setInterval(rotate,2300);
  else by('motion').textContent=copying?'On this computer':'Local samples';
  if(voiceUnavailable)by('voice-help').textContent='A name is too long for voice selection. Choose Review beside a file or type its name.';
  by('voice-help').hidden=!voiceEnabled && !voiceUnavailable;
  by('voicebox').hidden=!voiceEnabled;
  by('request').focus();
}
function poll() {
  if(expires && performance.now()>=expires && stage!=='committing')
    cancel('Review expired. Check the file again.');
  if(pendingReference && !stillHere(pendingReference))
    cancel('The highlighted file changed. Ask again.');
  const out={g:generation,task,stage,rows:available(),folder:destination(),
    reference:pendingReference ? [pendingReference.g,pendingReference.key] : null,
    text:paused && planning ? paused.label : request(),selected,ready:stage==='holding' && performance.now()>=readyAt};
  task='';
  return out;
}
function reviewFile({g,key,file,spoken,followed}) {
  if(documentRequested || !planning || !valid(g,key))return false;
  if(followed && (!stillHere(pendingReference) || pendingReference.key!==key ||
      pendingReference.file!==file))return false;
  pendingReference=null;
  if(pickedRow && (pickedRow.parentElement!==rows || pickedRow.dataset.key!==key ||
                    pickedRow.dataset.file!==file || selected!==key))return false;
  if(paused && (!samePausedFile() || paused.key!==key || paused.file!==file))return false;
  const resumed=paused;
  paused=null;
  if(spoken && !voice.finish(g,null))return false;
  planning=false; armed=true; folder=destination(); selected=key;
  reviewedRow=Array.from(rows.children).find(row=>row.dataset.key===key);
  fileReview={file,request:request(),destination:by('folder').selectedOptions[0]?.text};
  mark(key); phase('review'); expires=performance.now()+45000;
  by('filename').hidden=false;by('filename').textContent=file;
  if(copying){
    by('copy-destination').textContent='To '+fileReview.destination;
    by('copy-destination').hidden=false;
    by('work').textContent='Review local copy';
    by('copy-destination').scrollIntoView({block:'nearest'});
  }
  if(resumed)by('work').textContent='File overview';
  by('review').textContent=resumed
    ? 'Save '+file+' to '+resumed.destination+'? Review this request and choose Save to continue.'
    : 'Check the file and destination. Existing files stay untouched.';
  bindSave(g,key);
  by('save').textContent='Save '+file;
  by('save').disabled=false;
  by('stop').focus({preventScroll:true});
  return true;
}
function validFile(g,key) {
  return !documentRequested && fileReview && key===selected && valid(g,key) &&
    fileReview.request===request() && reviewedRow?.parentElement===rows &&
    reviewedRow.dataset.key===key && reviewedRow.dataset.file===fileReview.file &&
    by('filename').textContent===fileReview.file && !by('filename').hidden &&
    (!copying || (!by('copy-destination').hidden &&
      by('copy-destination').textContent==='To '+fileReview.destination)) &&
    fileReview.destination===by('folder').selectedOptions[0]?.text;
}
function download({g,key,name,body,delay}) {
  if(copying || stage!=='pending' || !validFile(g,key) || name!==fileReview.file)return null;
  const link=document.createElement('a');
  link.download=name;
  link.href=URL.createObjectURL(new Blob([body],{type:'text/plain'}));
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),10000);
  prepareCopy(delay);
  return link.href;
}
function holdCopy({g,key,delay}) {
  if(!copying || stage!=='pending' || !validFile(g,key))return false;
  prepareCopy(delay);
  return true;
}
function prepareCopy(delay) {
  phase('holding');readyAt=performance.now()+delay;
  by('review').textContent=by('takeover').checked
    ? 'Preparing a local copy. Move the mouse on this page or press Escape to cancel.'
    : 'Preparing a local copy. Press Escape or change the request to cancel.';
  by('save').textContent='Preparing…';
}
function claim({g,key}) {
  if(stage!=='holding' || performance.now()<readyAt || !validFile(g,key))return null;
  const current=available();
  if(documentsEnabled && reviewedRow) {
    const [,label,file]=current.find(row=>row[0]===key);
    claimedSource={key,folder,row:reviewedRow,label,file};
  }
  lockCommit();
  by('review').textContent='Saving the verified file…';
  return current;
}
function lockCommit() {
  for(const pick of rows.querySelectorAll('.pick'))pick.disabled=true;
  phase('committing');
  for(const id of ['save','stop','request','folder','prepare','describe','speak','manual','extended','takeover'])by(id).disabled=true;
}
function unlockCommit() {
  for(const pick of rows.querySelectorAll('.pick'))pick.disabled=false;
  for(const id of ['stop','request','folder','prepare','describe','speak','manual','takeover'])by(id).disabled=false;
  by('extended').disabled=by('manual').checked;
}
function settled({g,ok,canMakeDocument}) {
  if(documentRequested || stage!=='committing' || g!==generation)return;
  unlockCommit();
  by('work').textContent='Your request';
  phase(ok?'complete':'idle');
  expires=0;by('save').textContent='Save file';
  by('review').textContent=ok?'Saved and verified.':'Could not save. Check the original, destination and any existing file.';
  if(!ok)mark('');
  if(ok && canMakeDocument===true && documentsEnabled) {
    savedSource=claimedSource;
    if(currentSource())showDocumentOption(true);
    else forgetSource();
  }
  claimedSource=null;
}

function requestDocument() {
  if(stage==='committing' || !visible())return;
  cancel('Checking the saved source…');
  if(!currentSource()) {
    by('review').textContent='Save a text file in this destination first.';
    return;
  }
  showDocumentOption(false);
  documentRequested=planning=true;
  selected=savedSource.key;folder=savedSource.folder;reviewedRow=savedSource.row;
  task='prepareDocument';phase('reading');
}
by('make-document').onclick=e=>{
  if(e.isTrusted && !by('make-document').hidden)requestDocument();
};
function reviewDocument({g,key,folder:dest,file,title,body}) {
  if(!documentRequested || !planning || !currentSource() || !valid(g,key) ||
     key!==selected || dest!==folder || ![file,title,body].every(s=>typeof s==='string' && s.length))return false;
  documentDraft={file,title,body,request:request(),destination:by('folder').selectedOptions[0].text};
  by('document-source').textContent=savedSource.file;
  by('document-destination').textContent=documentDraft.destination;
  by('document-title').textContent=title;by('document-body').textContent=body;
  by('work').textContent='Document preview';
  by('document-details').hidden=false;
  by('filename').textContent=file;by('filename').hidden=false;
  by('review').textContent=documentEngine+' will create a new document. Press Stop to change your request.';
  planning=false;armed=true;expires=performance.now()+45000;
  mark(key);phase('review');bindSave(g,key,'createDocument');
  by('save').textContent='Create '+file;by('save').disabled=false;
  by('stop').focus({preventScroll:true});
  return true;
}
function validDocument(g,key,dest) {
  return documentRequested && documentDraft && key===selected && dest===folder &&
    currentSource() && valid(g,key) && request()===documentDraft.request &&
    !by('filename').hidden && by('filename').textContent===documentDraft.file &&
    !by('document-details').hidden && by('document-source').textContent===savedSource.file &&
    by('document-style').textContent==='Title · Heading 1' &&
    by('document-title').textContent===documentDraft.title && by('document-body').textContent===documentDraft.body &&
    by('folder').selectedOptions[0]?.text===documentDraft.destination &&
    by('document-destination').textContent===documentDraft.destination;
}
function startDocument({g,key,folder:dest}) {
  if(stage!=='pending' || !validDocument(g,key,dest))return false;
  phase('writing');
  by('save').textContent='Creating…';
  by('review').textContent=by('takeover').checked
    ? 'Preparing with '+documentEngine+'. Move the mouse on this page or press Escape to cancel.'
    : 'Preparing with '+documentEngine+'. Press Escape to cancel.';
  return true;
}
function claimDocument({g,key,folder:dest}) {
  if(stage!=='writing' || !validDocument(g,key,dest))return null;
  const snapshot=available();
  lockCommit();by('review').textContent='Saving the verified document…';
  return snapshot;
}
function settledDocument({g,ok}) {
  if(!documentRequested || stage!=='committing' || g!==generation)return;
  unlockCommit();
  if(ok || !currentSource())forgetSource();
  else showDocumentOption(true);
  documentRequested=false;documentDraft=null;
  by('document-details').hidden=true;
  by('work').textContent='Your request';
  phase(ok?'complete':'idle');expires=0;
  by('save').textContent='Save file';
  by('review').textContent=ok?'Document saved and verified.':'Could not save the document. Check for an existing file or a changed folder.';
  if(!ok)mark('');
}
