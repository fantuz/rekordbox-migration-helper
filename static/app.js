const preferences={get(key){try{return localStorage.getItem(key);}catch{return null;}},set(key,value){try{localStorage.setItem(key,value);}catch{}},remove(key){try{localStorage.removeItem(key);}catch{}}};
const $ = s => document.querySelector(s);
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const trackIdentifier = id => id == null || id === ''
  ? ''
  : '<bdi class="track-id" dir="ltr">'+esc(id)+'</bdi>';
const catalogTrackIdentifier = ids => Object.entries(ids || {}).filter(([,record])=>record?.track_id)
  .map(([provider,record])=>'<bdi class="track-id catalog-track-id" dir="ltr">'+
    esc((provider==='beatport'?'Beatport':provider)+' · '+record.track_id)+'</bdi>').join('');
const num = n => I18n.number(Number(n || 0));
const trackCount = count => I18n.t('{count} tracks',{count:Number(count || 0)});
const date = d => d ? I18n.date(d) : I18n.t("Unknown");
// Saved snapshots retain an ISO-8601 timestamp. Display the browser's local
// time with its time-zone abbreviation; older date-only values stay date-only.
const snapshotMoment = value => {
  if(!value)return I18n.t("Unknown");
  const raw=String(value),dateOnly=raw.match(/^(\d{4})-(\d{2})-(\d{2})$/u);
  const options=/[T ]\d{2}:\d{2}/u.test(raw)
    ?{year:'numeric',month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',timeZoneName:'short'}
    :{year:'numeric',month:'short',day:'numeric'};
  // A legacy date-only value represents a calendar day, not UTC midnight.
  const localDay=dateOnly?new Date(Number(dateOnly[1]),Number(dateOnly[2])-1,Number(dateOnly[3])):value;
  return I18n.date(localDay,options);
};
const bytes = value => {
  const n=Number(value || 0),units=["B","KiB","MiB","GiB","TiB","PiB"];
  let unit=0;
  while(n>=1024**(unit+1) && unit<units.length-1)unit++;
  return I18n.number(n/1024**unit,{maximumFractionDigits:1})+" "+units[unit];
};
const autoCue = c => ["cue(auto)", "1.1bars"].includes((c.Comment || "").trim().toLowerCase());
let token = "", session = null, filter = "all", offset = 0, total = 0, selected = null, chosen = null, batchMode = null, busy = false;
let searchTimer;
let currentGroup=null, groupMode=false;
let pairLoadRevision=0;
// The rows of the loaded page and its offset in the filtered result.
let pageRows=[],pageStart=0;
let workspace=null,analyzerInfo=null,storageAudit=null,storageOffset=0;
let resumeTarget=null,uploadAttempt=null;
const activeUploads=new Set();
let mutatingRequests=0;
const metadataFields=["album","artist","genre","label","format","bpm_min","bpm_max","bitrate_min","playlist","availability"];
function scopeValues() {return {q:$("#search").value,feature:$("#feature-filter").value,min:$("#stats-min").value || "0",max:$("#stats-max").value,cohort:$("#stats-cohort").value,evidence:evidenceValue(),...Object.fromEntries(metadataFields.map(k=>[k,$("#filter-"+k).value]))};}
const evidenceLabels={
  get files_found_both(){return I18n.t("Both files found in scanned roots");},
  get content_hash_agrees(){return I18n.t("Last file hash verification agreed");},
  get content_hash_differs(){return I18n.t("Last file hash verification differed");},
  get preview_agrees(){return I18n.t("Saved preview fingerprints agree");},
  get recorded_path_agrees(){return I18n.t("A recorded path agrees");},
  get current_path_agrees(){return I18n.t("Current recorded path agrees");},
  get metadata_agrees(){return I18n.t("Title and artist agree");},
  get cue_set_agrees(){return I18n.t("Full cue positions agree");},
  get auto_only_both(){return I18n.t("Both siblings have only auto cues");},
  get no_cues_both(){return I18n.t("Neither sibling has cues");},
  get manual_present(){return I18n.t("Other / manual cues are present");},
  get grid_agrees(){return I18n.t("Saved beat grids agree");},
  get grid_differs(){return I18n.t("Saved beat grids differ");},
  get grid_close(){return I18n.t("Saved beat grids differ by at most 1 ms");},
  get grid_bar_start_differs(){return I18n.t("Saved beat grids number the bars from another beat");},
  get grid_offset(){return I18n.t("Saved beat grids are offset by a constant time");},
  get grid_tempo_octave(){return I18n.t("Saved beat grids are at half or double tempo");},
  get grid_mp3_delay(){return I18n.t("An MP3's start delay may explain the grid offset");},
  get rated(){return I18n.t("At least one sibling is starred");},
  get rating_conflict(){return I18n.t("Star ratings conflict");},
  get played(){return I18n.t("A saved play count is positive");},
  get history(){return I18n.t("A saved play history is available");},
  get recency_differs(){return I18n.t("Added dates differ");},
  get both_in_xml(){return I18n.t("Both siblings appear in the XML");},
  get input_mismatch(){return I18n.t("ZIP / XML cue versions differ");},
  get waveform_close(){return I18n.t("Saved waveforms agree within the tolerance");},
  get sampler_slot(){return I18n.t("A Sampler slot uses one of the copies");}
};
const recordedEvidenceMessages={
  isrc_agrees:"Same recorded ISRC",
  isrc_differs:"Recorded ISRCs differ",
  duration_close:"Recorded durations within 2 seconds",
  duration_differs:"Recorded durations differ by more than 2 seconds",
  size_agrees:"Same recorded size",
  size_differs:"Recorded sizes differ",
  extension_differs:"Recorded file extensions differ"
};
const recordedEvidenceLabels=()=>Object.entries(recordedEvidenceMessages).map(([key,label])=>[key,I18n.t(label)]);
let evidenceSelected=new Set();
function evidenceValue() {return [...evidenceSelected].join(",");}
function renderEvidence(facets={}) {
  const host=$("#evidence-filters");
  const focused=host.contains(document.activeElement) && document.activeElement.dataset.evidence;
  host.innerHTML=[...Object.entries(evidenceLabels),...recordedEvidenceLabels()].map(([key,label])=>'<label><input type="checkbox" data-evidence="'+key+'" '+(evidenceSelected.has(key)?"checked":"")+'><span>'+esc(label)+'</span><b>'+num(facets[key] || 0)+'</b></label>').join("");
  host.querySelectorAll("[data-evidence]").forEach(el=>el.onchange=wrap(async()=>{
    if (el.checked) evidenceSelected.add(el.dataset.evidence);else evidenceSelected.delete(el.dataset.evidence);
    offset=0;await loadPairs();
  }));
  if(focused)host.querySelector('[data-evidence="'+CSS.escape(focused)+'"]')?.focus({preventScroll:true});
}
function $$(s) {return [...document.querySelectorAll(s)];}
async function api(url, options = {}) {
  const {feedback=true,download=false,timeoutMs,...requestOptions}=options;
  // Use AbortController rather than AbortSignal.timeout, absent on older Safari.
  const controller=timeoutMs?new AbortController():null;
  const deadline=controller?setTimeout(()=>controller.abort(),timeoutMs):null;
  if(controller)requestOptions.signal=controller.signal;
  const finish=feedback?Activity.begin():()=>{};
  const method=options.method || 'GET',mutation=method!=='GET';if(mutation)mutatingRequests++;
  try{
    const workspace=session?{id:session.id,revision:session.revision}:null;
    const res = await fetch(url, { ...requestOptions, headers: {"Content-Type":"application/json","X-Workbench-Token":token,
      ...(workspace?{"X-Workbench-Workspace":workspace.id,"X-Workbench-Revision":workspace.revision||''}:{}),...(options.headers || {})}})
      .catch(error=>{
        if(error.name==='AbortError' && !controller?.signal.aborted)throw error;
        throw Activity.failure(url,method,'network');
      });
    if(res.ok && mutation && session?.id===workspace?.id && session?.revision===workspace?.revision &&
       res.headers.get('X-Workbench-Workspace')===workspace?.id)
      session.revision=res.headers.get('X-Workbench-Revision');
    if(res.ok && download)return await res.blob();
    const body = await res.json().catch(error=>{
      if(controller?.signal.aborted)throw Activity.failure(url,method,'network');
      if(error.name==='AbortError')throw error;
      throw Activity.failure(url,method,'format',res.status);
    });
    if (!res.ok) {
      if(res.status===409 && body?.conflict==='workspace')window.dispatchEvent(new CustomEvent('workbench-stale',{detail:{url}}));
      throw Activity.failure(url,method,'response',res.status,unexpectedError(body) || (typeof body?.error==='string'?I18n.error(body.error,body.error_key,body.error_params):''));
    }
    return body;
  }finally{if(deadline!==null)clearTimeout(deadline);if(mutation)mutatingRequests--;finish();}
}
function notify(text, error=false, origin) {
  Activity.notify(text,error,origin);
}
function notifyError(error){notify(error,true);}
function wrap(fn) {
  return async e => {
    const origin=e?.submitter || e?.currentTarget || document.activeElement,finish=Activity.begin();
    try{await fn(e);}
    catch(error){notify(error,error?.name!=='OperationCancelled',origin);}
    finally{finish();}
  };
}
const cancellingLabel='Cancelling at the next safe checkpoint';
// An unplanned server failure names only a short reference that also appears in the application log.
function unexpectedError(body){
  return /^[0-9a-f]{8}$/u.test(body?.reference ?? '')?I18n.t('Library Workbench could not complete this request because of an unexpected error. Quote reference {reference} when reporting it.',{reference:body.reference}):'';
}
// Jobs this tab follows in the progress dialog, so it can follow them again after a reload.
const trackedJobs={
  key:'library-workbench.jobs.v1',
  read(){try{const value=JSON.parse(sessionStorage.getItem(this.key) || '[]');return Array.isArray(value)?value.filter(id=>typeof id==='string'):[];}catch{return [];}},
  write(ids){try{if(ids.length)sessionStorage.setItem(this.key,JSON.stringify(ids));else sessionStorage.removeItem(this.key);}catch{}},
  add(id){const ids=this.read();if(!ids.includes(id))this.write([...ids,id]);},
  remove(id){this.write(this.read().filter(item=>item!==id));}
};
const activePolls=new Map();
let progressCancel=null,progressOwner=null,progressCancelling=false,pollBusyBaseline=false;
function progress(n, text, cancel, cloud=null, cancelRequested=false) {
  const cancelButton=$("#progress-cancel");
  if(cancel && cancel!==progressCancel){progressCancel=cancel;progressCancelling=false;cancelButton.disabled=false;}
  if(cancelRequested){progressCancelling=true;cancelButton.disabled=true;}
  const measured=window.CloudOperations?.render(progressCancelling&&cloud?{...cloud,phase:cancellingLabel}:cloud);
  const value=measured?measured.percent:Number.isFinite(n)?Math.max(0,Math.min(100,n)):null;
  cancelButton.hidden=!progressCancel;
  const label=measured?measured.label:progressCancelling?I18n.t(cancellingLabel):text;
  if($("#progress-label").textContent!==label)$("#progress-label").textContent=label;
  $("#progress-percent").textContent=value===null?'—':I18n.number(measured?Math.floor(value):Math.round(value))+'%';
  if(value===null)$("#progress-bar").removeAttribute('value');else $("#progress-bar").value=value;
  Activity.openProgress();
}
function finishProgress(){
  progressCancel=null;progressCancelling=false;$("#progress-cancel").hidden=true;
  progressOwner=null;window.CloudOperations?.render(null);
  Activity.finishProgress();
}
$("#progress").addEventListener('cancel',event=>event.preventDefault());
$("#progress-stop").onclick=wrap(()=>openCleanupDialog());
$("#progress-cancel").onclick=wrap(async()=>{
  const cancel=progressCancel,button=$("#progress-cancel");
  if(!cancel || button.disabled)return;
  const label=$("#progress-label"),previous=label.textContent;
  button.disabled=true;
  progressCancelling=true;
  label.textContent=I18n.t(cancellingLabel);
  try{await cancel();}
  catch(error){
    if(progressCancel===cancel){progressCancelling=false;button.disabled=false;label.textContent=previous;}
    throw error;
  }
});
function pollMessage(state){
  if(!state?.message)return I18n.t('Working');
  if(state.queued && typeof state.waiting_for==='string'){
    const title=state.waiting_for;
    // The API still serves its original text to other clients. Do not expose
    // an unknown English job title inside a translated notice.
    if(I18n.has(title))return I18n.t('Waiting for: {job}',{job:I18n.t(title)});
    if(I18n.language!=='en')return I18n.t('Waiting for another operation to finish.');
    return I18n.t('Waiting for: {job}',{job:title});
  }
  if(state.message_key && I18n.has(state.message_key))
    return (state.message_prefix ?? '')+I18n.t(state.message_key,state.message_params ?? {});
  return I18n.has(state.message)?I18n.t(state.message):state.message;
}
function renderPoll(entry) {
  if(progressOwner!==entry.owner)return;
  entry.presented=true;
  const state=entry.state,detail=state?.cloud_progress || entry.cloud;
  if(!detail || !state || state.status==='running'){
    progress(state?.progress,entry.reconnecting?I18n.t('Reconnecting…'):pollMessage(state),entry.cancel,detail,state?.cancel_requested);
  }
}
async function poll(job,cloud=null,owner=Symbol(),{scoped=false,cancelButton=null,onProgress=null}={}) {
  const url='/api/tasks/'+encodeURIComponent(job);
  const entry={owner,cloud,presented:false,state:null,cancel:()=>api(url+'/cancel',{method:'POST',body:'{}'})};
  if(!scoped){
    trackedJobs.add(job);
    if(!activePolls.size)pollBusyBaseline=busy;
    activePolls.set(owner,entry);
    busy=true;
    if(!cloud)progressOwner=owner;
    renderPoll(entry);
  }else if(cancelButton){
    cancelButton.onclick=wrap(async()=>{
      if(cancelButton.disabled)return;
      cancelButton.disabled=true;
      try{await entry.cancel();}
      catch(error){cancelButton.disabled=false;throw error;}
    });
  }
  try {
    // A lost connection or a server error is retried for about a minute: the job keeps running
    // on the server. Only a terminal state or a missing job (404) ends the wait.
    let lostSince=null,retries=0;
    while (true) {
      let state;
      try{state=await api(url,{feedback:false});}
      catch(error){
        const status=Activity.responseStatus(error);
        if(error?.name==='AbortError' || (status!==null && status<500))throw error;
        lostSince??=Date.now();
        if(Date.now()-lostSince>60000)throw error;
        entry.reconnecting=true;
        if(!scoped)renderPoll(entry);
        await new Promise(resolve=>setTimeout(resolve,Math.min(900*2**retries++,8000)));
        continue;
      }
      lostSince=null;retries=0;entry.reconnecting=false;
      entry.state=state;
      if(state.xml_memory_warning && !entry.memoryWarningShown && state.status==='running'){
        entry.memoryWarningShown=true;
        notify(I18n.t('This XML analysis may need {estimate} MiB of memory. The current budget is {budget} MiB. You can cancel and try a smaller export.',state.xml_memory_warning));
      }
      if (state.status==="error") {
        const detail=unexpectedError(state) || (state.message_key || state.message
          ? I18n.error(state.message,state.message_key,state.message_params) : '');
        throw Activity.failure(url,'GET','task',null,detail);
      }
      if (state.status==="cancelled") {const error=new Error(I18n.t('Operation cancelled. Completed reports and decisions are kept.'));error.name='OperationCancelled';throw error;}
      if (state.status==="complete") return state.result;
      onProgress?.(state);
      if(!scoped)renderPoll(entry);
      else if(cancelButton && state.cancel_requested)cancelButton.disabled=true;
      await new Promise(resolve=>setTimeout(resolve,900));
    }
  } finally {
    if(!scoped){
      trackedJobs.remove(job);
      activePolls.delete(owner);
      if(!activePolls.size)busy=pollBusyBaseline;
      if(progressOwner===owner){
        const previous=[...activePolls.values()].filter(item=>item.presented).at(-1);
        if(previous){progressOwner=previous.owner;renderPoll(previous);}
        else finishProgress();
      }
    }else if(cancelButton)cancelButton.onclick=null;
  }
}
function renderActivityReport(){
  const view=$('#view-activity'),source=window.Journeys?.context()?.source;
  const usesWorkspace=Boolean(session && (!source || source==='workspace'));
  const report=$('#report-download');
  report.hidden=!usesWorkspace;
  report.href=usesWorkspace?'/api/report?'+new URLSearchParams({workspace:session.id}):'#';
  $('#activity-empty').hidden=usesWorkspace;$('#activity-empty-actions').hidden=usesWorkspace;
  $('#activity-list').hidden=!usesWorkspace;
  if(!view.hidden){
    $('#collection-metrics').hidden=!usesWorkspace;
    $('.dataset-bar').hidden=!usesWorkspace;
  }
}
window.addEventListener('workbench-context',renderActivityReport);
$('#activity-open-lab').onclick=()=>showView('lab');
$('#activity-open-preparation').onclick=()=>showView('files');
function renderSession() {
  renderActivityReport();
  forgetXmlOnlyMerges();
  if (!session) return;
  const c=session.counts;
  $("#dataset-name").textContent=session.name || session.metadata.name;
  $("#dataset-check").textContent=" · "+session.metadata.input_check;
  $("#metric-tracks").textContent=num(c.tracks);
  $("#metric-pairs").textContent=num(c.pairs);
  $("#metric-xml").textContent=num(c.xml_tracks)+" "+I18n.t("tracks represented in the XML");
  $("#metric-ready").textContent=num(c.ready);
  $("#metric-auto").textContent=num(c.auto);
  $("#metric-staged").textContent=num(session.staged);
  $("#nav-staged").textContent=num(session.staged);
  $("#pair-count").textContent=num(c.pairs)+" "+I18n.t("candidate pairs");
  $("#policy").value=session.policy;
  $("#cloud-first").checked=session.cloud_first_keeper!==false;
  $("#reference-count").textContent=num(session.relocations)+" "+I18n.t("reference edits staged");
  $("#activity-list").innerHTML=session.events.slice().reverse().map(e=>'<div class="event"><time>'+esc(new Date(e.time).toLocaleTimeString(I18n.language, {hour:"2-digit",minute:"2-digit"}))+'</time><span>'+esc(e.text)+'</span></div>').join("");
  renderWorkflow();
}
function renderStorageNotice(storage) {
  // Stays until Retry finds free space again; saved work can still be read meanwhile.
  const notice=$("#storage-notice");notice.hidden=!storage?.low;
  if(storage?.low)I18n.text($("#storage-notice-text"),'The disk holding the Library Workbench data folder ({path}) is full: {free} free. Free space and retry.',{path:storage.data_dir,free:bytes(storage.free_bytes)});
}
$("#storage-retry").onclick=wrap(()=>refresh());
async function refresh() {
  const state=await api("/api/status"); token=state.token;session=state.session;
  renderStorageNotice(state.storage);$("#stop-desktop").hidden=!state.desktop;
  $(".version").textContent=I18n.t('Version')+' · '+(state.version || 'development');
  renderSession();
  // A saved workspace can be resumed while Prepare export is open. Its notice is read before the other views.
  const xmlOnlyMerges=$("#view-exports").hidden?null:loadXmlOnlyMerges();
  xmlOnlyMerges?.catch(()=>{});
  $("#stop-desktop").hidden=!state.desktop;$("#progress-stop").hidden=!state.desktop;
  $("#load-example").hidden=!state.example_available;
  if ($("#empty-example")) $("#empty-example").hidden=!state.example_available;
  if (session) {await loadPairs();await renderStatistics();
    const select=$("#filter-playlist"), old=select.value;
    select.innerHTML=("<option value=\"\">"+esc(I18n.t("Any playlist"))+"</option>")+(session.metadata.playlist_options || []).map(p=>'<option value="'+esc(p.id)+'">'+esc(p.name)+'</option>').join("");
    select.value=old;
  }
  await Promise.all([
    loadPresets(),
    loadWorkspace(),
    loadAnalyzer().then(loadStorageInfo),
    loadQuickExports(),
    xmlOnlyMerges
  ]);
  if (typeof loadLab === 'function') await loadLab();
  if (window.Journeys) await Journeys.load();
}

async function loadQuickExports() {
  const info=await api("/api/quick-export"),select=$("#quick-source"),old=select.value;
  const options=[];
  if(session) options.push(("<option value=\"session\">"+esc(I18n.t("Loaded XML/ZIP workspace ·"))+" ")+esc(trackCount(session.counts.tracks))+"</option>");
  options.push(...(info.snapshots || []).map(s=>'<option value="lab:'+esc(s.id)+'">'+esc(s.label)+' · '+esc(snapshotMoment(s.created))+'</option>'));
  options.push(...info.sources.map(s=>'<option value="'+esc(s.id)+("\">"+esc(I18n.t("Source snapshot ·"))+" "+"")+esc(snapshotMoment(s.created))+' · '+esc(trackCount(s.tracks))+"</option>"));
  select.innerHTML=options.join("") || ("<option value=\"\">"+esc(I18n.t("Load a workspace or analyze a source folder first"))+"</option>");
  const shared=window.Journeys?.context?.();
  const wanted=shared?(shared.snapshot?'lab:'+shared.snapshot:shared.source==='workspace'?'session':shared.source?.startsWith('capture:')?shared.source.slice(8):''):old;
  if([...select.options].some(o=>o.value===wanted))select.value=wanted;else if(shared)select.value='';
  updateQuickSource();
  $("#quick-directory").textContent=info.directory;
  $("#quick-history").innerHTML=info.exports.map(e=>'<article class="export-record"><div class="export-record-heading"><strong>'+esc(e.title)+'</strong><span>'+esc(new Date(e.created).toLocaleString(I18n.language))+'</span></div><p>'+esc(trackCount(e.tracks))+" \u00b7 "+esc(e.source_kind)+' · '+esc(I18n.t(({public:'Public summary',selected:'Selected track list',private:'Private explorer'})[e.preset] || 'Private explorer'))+' · '+esc(I18n.t(e.data_state==='working'?'Working metadata':'Captured metadata'))+' · '+(e.includes_paths?I18n.t("recorded paths included"):I18n.t("file paths excluded"))+'</p><div class="download-links">'+e.files.map(f=>'<a class="button secondary small" href="'+esc(f.download)+'">'+(f.kind==='html'?I18n.t("Standalone HTML"):I18n.t("Minisite ZIP"))+' ↓</a>').join("")+'<a class="text-button" href="/api/quick-export/'+esc(e.id)+("/report\">"+esc(I18n.t("Export details ↓"))+"</a></div><div class=\"folder-row\"><span>"+esc(I18n.t("Saved explorer folder"))+"</span><code>")+esc(e.directory)+'</code><button class="text-button" data-export-path="'+esc(e.directory)+("\">"+esc(I18n.t("Copy path"))+"</button></div></article>")).join("") || ("<p class=\"subtle\">"+esc(I18n.t("No offline explorers generated yet."))+"</p>");
  bindExportCopies();
}
function updateQuickSource() {
  const source=$("#quick-source").value;
  $("#quick-generate").disabled=!source || busy;
  $("#quick-scope").disabled=source!=="session";
  if(source!=="session")$("#quick-scope").value="all";
  if(window.SharingUI)SharingUI.refresh();
}
$("#quick-source").onchange=updateQuickSource;
$("#quick-export-form").onsubmit=wrap(async event=>{
  event.preventDefault();if(busy)return;
  const result=await api("/api/quick-export",{method:"POST",body:JSON.stringify({source:$("#quick-source").value,title:$("#quick-title").value,scope:$("#quick-scope").value,include_paths:$("#quick-paths").checked,...(window.SharingUI?SharingUI.options():{})})});
  await poll(result.job);await loadQuickExports();notify(I18n.t("Standalone HTML and offline minisite saved"));
});

function renderWorkflow() {
  const reference=session?.export_reference;
  $('#export-reference-target').disabled=!session || busy;
  $('#export-reference-target').value=reference?.requested || 'auto';
  $('#export-reference-target-state').textContent=!session?I18n.t('Load a library pair to begin.'):reference?.target?I18n.t('Export target: {target}. Recorded references are preserved unless explicitly edited.',{target:reference.target==='windows'?'Windows':'macOS'}):I18n.t('Source paths are mixed or unknown. Choose Windows or macOS before staging references or exporting.');
  $("#continue-review").disabled=!session;
  const acknowledged=!!session?.backup_acknowledged;
  const nativeVersion=String(session?.metadata?.version || "").split(".")[0]==="7";
  $("#export-pair").disabled=!session || busy || !acknowledged || !nativeVersion;
  $("#export-zip").disabled=!session || busy || !acknowledged || !nativeVersion;
  $("#export-xml").disabled=!session || busy || !acknowledged;
  $("#xml-only-merges-undo").disabled=!session || busy;
  $("#carried-grid-merges-keep").disabled=!session || busy;
  $("#backup-ack").checked=acknowledged;
  $("#backup-ack").disabled=!session || busy;
  $("#backup-ack-state").textContent=acknowledged?I18n.t("Acknowledged for this workspace ·")+" "+new Date(session.backup_acknowledged).toLocaleString(I18n.language):session?I18n.t("Acknowledge your separate backup to enable export. This records your statement; it does not verify restorability."):I18n.t("Load a workspace to acknowledge your backup.");
  $("#native-version-note").hidden=!session || nativeVersion;
  $("#paired-export-summary").textContent=session ? num(session.staged)+" "+I18n.t("staged merges ·")+" "+num(session.relocations)+" "+I18n.t("reference edits ·")+" "+num(session.metadata_override_fields)+" "+I18n.t("metadata fields ·")+" "+session.name : I18n.t("Load a library pair to begin.");
  if (!session) return;
  $("#workflow-session-title").textContent=session.name;
  const mode=session.metadata.import_mode;
  const note=mode==="linked"?I18n.t("Read in place · no input copy"):mode==="example"?I18n.t("Configured local rehearsal"):I18n.t("Workspace input copies");
  $("#workflow-summary").textContent=note+". "+num(session.staged)+" "+I18n.t("merges and")+" "+num(session.relocations)+" "+I18n.t("reference edits are staged for export.");
  $("#current-inputs").innerHTML=[[I18n.t("ZIP · native library"),session.metadata.zip_path],[I18n.t("XML · exported collection"),session.metadata.xml_path]]
    .map(([label,path])=>'<div><span>'+esc(label)+'</span><code>'+esc(path)+'</code></div>').join("")+
    '<p class="source-check">'+esc(session.metadata.input_check)+'</p>'+
    (mode==="example"?("<p class=\"subtle\">"+esc(I18n.t("The local shortcut reuses a configured comparison and associated files on this computer. Example libraries are not included in application downloads. Check the input notes for the scope of this example."))+"</p>"):"");
}
function exportCard(record) {
  const label=record.format==="pair"?I18n.t("XML + ZIP + report"):record.format.toUpperCase()+" "+I18n.t("+ report");
  return '<article class="export-record"><div class="export-record-heading"><strong>'+esc(label)+'</strong><span>'+esc(new Date(record.created).toLocaleString(I18n.language))+'</span></div><p>'+esc(record.session_name)+' · '+num(record.merges)+(" "+esc(I18n.t("merges · one saved decision snapshot"))+"</p><div class=\"download-links\">")+record.files.map(f=>'<a class="button secondary small" href="'+esc(f.download)+("\">"+esc(I18n.t("Download"))+" "+"")+esc(f.kind.toUpperCase())+' ↓</a>').join("")+("</div><div class=\"folder-row\"><span>"+esc(I18n.t("Saved output folder"))+"</span><code>")+esc(record.directory)+'</code><button class="text-button" data-export-path="'+esc(record.directory)+("\">"+esc(I18n.t("Copy path"))+"</button></div></article>");
}
async function copyVisiblePath(path,visible,success){
  try{
    await navigator.clipboard.writeText(path);
  }catch{
    // Local desktop webviews and browser privacy settings can reject clipboard
    // writes. Copy only the visible path; if that fails, leave it selected.
    const selection=window.getSelection();
    if(visible && selection){
      const range=document.createRange();range.selectNodeContents(visible);
      selection.removeAllRanges();selection.addRange(range);
      try{
        if(document.execCommand('copy')){selection.removeAllRanges();notify(I18n.t(success));return;}
      }catch{}
    }
    notify(I18n.t('Could not copy the folder path. Select and copy it manually.'));
    return;
  }
  notify(I18n.t(success));
}
function bindExportCopies() {
  $$("[data-export-path]").forEach(button=>button.onclick=wrap(()=>copyVisiblePath(
    button.dataset.exportPath,button.closest('.folder-row')?.querySelector('code'),"Output folder path copied")));
}
async function loadWorkspace() {
  workspace=await api("/api/workspace");
  for (const [id,value] of Object.entries({"workspace-root":workspace.root,"workspace-inputs":workspace.inputs,"workspace-exports":workspace.exports_root,"import-inbox":workspace.inputs,"upload-destination":workspace.temporary_root || workspace.root})) $("#"+id).textContent=value;
  for (const kind of ["zip","xml"]) $("#workspace-"+(kind==="zip"?"zips":"xmls")).innerHTML=workspace.files.filter(f=>f.kind===kind).map(f=>'<option value="'+esc(f.path)+'">'+esc(f.name)+'</option>').join("");
  const history=workspace.exports.map(exportCard).join("") || ("<p class=\"subtle\">"+esc(I18n.t("No completed exports yet. Generated files will appear here after validation."))+"</p>");
  $("#workflow-export-history").innerHTML=history;
  $("#export-history").innerHTML=history;
  bindExportCopies();renderWorkflow();
}
// When the selected candidate is not on the loaded page, the row at `entry` is selected: the first by default,
// -1 for the last, or the place the candidate had before a decision removed it from a filtered list.
async function loadPairs(reveal,entry=0) {
  if (!session || window.NativeCollection?.active()) return;
  const revision=++pairLoadRevision,workspaceId=session.id;
  const scope=new URLSearchParams({...scopeValues(),filter,offset,view:groupMode?"groups":"pairs",...CollectionSort.args("pairs")});
  const result=await api("/api/pairs?"+scope);
  if(revision!==pairLoadRevision || session?.id!==workspaceId || window.NativeCollection?.active())return;
  // Decisions can empty the last page of a filtered list while earlier pages still hold candidates:
  // the last page that exists is opened at its last row.
  const lastPage=Math.floor((result.total-1)/40)*40;
  if (!result.rows.length && result.total>0 && lastPage<offset) {offset=lastPage;return loadPairs(reveal,-1);}
  CollectionSort.list("#pair-list","pairs",["title","artist","category"],async()=>{offset=0;await loadPairs();});
  total=result.total;pageRows=result.rows;pageStart=offset;
  renderEvidence(result.facets);
  $("#workload").innerHTML=[
    [result.groups,I18n.t("Duplicate groups")],[result.tracks,I18n.t("Track records")],[result.pair_count || result.total,I18n.t("Pair comparisons")],
    [result.review_groups,I18n.t("Groups needing review")],[result.potential_reduction,I18n.t("Possible redundant rows")]
  ].map(([count,title])=>'<div><strong>'+num(count)+'</strong><span>'+title+'</span></div>').join("");
  $("#page-range").textContent=total ? (offset+1)+"–"+Math.min(offset+40,total)+" "+I18n.t("of")+" "+num(total)+(groupMode?" "+I18n.t("groups"):" "+I18n.t("pairs"))+" · "+num(result.groups)+" "+I18n.t("groups") : I18n.t("No pairs in this view");
  $("#prev").disabled=offset===0;$("#next").disabled=offset+40>=total;
  $("#pair-list").innerHTML=result.rows.map(r=>{
    const state=r.decision ? r.decision.action==="merge"?"staged":"skip" : r.category;
    const label={get ready(){return I18n.t("Ready");},get auto(){return I18n.t("Auto cues");},get review(){return I18n.t("Review");},get staged(){return I18n.t("Staged");},get skip(){return I18n.t("Skipped");}}[state];
    const cues=groupMode?r.track_count+" "+I18n.t("siblings"):r.cue_equal?I18n.t("Same cue set"):r.cue_a.total+" ↔ "+r.cue_b.total+" "+I18n.t("cues");
    return '<button class="pair-row '+((groupMode?currentGroup?.id:selected?.id)===r.id?"selected":"")+'" data-pair="'+esc(r.id)+'"><div style="min-width:0"><div class="pair-title">'+esc(r.title || I18n.t("Untitled"))+'</div><div class="pair-artist">'+esc(r.artist || I18n.t("Artist unknown"))+'</div></div><span class="cue-evidence">'+esc(cues)+'</span><span class="badge '+state+'">'+label+'</span></button>';
  }).join("") || ("<div class=\"empty-state\" tabindex=\"-1\"><h3>"+esc(I18n.t("A clear view."))+"</h3><p>"+esc(I18n.t("No candidate pairs match these filters."))+"</p>"+
    // The server explains a workspace with no candidates at all, for example a backup without analysis files.
    // Like the activity log, the explanation is shown as the server wrote it.
    (session?.counts?.pairs===0 && session.duplicate_notice?"<p class=\"callout\">"+esc(session.duplicate_notice)+"</p>":"")+"</div>");
  ResultNavigation.commit($("#pair-list"),'workspace:'+workspaceId);
  reveal?.($("#pair-list"),{reset:true,label:'Duplicate review'});
  $$("#pair-list [data-pair]").forEach(b=>b.onclick=wrap(async()=>{await (groupMode?selectGroup(result.rows.find(r=>r.id===b.dataset.pair)):selectPair(b.dataset.pair));ReviewWorkspace.present($("#view-review .review-layout"),b);}));
  const previous=groupMode?currentGroup?.id:selected?.id,fallback=result.rows.at(entry) || result.rows.at(-1);
  if (groupMode && result.rows.length) {
    await selectGroup(result.rows.find(r=>r.id===previous) || fallback);
  } else if (result.rows.length && !result.rows.some(r=>r.id===previous)) {
    await selectPair(fallback.id);
  } else if (!result.rows.length) {
    selected=null;currentGroup=null;
    $("#detail-panel").innerHTML=("<div class=\"detail-empty\"><h3>"+esc(I18n.t("No pair in this scope"))+"</h3><p>"+esc(I18n.t("Adjust the filters to choose another recording."))+"</p></div>");
    ReviewWorkspace.refresh($("#view-review .review-layout"),$("#detail-panel"),[],false);
  }
  renderPosition();
}
// A candidate is a pair or, in group view, a recording group.
function candidateIndex() {return pageRows.findIndex(row=>row.id===(groupMode?currentGroup?.id:selected?.id));}
// "Candidate 120 of 3,340" counts the whole filtered result, not the page. The drawer of a narrow layout covers
// the list, so the heading bar of the comparison repeats the position; the style sheet shows it only in the drawer.
function renderPosition() {
  const at=candidateIndex(),place={position:pageStart+at+1,total};
  for (const node of $$("#review-position,#detail-panel .review-drawer-position")) {
    node.hidden=at<0;
    if (at>=0 && node.dataset.i18nParams!==JSON.stringify(place)) I18n.text(node,"Candidate {position} of {total}",place);
  }
}
async function selectPair(id,preferredKeeper=null) {
  selected=await api("/api/pair/"+encodeURIComponent(id));
  chosen=selected.tracks.some(track=>track.track_id===preferredKeeper)?preferredKeeper:selected.decision?.keeper || selected.keeper;
  renderDetail();
  $$(".pair-row").forEach(b=>b.classList.toggle("selected",b.dataset.pair===(groupMode?currentGroup?.id:id)));
  renderPosition();
}
function lane(track, index) {
  const duration=Math.max(1,track.duration_seconds*1000);
  const dots=track.cues.map(c=>'<i class="cue-dot '+(autoCue(c)?"auto":"")+'" style="left:'+Math.max(0,Math.min(99,100*(c.InMsec || 0)/duration))+'%" title="'+esc((c.Comment || I18n.t("Cue"))+" · "+((c.InMsec || 0)/1000).toFixed(2)+" s")+'"></i>').join("");
  return ("<div class=\"cue-lane\"><label>"+esc(I18n.t("Sibling"))+" "+"")+String.fromCharCode(65+index)+'</label><div class="cue-track">'+dots+'</div></div>';
}
function recordedTrackFacts(track) {
  const seconds=Number(track.duration_seconds),size=Number(track.size_bytes);
  const unknown=I18n.t("Unknown");
  const fields=[
    [I18n.t("Duration (seconds)"),Number.isFinite(seconds) && seconds>0 ? I18n.number(seconds) : unknown],
    [I18n.t("Recorded size (bytes)"),Number.isSafeInteger(size) && size>0 ? num(size) : unknown]
  ];
  if(track.isrc)fields.push([I18n.t("ISRC"),track.isrc]);
  return fields.map(([name,value])=>'<dt>'+esc(name)+'</dt><dd>'+esc(value)+'</dd>').join("");
}
// A cue as the review lists it: hot cue letter or memory cue, its saved name and its time.
function listCues(cues) {
  const time=ms=>{const total=Math.max(0,Number(ms)||0);return Math.floor(total/60000)+":"+String(Math.floor(total/1000)%60).padStart(2,"0")+"."+String(total%1000).padStart(3,"0");};
  return cues.map(c=>(c.slot?I18n.t("Hot cue")+" "+c.slot:I18n.t("Memory cue"))+" · "+(c.name || "—")+" · "+time(c.start)).join("; ");
}
function renderDetail() {
  const r=selected;
  if (!r) return;
  const names=["A","B"];
  const trackCards=r.tracks.map((t,i)=>`
    <article class="sibling ${chosen===t.track_id?"chosen":""}" data-keeper="${esc(t.track_id)}" tabindex="0" role="button" aria-label="${esc(I18n.t("Choose sibling {id}",{id:names[i]}))}">
      <div class="sibling-top">
        <div>${esc(I18n.t("Sibling"))} ${names[i]}${t.tonality?' '+DisplayPreferences.keyBadge(t.tonality):''}${t.owner?' <span class="owner-badge" data-owner="'+esc(t.owner)+'">'+esc(I18n.t(t.owner==='this'?'This computer':'Another computer'))+'</span>':''}</div>
        <span>${chosen===t.track_id?esc(I18n.t("◉ KEEPER")):"○"}</span>
      </div>
      <div class="title">${TrackPlayback.button('',t.track_id,session.id)}${esc(t.title)}</div>
      ${InlineRating.render(t.track_id,t.rating,'session:'+session.id)}
      <dl>
        ${Object.keys(t.catalog_ids || {}).length?'<dt>'+esc(I18n.t('Catalog track ID'))+'</dt><dd>'+catalogTrackIdentifier(t.catalog_ids)+'</dd>':''}
        <dt>${esc(I18n.t("Album"))}</dt><dd>${esc(t.album || I18n.t("Unknown"))}</dd>
        <dt>${esc(I18n.t("Cues"))}</dt><dd>${num(t.cue_summary.auto)} ${esc(I18n.t("Auto cues"))} · ${num(t.cue_summary.other)} ${esc(I18n.t("Other cues"))}</dd>
        <dt>${esc(I18n.t("Added"))}</dt><dd>${esc(date(t.date_added))}</dd>
        <dt>${esc(I18n.t("Last played"))}</dt><dd>${esc(date(t.last_played))}</dd>
        <dt>${esc(I18n.t("Play count"))}</dt><dd>${num(t.play_count)}</dd>
        ${recordedTrackFacts(t)}
        <dt>${esc(I18n.t("Source"))}</dt><dd>${esc(t.october_xml?I18n.t("XML + backup"):I18n.t("Backup"))}</dd>
        ${t.owner?'<dt>'+esc(I18n.t('Owner'))+'</dt><dd>'+esc(I18n.t(t.owner==='this'?'This computer':'Another computer'))+(t.owner==='other'&&t.device_id?' · <code>'+esc(String(t.device_id).slice(0,12))+'</code>':'')+'</dd>':''}
      </dl>
      <div class="path">${esc(t.xml_location || t.original_path || t.current_path)}</div>
      <button class="ref-link" data-file-detail="${esc(t.track_id)}">${esc(I18n.t("File view / comments"))}</button>
      <button class="ref-link" data-ref="${esc(t.track_id)}">${esc(I18n.t("Prepare this reference ↗"))}</button>
    </article>`).join("");
  const ratingConflict=r.conflicts.some(c=>c.type==="rating");
  const autoConflicts=r.conflicts.filter(c=>c.type==="cue_slot" && c.auto);
  const other=r.conflicts.filter(c=>!autoConflicts.includes(c) && c.type!=="rating");
  let note=r.cue_equal?I18n.t("The saved cue positions and loop endpoints agree."):
    autoConflicts.length && !other.length?I18n.t("The conflicting donor slots have automatic labels. The keeper policy can resolve these."):
    other.length?I18n.t("Some cue differences need a choice. Swapping the keeper may preserve the preferred preparation."):I18n.t("These cue sets can be combined without a slot conflict.");
  if (r.conflicts.some(c=>c.type==="sampler_slot")) note=I18n.t("A Sampler slot uses the copy that would be retired. Keep that copy, or leave the pair unmerged.");
  // #254: the copy that would be retired belongs to another computer's library.
  const retiredOther=r.tracks.find(t=>t.track_id!==chosen&&t.owner==="other");
  if (retiredOther) note+=" "+I18n.t("The copy that would be retired belongs to another computer's library. Retiring it removes it there too after the next sync, and this computer's XML cannot reach it.");
  // #263: one file, two entries: the local one and the cloud entry uploaded from it.
  if (r.evidence?.cloud_twin) note+=" "+I18n.t("Same file: a local entry and the cloud entry uploaded from it. On this computer the deck opens the local entry; an XML import or a removal by path reaches the older one. Retire a twin by selecting it in rekordbox, not by XML path.");
  if (r.group_note) note+=" "+I18n.t("Group review ·")+" "+r.group_note;
  // #255, #263: say how the two grids differ before the keeper's grid replaces the other.
  const relation=r.grid_relation;
  if (relation?.kind==="close") note+=" "+I18n.t("The two grids place every beat within 1 ms of each other.");
  if (relation?.kind==="bar_start") note+=" "+I18n.t("The two grids place every beat at the same time but start bar 1 on a different beat.");
  if (relation?.kind==="offset") note+=" "+I18n.t("One grid sits {ms} ms from the other, {percent}% of a beat.",{ms:Math.abs(relation.ms),percent:Math.abs(relation.percent)});
  if (relation?.kind==="tempo_octave") note+=" "+I18n.t("One grid runs at half or double the other's tempo.");
  if (relation?.mp3_delay) note+=" "+I18n.t("Only the MP3 copy's grid is later, by about what an MP3 adds before its audio (10 to 71 ms), so the music itself may line up. Check by ear before choosing.");
  // #255: which grid the keeper will use, and why. Byte-identical files bring the donor's grid with its cues.
  const gridChoice=r.grid_choice?.[chosen];
  const offerGrid=gridChoice?.reason==="identical_files";
  const keepGrid=offerGrid && (r._keepGrid ?? r.decision?.grid==="keeper");
  if (offerGrid && !keepGrid) {
    note+=" "+I18n.t("The two files are byte-identical, so the copy to be retired brings its beat grid with its cues, and the cues stay on the beats they were set on.");
    // Each automatic cue that gives way is named, so a moved 1.1Bars is not lost unseen.
    if (gridChoice.auto_cues_dropped?.length) note+=" "+I18n.t("The kept copy's automatic cues are replaced by the retired copy's cues, which belong to its grid.")+" "+I18n.t("Automatic cues replaced: {cues}.",{cues:listCues(gridChoice.auto_cues_dropped)});
    if (gridChoice.auto_cues_kept) note+=" "+I18n.t("{count} automatic cues of the kept copy stay, because the retired copy has no cue of that kind; they may not sit on its beats.",{count:gridChoice.auto_cues_kept});
  }
  else if (keepGrid) note+=" "+I18n.t("The kept copy's beat grid stays, as chosen.");
  else if (gridChoice?.reason==="no_proof") note+=" "+I18n.t("The kept copy's beat grid stays. Workbench brings the other copy's grid only when Verify local file bytes proves the two files identical.");
  else if (gridChoice?.reason==="keeper_cues") note+=" "+I18n.t("The kept copy's beat grid stays, because its own cues were set on it.");
  else if (r.grid_differs) note+=" "+I18n.t("The selected keeper's grid will be used.");
  // #263: the cloud-first suggestion is a review setting.
  if (r.cloud_first_off) note+=" "+I18n.t("Keeping the cloud entry created first is turned off in the review settings, so the usual rules chose this keeper.");
  // #255, #263: a cue copied by time keeps its time, not its place on the other copy's grid.
  if (r.cues_on_other_grid?.[chosen] || keepGrid) note+=" "+I18n.t("Cues from the copy to be retired were set on a different beat grid. They keep their times, so they may not sit on the kept copy's beats.");
  // #255, #262: an XML import of a path both entries answer to updates the one created first.
  if (r.xml_import_target && r.xml_import_target!==chosen) note+=" "+I18n.t("An XML import of this path reaches the copy to be retired, because rekordbox updates the entry created first. Retire that copy in rekordbox before importing, or keep it instead.");
  for(const [key,label] of recordedEvidenceLabels()){
    if(key.endsWith("_differs") && r.evidence?.[key])note+=" "+label+".";
  }
  // #255: the staged result of this keeper, and the rule that settled each value.
  const ruleFields={rating:"Rating",cue_slot:"Hot cue",cue_label:"Cue label",grid:"Beat grid"};
  const ruleNames={highest_rating:"Highest rating wins",newest_donor:"Newest donor wins",identical_files:"Byte-identical files",manual_over_auto:"Manual cue over automatic"};
  // #255: "newest" goes by the last cue edit when both donors record one, else by creation date.
  const ruleTimes={cue_edit:"by last cue edit",created:"by creation date",mixed:"by cue edits and creation dates"};
  const decidedRules=(r.staged_result?.decided || []).filter(d=>d.type!=="auto_cues_dropped");
  const stagedRules=decidedRules.map(d=>I18n.t(ruleFields[d.type] || d.type)+" · "+I18n.t(ruleNames[d.rule] || d.rule)+(ruleTimes[d.time]?" "+I18n.t(ruleTimes[d.time]):"")+" · "+d.track);
  if (stagedRules.length) note+=" "+I18n.t("Staged result")+": "+stagedRules.join("; ")+".";
  const dropped=(r.staged_result?.decided || []).find(d=>d.type==="auto_cues_dropped");
  if (dropped) note+=" "+I18n.t("In the staged result, {count} automatic cues of the keeper are replaced by the cues of the copy whose grid it takes.",{count:dropped.cues.length})+" "+I18n.t("Automatic cues replaced: {cues}.",{cues:listCues(dropped.cues)});
  for (const warning of r.staged_result?.warnings || []) {
    if (warning.type==="cues_on_other_grid") note+=" "+I18n.t("In the staged result, {count} cues were set on another beat grid and may not sit on the keeper's beats.",{count:warning.cues});
    else if (warning.type==="keeper_auto_cues_kept") note+=" "+I18n.t("{count} automatic cues of the kept copy stay, because the retired copy has no cue of that kind; they may not sit on its beats.",{count:warning.cues});
    else if (warning.type==="xml_import_reaches_donor" && !(r.xml_import_target && r.xml_import_target!==chosen)) note+=" "+I18n.t("An XML import of this path reaches the copy to be retired, because rekordbox updates the entry created first. Retire that copy in rekordbox before importing, or keep it instead.");
  }
  $("#detail-panel").innerHTML=("<div class=\"detail-head\"><span class=\"eyebrow\">"+esc(I18n.t("PAIR INSPECTION"))+"</span><h3>")+esc(r.title)+'</h3><p>'+esc(r.artist)+("</p><span class=\"subtle\">"+esc(I18n.t("Suggested keeper ·"))+" ")+esc(I18n.t(r.keeper_reason))+'</span></div><div class="sibling-cards">'+trackCards+("</div><div class=\"cue-comparison\"><h4>"+esc(I18n.t("Saved cue positions"))+"</h4><div class=\"legend\"><span><i></i>"+" "+esc(I18n.t("Automatic labels"))+"</span><span><i class=\"manual\"></i>"+" "+esc(I18n.t("Other cues"))+"</span></div>")+r.tracks.map(lane).join("")+'<div class="cue-time"><span>0:00</span><span>'+Math.floor(Math.max(...r.tracks.map(t=>t.duration_seconds))/60)+(" "+esc("minutes")+"</span></div><div class=\"conflict-note\">")+esc(note)+'</div></div><div class="detail-actions"><label><input type="checkbox" id="accept-auto" '+(r.decision?.prefer_auto?"checked":"")+(">"+" "+esc(I18n.t("Keep selected sibling’s cue when the other cue has an automatic label"))+"</label>")+(ratingConflict?("<label><input type=\"checkbox\" id=\"accept-rating\" "+(r.decision?.prefer_rating?"checked":"")+">"+" "+esc(I18n.t("Keep selected sibling’s rating"))+"</label><label><input type=\"checkbox\" id=\"rule-rating\" "+(r.decision?.rating_rule==="highest"?"checked":"")+">"+" "+esc(I18n.t("Highest rating wins"))+"</label>"):"")+"<label><input type=\"checkbox\" id=\"rule-newest\" "+(r.decision?.donor_rule==="newest"?"checked":"")+">"+" "+esc(I18n.t("When donors disagree, the newest donor wins, by last cue edit or else creation date (cues and beat grid)"))+"</label>"+(offerGrid?("<label><input type=\"checkbox\" id=\"carry-grid\" "+(keepGrid?"":"checked")+">"+" "+esc(I18n.t("Bring the beat grid of the copy to be retired with its cues"))+"</label>"):"")+(retiredOther?("<label class=\"retire-other-owner\"><input type=\"checkbox\" id=\"retire-other-owner\" "+(r.decision?.retire_other_owner?"checked":"")+">"+" "+esc(I18n.t("Retire anyway: I know this removes the entry on the other computer too"))+"</label>"):"")+("<div class=\"action-row\"><button class=\"button\" id=\"stage-pair\">"+esc(I18n.t("Stage merge"))+"</button><button class=\"button secondary\" id=\"skip-pair\">"+esc(I18n.t("Skip"))+"</button>")+(r.decision?("<button class=\"button secondary\" id=\"undo-pair\">"+esc(I18n.t("Undo"))+"</button>"):"")+'</div></div>';
  $$("[data-file-detail]").forEach(button=>{button.onclick=wrap(async event=>{event.stopPropagation();await openWorkspaceTrack(button.dataset.fileDetail);});button.onkeydown=event=>event.stopPropagation();});
  $$("[data-keeper]").forEach(el=>{
    const choose=()=>{chosen=el.dataset.keeper;renderDetail();};
    el.onclick=e=>{if (!e.target.closest("[data-ref],[data-inline-rating],button,a,input,select,textarea")) choose();};
    el.onkeydown=e=>{if (e.target===el && (e.key==="Enter" || e.key===" ")) {e.preventDefault();choose();}};
  });
  $$("[data-ref]").forEach(el=>el.onclick=()=>{const t=r.tracks.find(t=>t.track_id===el.dataset.ref);$("#reference-track").value=t.track_id;$("#reference-uri").value=t.xml_location || "";showView("reference");});
  // A decision belongs to the comparison drawn here: its pair, keeper and options are read when the button is pressed.
  const decide=action=>wrap(()=>{
    const request={pair:r.id,action,keeper:chosen,prefer_auto:$("#accept-auto")?.checked || false,prefer_rating:$("#accept-rating")?.checked || false,
      ...($("#retire-other-owner")?{retire_other_owner:$("#retire-other-owner").checked}:{}),
      ...($("#rule-rating")?.checked?{rating_rule:"highest"}:{}),...($("#rule-newest")?.checked?{donor_rule:"newest"}:{}),
      ...($("#carry-grid")?{grid:$("#carry-grid").checked?"donor":"keeper"}:{})};
    return reviewDecision(selected===r,()=>saveDecision(request));
  });
  // One rule for conflicting ratings at a time.
  for (const [id,other] of [["accept-rating","rule-rating"],["rule-rating","accept-rating"]]) if ($("#"+id)) $("#"+id).addEventListener("change",e=>{if (e.target.checked && $("#"+other)) $("#"+other).checked=false;});
  if ($("#carry-grid")) $("#carry-grid").onchange=e=>{r._keepGrid=!e.target.checked;renderDetail();};
  $("#stage-pair").onclick=decide("merge");
  $("#skip-pair").onclick=decide("skip");
  if ($("#undo-pair")) $("#undo-pair").onclick=decide("undo");
  const verify=document.createElement("button");verify.className="text-button verify-local-file";verify.textContent=I18n.t("Verify local file bytes");
  verify.onclick=wrap(async()=>{const job=await api("/api/inventory/verify",{method:"POST",body:JSON.stringify({pair:r.id})});const result=await poll(job.job);notify(result.same_file_bytes?I18n.t("The local file bytes are identical"):I18n.t("The local file bytes differ"));await selectPair(r.id);});
  $("#detail-panel").append(verify);
  if (r.media_verification) {const note=document.createElement("p");note.className="hash-evidence";note.textContent=r.media_verification.same_file_bytes?I18n.t("Verified identical local file bytes"):I18n.t("Local file hashes differ");$("#detail-panel").append(note);}
  if (groupMode && currentGroup) renderGroupControls();
  markReviewKeys();
  ReviewWorkspace.refresh($("#view-review .review-layout"),$("#detail-panel"),[".detail-actions .action-row","#stage-group",".verify-local-file"]);
  const place=document.createElement("span");place.className="review-drawer-position";
  $("#detail-panel .review-panel-heading h3").after(place);renderPosition();
}
async function saveDecision(request) {
  const at=candidateIndex();
  const result=await api("/api/decision",{method:"POST",body:JSON.stringify(request)});
  // A filtered list can lose the decided candidate: the row now in its place is selected, and an emptied list has none.
  session=result.session;renderSession();await loadPairs(null,Math.max(0,at));if (selected) await selectPair(selected.id);
  notify(request.action==="undo"?I18n.t("Decision undone"):I18n.t("Decision saved to this workspace"));
}
// Review keys, without modifier keys. Chromium, Firefox and Safari give an unmodified letter no action of their own,
// and a screen reader takes its single-letter navigation before the page receives the key. J and K are the usual
// next and previous; M, S, U and G are the initials of Merge, Skip, Undo and Group. The keys that scroll or activate
// (arrows, Space, Enter, Page Up and Down, Home, End, Tab, Escape) and Firefox's quick find (/ and ') keep their meaning.
const reviewKeyMoves={j:1,k:-1};
const reviewKeyButtons={m:"#stage-pair",s:"#skip-pair",u:"#undo-pair",g:"#stage-group"};
let reviewKeysEnabled=preferences.get("workbench-review-keys")!=="off";
// One review step at a time, in the order asked for: a decision reloads the list and the comparison, and a move
// begun before that has finished would be undone by it. After a failed step the moves typed behind it are dropped.
// The review workspace is marked busy until the last step asked for has finished.
let reviewSteps=Promise.resolve(),reviewStepsPending=0,reviewStepFailures=0;
function reviewStep(step) {
  const failures=reviewStepFailures,layout=$("#view-review .review-layout");
  reviewStepsPending++;layout.dataset.reviewBusy="true";
  const run=reviewSteps.then(async()=>{
    const refocus=reviewFocus();
    try {if (failures===reviewStepFailures) await step();}
    catch (error) {reviewStepFailures++;throw error;}
    finally {if (!--reviewStepsPending) delete layout.dataset.reviewBusy;refocus();}
  });
  reviewSteps=run.catch(()=>{});
  return run;
}
// A decision is taken for the comparison on screen when it is asked for, never for one that a step still loading
// will show. While a move or another decision is loading, and while the list reloads with the old comparison still
// drawn, the decision keys and buttons do nothing. Moves can be typed ahead; decisions cannot.
function reviewDecision(drawn,decision) {
  if (drawn && !reviewStepsPending) return reviewStep(decision);
}
// A step redraws the list or the comparison, and with it the focused row or control. Focus on a row follows the
// selection, or goes to the message of an emptied list. Focus in the comparison returns to the same control of the
// comparison now drawn, or to its heading. Focus counts from where the reader last put it, also while the step ran:
// focus moved to a control of the comparison meanwhile is kept there, and focus moved elsewhere is left alone.
function reviewFocus() {
  const list=$("#pair-list"),panel=$("#detail-panel");
  let last,inList,inPanel;
  const follow=node=>{last=node;inList=list.contains(node);inPanel=panel.contains(node);};
  const moved=event=>follow(event.target);
  follow(document.activeElement);
  document.addEventListener("focusin",moved,true);
  // The first target that takes focus: a control of a closed drawer or a disabled one does not.
  const place=(...targets)=>targets.some(target=>{target?.focus({preventScroll:true});return target && document.activeElement===target;});
  return ()=>{
    document.removeEventListener("focusin",moved,true);
    if (!inList && !inPanel) return;
    const now=document.activeElement,lost=!last.isConnected && (!now || now===document.body || now.contains(panel));
    const same=inPanel && last.id?panel.querySelector("#"+CSS.escape(last.id)):null;
    const row=()=>[list.querySelector(".pair-row.selected"),list.querySelector(".empty-state")];
    if (inList && (lost || list.contains(now))) place(...row());
    else if (inPanel && lost) place(same && !same.disabled?same:null,panel.querySelector(".review-panel-heading h3"),...row());
  };
}
function markReviewKeys() {
  for (const [key,selector] of Object.entries(reviewKeyButtons)) {
    const button=$(selector);
    if (button && reviewKeysEnabled) button.setAttribute("aria-keyshortcuts",key.toUpperCase());
    else button?.removeAttribute("aria-keyshortcuts");
  }
}
// The drawer of a narrow layout holds the comparison itself; any other open dialog takes the keys.
function reviewKeysReady() {
  const panel=$("#detail-panel");
  return reviewKeysEnabled && session && !busy && !$("#view-review").hidden && !window.NativeCollection?.active() &&
    ![...document.querySelectorAll("dialog[open]")].some(dialog=>!dialog.contains(panel));
}
// J and K. Past the last row of a page the next page opens at its first row; before the first row the previous
// page opens at its last row. The page is counted from the rows on screen, because a page asked for with the mouse
// may still be loading. The review workspace and the selected row come into view.
async function moveCandidate(step) {
  if (!reviewKeysReady()) return;
  const list=$("#pair-list"),at=candidateIndex(),row=at<0?null:pageRows[at+step];
  if (row) await (groupMode?selectGroup(row):selectPair(row.id));
  else if (step>0?at>=0 && pageStart+40<total:pageStart>0) {offset=Math.max(0,pageStart+step*40);await loadPairs(null,step>0?0:-1);}
  else return;
  list.closest(".review-layout").scrollIntoView({block:"nearest",behavior:"instant"});
  list.querySelector(".pair-row.selected")?.scrollIntoView({block:"nearest",behavior:"instant"});
}
// A decision key presses its button, so it decides what that button would: the comparison drawn on screen, and
// only while the button is enabled. It never decides for a comparison that is out of sight. The first press then
// brings the comparison into view: a narrow layout opens its drawer, a wide one scrolls to the review workspace.
function pressReviewButton(button) {
  if (!button || button.disabled) return;
  const seen=()=>{const box=button.getBoundingClientRect();return box.width>0 && box.bottom>0 && box.top<innerHeight;};
  const layout=$("#view-review .review-layout");
  if (seen()) button.click();
  else if (!button.getClientRects().length) ReviewWorkspace.present(layout,$("#pair-list .pair-row.selected"));
  else {
    layout.scrollIntoView({block:"nearest",behavior:"instant"});
    if (!seen()) button.scrollIntoView({block:"nearest",behavior:"instant"});
  }
}
// Heard at the window, before the page's own key handlers: a play button and the File view button keep every key
// from spreading, and focus rests on them after a click.
window.addEventListener("keydown",event=>{
  // Key code 229 marks a key that an input method takes, also where the browser does not set isComposing.
  if (event.isComposing || event.keyCode===229 || event.ctrlKey || event.altKey || event.metaKey || event.shiftKey || event.getModifierState?.("AltGraph")) return;
  // A layout without Latin letters, such as Greek, Russian, Arabic or Thai, uses the same physical keys. Such a key
  // can type a letter or a combining mark: on a Thai keyboard J and U type tone and vowel marks.
  const key=/^[a-z]$/i.test(event.key)?event.key.toLowerCase():
    /^(?!\p{Script=Latin})[\p{L}\p{M}]$/u.test(event.key) && /^Key[A-Z]$/.test(event.code)?event.code.slice(3).toLowerCase():"";
  const move=Object.hasOwn(reviewKeyMoves,key);
  if (!(move || Object.hasOwn(reviewKeyButtons,key)) || !reviewKeysReady()) return;
  // Text fields and selects use letters themselves. A checkbox, a slider, a button or a row does not.
  const target=event.target;
  if (target.isContentEditable || target.closest?.("textarea,select,input:not([type=button]):not([type=submit]):not([type=checkbox]):not([type=radio]):not([type=range])")) return;
  // A held key repeats a move only as fast as the list answers, and never repeats a decision.
  if (event.repeat && (reviewStepsPending || !move)) return;
  event.preventDefault();
  if (move) void wrap(()=>reviewStep(()=>moveCandidate(reviewKeyMoves[key])))();
  else pressReviewButton($(reviewKeyButtons[key]));
},true);
$("#review-keys").checked=reviewKeysEnabled;
$("#review-keys").onchange=event=>{
  reviewKeysEnabled=event.target.checked;
  if (reviewKeysEnabled) preferences.remove("workbench-review-keys");else preferences.set("workbench-review-keys","off");
  markReviewKeys();
};
// The review workspace is mounted when the candidates of a loaded workspace are first drawn, also while another view
// is on screen: with a comparison, or with no candidate in scope. Until then the empty review takes its narrow
// layout from its own width.
ReviewWorkspace.watch($("#view-review .review-layout"));
function showView(view,{nearbyTrack,stalePaths,enrichmentSnapshot,metadataGap,refreshJourneys=true,refreshWorkspace=true,chosen=false,keyboard=false,keepPosition=false}={}) {
  const reads=[];
  const read=promise=>{if(promise)reads.push(promise);};
  if(chosen && $('#view-'+view)?.hidden)Activity.leavePage();
  if(view!=='bubbles' && !$('#view-bubbles').hidden)suspendBubbleExplorer();
  window.CollectionNavigation?.restore();
  window.BrowseState?.enter(view);
  if(view!=="review")ReviewWorkspace.closeAll();
  if(view!=="bubbles" && $("#bubble-expanded").open)$("#bubble-expanded").close();
  $$(".view").forEach(v=>v.hidden=v.id!=="view-"+view);
  window.CollectionNavigation?.enter(view);
  $$(".nav").forEach(n=>{
    const current=n.dataset.view===view;n.classList.toggle("active",current);
    if(current)n.setAttribute('aria-current','page');else n.removeAttribute('aria-current');
  });
  window.WorkspaceNavigation?.enter(view);
  if(view==='journeys')read(GuidedJourneys.load());
  if (view==="statistics") read(renderStatistics());
  if (view==="inventory") read(loadInventory());
  window.CollectionCleanup?.enter(view);
  if (view==="file-health") read(window.FileHealth?.load());
  if (view==="analyzer") read(loadAnalyzer());
  if (view==="storage") read(loadStorageInfo());
  if (view==="quick") read(loadQuickExports());
  if(view==='musicbrainz')read(loadMusicBrainz(Boolean(enrichmentSnapshot),enrichmentSnapshot));
  if(view==='onetagger')read(window.OneTaggerBridge?.load(enrichmentSnapshot));
  if(view==='dropbox')read(window.DropboxConnector?.load());
  if(view==='google-drive')read(window.GoogleDriveConnector?.load());
  if(view==='cloud-connect')read(window.CloudConnections?.load());
  if (view==="lab") read(loadLab());
  if (view==="history") read(loadHistory());
  if (view==="insights") read(loadDJInsights(metadataGap));
  if (view==="bubbles") loadBubbleExplorer().catch(notifyError);
  if (view==="tonality") read(loadTonalityInsights(nearbyTrack));
  if (view==="docs" && typeof loadDocumentation==='function') loadDocumentation().catch(notifyError);
  if (view==="intelligence") read(Intelligence.load());
  if (view==='library-history') read(window.LibraryHistory?.load());
  if (refreshJourneys && (view==="files" || view==="start") && window.Journeys)read(Journeys.load());
  if (refreshWorkspace && (view==="files" || view==="exports"))read(loadWorkspace());
  if (view==="exports") read(loadXmlOnlyMerges());
  $("#collection-metrics").hidden=["start","files","analyzer","storage","inventory","quick","lab","musicbrainz","onetagger","dropbox","google-drive","cloud-connect","history","insights","bubbles","tonality","intelligence","file-health","collection-cleanup"].includes(view);
  $(".dataset-bar").hidden=["start","analyzer","storage","quick","lab","musicbrainz","onetagger","dropbox","google-drive","cloud-connect","history","insights","bubbles","tonality","intelligence","file-health","collection-cleanup"].includes(view);
  if(view==='activity')renderActivityReport();
  $("#page-title").textContent={get start(){return I18n.t("Workflow map");},get files(){return I18n.t("Library preparation");},get analyzer(){return I18n.t("Source analysis");},get storage(){return I18n.t("Cloud and local storage");},get quick(){return I18n.t("Offline metadata export");},get review(){return I18n.t("Duplicate review");},get reference(){return I18n.t("File references");},get activity(){return I18n.t("Activity and reports");},get statistics(){return I18n.t("Collection statistics");},get inventory(){return I18n.t("Media inventory");},get exports(){return I18n.t("Library export");}}[view];
  if(view==='musicbrainz')$('#page-title').textContent=I18n.t('MusicBrainz');
  if(view==='onetagger')$('#page-title').textContent=I18n.t('OneTagger');
  if(view==='dropbox')$('#page-title').textContent=I18n.t('Dropbox connector');
  if(view==='google-drive')$('#page-title').textContent=I18n.t('Google Drive connector');
  if(view==='cloud-connect')$('#page-title').textContent=I18n.t('Cloud connections');
  if(view==='collection-cleanup')$('#page-title').textContent=I18n.t('Collection cleanup');
  if(view==='file-health')$('#page-title').textContent=I18n.t('File health');
  if (view==='lab') $('#page-title').textContent=I18n.t("Library lab");
  if (view==='history') $('#page-title').textContent=I18n.t("Play history");
  if(view==='library-history'){$('#page-title').textContent=I18n.t('Library history');$('#collection-metrics').hidden=true;$('.dataset-bar').hidden=true;}
  if (view==='insights') $('#page-title').textContent=I18n.t("DJ insights");
  if (view==='bubbles') $('#page-title').textContent=I18n.t("Library bubbles");
  if (view==='tonality') $('#page-title').textContent=I18n.t("Tonality and tempo");
  if (view==='intelligence'){$('#page-title').textContent=I18n.t('Library intelligence');$('#collection-metrics').hidden=true;$('.dataset-bar').hidden=true;}
  if(view==='journeys'){$('#page-title').textContent=I18n.t('Library journeys');$('#collection-metrics').hidden=true;$('.dataset-bar').hidden=true;}
  if (view==='quick') $('#page-title').textContent=I18n.t('Share & offline summary');
  if (view==='docs'){$('#page-title').textContent=I18n.t('Documentation');$('#collection-metrics').hidden=true;$('.dataset-bar').hidden=true;}
  if(view==='investigations'){$('#page-title').textContent=I18n.t('Saved investigations');$('#collection-metrics').hidden=true;$('.dataset-bar').hidden=true;Investigations.load().catch(notifyError);MemoryBudget.load().catch(()=>{});}
  const collection=window.NativeCollection;
  read(view==='review' && stalePaths ? collection?.openStalePaths(stalePaths) : collection?.update(view));
  Activity.loadView(document.getElementById('view-'+view),reads).catch(notifyError);
  // keepPosition: the view is already on screen, and the person may have moved the window in it.
  if(!keepPosition && !ResultNavigation.restore(view)){
    // Keyboard navigation moves directly to the chosen view at any width.
    // On narrow layouts the navigation stacks above the heading for pointer users too.
    const heading=$('#page-title');
    // Focus follows the chosen view at every width, so a screen reader announces the new heading.
    if(chosen){
      heading.focus({preventScroll:true});
      if(keyboard || getComputedStyle($('.sidebar')).position==='static')heading.scrollIntoView({block:'start',behavior:'instant'});
      else window.scrollTo(0,0);
    }else window.scrollTo(0,0);
  }
  window.HeaderInformation?.refresh(view);
}
async function example() {
  if (busy) return;
  const result=await api("/api/example",{method:"POST",body:"{}"});
  await poll(result.job);selected=null;currentGroup=null;offset=0;await refresh();showView("review");notify(I18n.t("Configured local workspace loaded"));
}
async function uploadFile(file,url,headers={}) {
  progress(null,I18n.t("Loading")+" "+file.name);
  return new Promise((resolve,reject)=>{
    const xhr=new XMLHttpRequest();
    activeUploads.add(xhr);xhr.onloadend=()=>activeUploads.delete(xhr);xhr.onabort=()=>{
      const error=new Error(I18n.t("Upload cancelled"));error.name='OperationCancelled';reject(error);
    };
    progress(null,I18n.t('Loading')+' '+file.name,()=>xhr.abort());
    xhr.open("PUT",url);
    xhr.setRequestHeader("X-Workbench-Token",token);
    xhr.setRequestHeader("Content-Type","application/octet-stream");
    for(const [name,value] of Object.entries(headers))xhr.setRequestHeader(name,value);
    xhr.upload.onprogress=e=>progress(e.lengthComputable?100*e.loaded/e.total:null,I18n.t("Loading")+" "+file.name);
    xhr.onload=()=>{
      let body;
      try {body=JSON.parse(xhr.responseText);}
      catch {reject(Activity.failure(url,'PUT','format',xhr.status,I18n.t("Upload interrupted")));return;}
      if(xhr.status>=400)reject(Activity.failure(url,'PUT','response',xhr.status,
        typeof body?.error==='string'?I18n.error(body.error):I18n.t("Upload failed")));
      else resolve(body);
    };
    xhr.onerror=()=>reject(Activity.failure(url,'PUT','network',null,I18n.t("Upload connection was interrupted")));
    xhr.send(file);
  });
}
$("#load-example").onclick=wrap(example);$("#empty-example").onclick=wrap(example);
$$("[data-open-import]").forEach(button=>button.onclick=wrap(async()=>{
  resumeTarget=null;$('#resume-import-note').hidden=true;
  await loadWorkspace();$("#import-dialog").showModal();
}));
$("#continue-review").onclick=()=>showView("review");
$("#backup-ack").onchange=wrap(async event=>{
  const result=await api("/api/backup/acknowledge",{method:"POST",body:JSON.stringify({confirmed:event.target.checked})});
  session=result.session;renderSession();
});
$$("[data-copy-location]").forEach(button=>button.onclick=wrap(()=>{
  const visible=document.getElementById(button.dataset.copyLocation);
  if(visible)return copyVisiblePath(visible.textContent,visible,"Folder path copied");
}));
$$("[data-import-mode]").forEach(button=>button.onclick=()=>{
  const local=button.dataset.importMode==="local";
  $("#import-form").hidden=local;$("#local-import-form").hidden=!local;
  $$("[data-import-mode]").forEach(b=>b.setAttribute("aria-pressed",String(b===button)));
});
$("#refresh-workspace-files").onclick=wrap(async()=>{await loadWorkspace();notify(workspace.files.length+" "+I18n.t("input files available as suggestions"));});
$$(".close-dialog").forEach(b=>b.onclick=()=>b.closest("dialog").close());
$("#import-form").onsubmit=wrap(async e=>{
  e.preventDefault();
  if (busy) return;
  const zip=$("#zip-input").files[0],xml=$("#xml-input").files[0];
  if (!zip || !xml) return;
  busy=true;$("#import-dialog").close();progress(null,I18n.t("Working"));
  try {
    if(!uploadAttempt || uploadAttempt.zip!==zip || uploadAttempt.xml!==xml || uploadAttempt.resume!==resumeTarget){
      const started=await api("/api/import",{method:"POST",body:JSON.stringify({zip:zip.name,xml:xml.name,resume_session:resumeTarget})});
      uploadAttempt={zip,xml,resume:resumeTarget,sid:started.session};
    }
    let uploaded;
    try{uploaded=await api('/api/import/'+uploadAttempt.sid);}
    catch(error){uploadAttempt=null;throw error;}
    for(const [kind,file] of [['zip',zip],['xml',xml]]){
      if(uploaded.files[kind].complete && uploaded.files[kind].bytes===file.size)continue;
      if(uploaded.files[kind].complete){uploadAttempt=null;throw new Error(I18n.t('Upload interrupted'));}
      await uploadFile(file,'/api/upload/'+uploadAttempt.sid+'/'+kind);
    }
    const result=await api("/api/import/"+uploadAttempt.sid+"/analyze",{method:"POST",body:"{}"});
    await poll(result.job);uploadAttempt=null;selected=null;currentGroup=null;offset=0;await refresh();showView("review");notify(I18n.t("Input pair checked and loaded"));await window.LibraryPreparation?.loaded("workspace");
  } catch(error){
    finishProgress();$("#import-dialog").showModal();throw error;
  } finally {busy=false;finishProgress();}
});
$("#local-import-form").onsubmit=wrap(async e=>{
  e.preventDefault();if (busy) return;
  const started=await api("/api/import/local",{method:"POST",body:JSON.stringify({zip:$("#local-zip").value,xml:$("#local-xml").value,resume_session:resumeTarget})});
  $("#import-dialog").close();
  await poll(started.job);selected=null;currentGroup=null;offset=0;await refresh();showView("review");notify(I18n.t("Existing files analyzed · no input copy created"));await window.LibraryPreparation?.loaded("workspace");
});
// "chosen" marks a page the reader picked, as opposed to a restored or redirected one.
$$("[data-view]").forEach(b=>b.onclick=event=>showView(b.dataset.view,{chosen:true,keyboard:event.detail===0}));
$("#skip-to-content").onclick=event=>{event.preventDefault();$("#page-title").focus();};
$$("[data-filter]").forEach(b=>b.onclick=wrap(async event=>{filter=b.dataset.filter;offset=0;$$(".tab").forEach(t=>t.classList.toggle("active",t===b));await loadPairs(ResultNavigation.after(event));}));
$("#search").oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(wrap(async()=>{offset=0;await loadPairs();}),250);};
$("#search").onkeydown=event=>{
  if(event.key!=='Enter')return;
  event.preventDefault();
  clearTimeout(searchTimer);offset=0;
  const reveal=ResultNavigation.after(event);
  void wrap(()=>loadPairs(reveal))();
};
$("#prev").onclick=wrap(async()=>{offset=Math.max(0,offset-40);await loadPairs();});
$("#next").onclick=wrap(async()=>{offset+=40;await loadPairs();});
$("#cloud-first").onchange=wrap(async e=>{
  if (!session) return;
  const result=await api("/api/policy",{method:"POST",body:JSON.stringify({cloud_first_keeper:e.target.checked})});
  await poll(result.job);await refresh();if (selected) await selectPair(selected.id);notify(I18n.t("Keeper suggestions updated"));
});
$("#policy").onchange=wrap(async e=>{
  if (!session) return;
  const result=await api("/api/policy",{method:"POST",body:JSON.stringify({policy:e.target.value})});
  await poll(result.job);await refresh();if (selected) await selectPair(selected.id);notify(I18n.t("Keeper suggestions updated"));
});
function batch(mode) {
  if (!session) {notify(I18n.t("Load a library first"),true);return;}
  batchMode=mode;
  $("#batch-title").textContent=mode==="ready"?I18n.t("Stage compatible pairs?"):I18n.t("Resolve differences in automatic cues?");
  $("#batch-description").textContent=mode==="ready"?I18n.t("Stage pairs with matching media evidence and compatible cues and ratings. A sibling with other cues is preferred, followed by your selected usage rule."):I18n.t("When an older cue with an automatic label conflicts with the selected keeper’s slot, retain the keeper’s cue. Other cue and rating conflicts stay in review. This batch uses the current length, cue and search selectors.");
  $("#batch-dialog").showModal();
}
$("#bulk-ready").onclick=()=>batch("ready");$("#bulk-auto").onclick=()=>batch("auto");
$("#confirm-batch").onclick=wrap(async()=>{
  $("#batch-dialog").close();
  progress(20,I18n.t("Staging batch decisions"));
  try {
    const result=await api("/api/bulk",{method:"POST",body:JSON.stringify({...scopeValues(),mode:batchMode})});
    session=result.session;renderSession();await loadPairs();notify(num(result.count)+" "+I18n.t("merges staged ·")+" "+num(result.covered)+" "+I18n.t("comparisons already covered ·")+" "+num(result.blocked)+" "+I18n.t("group choices held"));
  } finally {finishProgress();}
});
$('#export-reference-target').onchange=wrap(async event=>{
  const target=event.target.value;event.target.disabled=true;
  try{
    const response=await api('/api/export-target',{method:'POST',body:JSON.stringify({target})});
    session=response.session;
  }finally{renderWorkflow();}
});
$("#reference-form").onsubmit=wrap(async e=>{
  e.preventDefault();
  const result=await api("/api/relocation",{method:"POST",body:JSON.stringify({track_id:$("#reference-track").value.trim(),uri:$("#reference-uri").value.trim()})});
  session=result.session;renderSession();notify(I18n.t("Reference staged for the exported copy"));
});
async function generateExport(format) {
  if (!session || busy) return;
  $("#export-pair").disabled=true;
  try {
    const started=await api("/api/export",{method:"POST",body:JSON.stringify({format})});
    const result=await poll(started.job);
    const target=$(format==="pair"?"#paired-downloads":format==="xml"?"#export-downloads":"#zip-downloads");
    target.hidden=false;target.innerHTML=exportCard(result);bindExportCopies();
    await refresh();notify(format==="pair"?I18n.t("XML + ZIP validated and saved together"):I18n.t("Export validated and saved"));
  } finally {renderWorkflow();}
}
// Staged merges that a native backup export refuses. The server counts them from the same merge results as that refusal.
// A library without native export has nothing to refuse, so nothing is asked or shown for it.
let xmlOnlyMergeRead=0,xmlOnlyMergeWorkspace;
// The notice and its button belong to one workspace. When another is loaded, the notice is hidden at once and a
// count still on its way is dropped, so the button never unstages merges whose titles are not on screen.
function forgetXmlOnlyMerges() {
  if (xmlOnlyMergeWorkspace===session?.id) return;
  xmlOnlyMergeWorkspace=session?.id;xmlOnlyMergeRead++;$("#xml-only-merges").hidden=true;$("#carried-grid-merges").hidden=true;
}
async function loadXmlOnlyMerges() {
  const box=$("#xml-only-merges"),grids=$("#carried-grid-merges"),turn=++xmlOnlyMergeRead,workspaceId=session?.id;
  const none={status:"fulfilled",value:{count:0}};
  // Each count is read on its own: a failed read hides only its own notice.
  const [cues,carriedGrids]=String(session?.metadata?.version || "").split(".")[0]==="7"
    ? await Promise.allSettled([api("/api/merges/xml-only-cues"),api("/api/merges/carried-grids")]) : [none,none];
  const failed=[cues,carriedGrids].find(read=>read.status==="rejected");
  if (turn===xmlOnlyMergeRead && session?.id===workspaceId) {
    const found=cues.status==="fulfilled" ? cues.value : {count:0};
    const carried=carriedGrids.status==="fulfilled" ? carriedGrids.value : {count:0};
    // #255: merges that carry a donor's beat grid, which a native backup cannot write.
    grids.hidden=!carried.count;
    if (carried.count) {
      I18n.text($("#carried-grid-merges-count"),"Staged merges that carry a donor's beat grid: {count}",{count:carried.count});
      $("#carried-grid-merges-titles").innerHTML=carried.titles.map(title=>"<bdi>"+esc(title)+"</bdi>").join(" · ");
    }
    box.hidden=!found.count;
    if (found.count) {
      I18n.text($("#xml-only-merges-count"),"Staged merges with XML-only cues: {count}",{count:found.count});
      $("#xml-only-merges-titles").innerHTML=found.titles.map(title=>"<bdi>"+esc(title)+"</bdi>").join(" · ");
    }
  } else if (turn===xmlOnlyMergeRead && failed) {box.hidden=true;grids.hidden=true;}
  if (failed) throw failed.reason;
}
$("#carried-grid-merges-keep").onclick=wrap(async event=>{
  if (!session || busy) return;
  event.currentTarget.disabled=true;
  try {
    const result=await api("/api/merges/keep-grid",{method:"POST",body:JSON.stringify({selection:"carried_grids"})});
    session=result.session;renderSession();
    await Promise.all([loadXmlOnlyMerges(),loadPairs()]);
    if (selected?.decision && !groupMode) await selectPair(selected.id);
    notify(I18n.t("Merges set to keep the keeper's grid: {count}",{count:result.count}));
  } finally {renderWorkflow();}
});
$("#xml-only-merges-undo").onclick=wrap(async event=>{
  if (!session || busy) return;
  event.currentTarget.disabled=true;
  try {
    const result=await api("/api/merges/undo",{method:"POST",body:JSON.stringify({selection:"xml_only_cues"})});
    session=result.session;renderSession();
    await Promise.all([loadXmlOnlyMerges(),loadPairs()]);
    // The open comparison may be one of the merges that were unstaged.
    if (selected?.decision && !groupMode) await selectPair(selected.id);
    notify(I18n.t("Merges with XML-only cues unstaged: {count}",{count:result.count}));
  } finally {renderWorkflow();}
});
$("#export-pair").onclick=wrap(async()=>generateExport("pair"));
$("#export-xml").onclick=wrap(async()=>generateExport("xml"));

function applyTheme(value) {
  preferences.set("workbench-theme",value);
  const actual=value==="system" ? matchMedia("(prefers-color-scheme: light)").matches?"light":"dark" : value;
  document.documentElement.dataset.theme=actual;
  $("#theme").value=value;
}
applyTheme(preferences.get("workbench-theme") || "dark");
$("#theme").onchange=e=>applyTheme(e.target.value);
matchMedia("(prefers-color-scheme: light)").addEventListener("change",()=>{if ($("#theme").value==="system") applyTheme("system");});
let statsRevision=0;
async function renderStatistics(reveal) {
  const revision=++statsRevision;
  CloudAnalysis.statisticsSetup();
  const preferences=window.DisplayPreferences;
  const preferenceHost=$('#stats-display-preferences');
  if(preferenceHost&&!preferenceHost.children.length){preferenceHost.innerHTML=preferences.controls({keys:false,sidecars:true});$('#stats-apply').before(preferenceHost);preferences.sync();}
  const native=window.NativeCollection?.active();
  if (!session && !native){for(const id of ['stats-cards','length-histogram','added-histogram','release-histogram','genre-histogram','stats-omitted'])$('#'+id).innerHTML='';window.CollectionStorage.render(null);window.QualityUpgrades.show('');if($('#stats-source-note'))$('#stats-source-note').hidden=true;if($('#statistics-release-order'))$('#statistics-release-order').disabled=true;$('#stats-cohort').disabled=false;return;}
  const params=new URLSearchParams({min:$("#stats-min").value || "0",max:$("#stats-max").value,cohort:$("#stats-cohort").value,provider:$('#stats-provider').value,...preferences.args()});
  const selectedSource=window.NativeCollection?.source();
  const workspaceId=session?.id;
  if(native)params.set('source',selectedSource);
  $('#stats-cohort').disabled=!!native;
  if(!native)window.QualityUpgrades.show('');
  const pending=api((native?'/api/collection/statistics?':'/api/statistics?')+params);
  // The upgrade list covers the whole selected capture or snapshot, whatever the length range above. It reads
  // the same collection as the statistics, so it is requested once that request has settled, not beside it.
  const upgrades=()=>{if(native&&revision===statsRevision&&selectedSource===window.NativeCollection?.source())void window.QualityUpgrades.show(selectedSource);};
  pending.then(upgrades,upgrades);
  const data=await pending;
  if(revision!==statsRevision || selectedSource!==window.NativeCollection?.source() || !native&&workspaceId!==session?.id)return;
  CloudAnalysis.statisticsPaint(data);
  window.CollectionStorage.render(data.storage, native ? selectedSource : '', {
    min:params.get('min'),max:params.get('max'),provider:params.get('provider'),
    hide_metadata_sidecars:params.get('hide_metadata_sidecars')
  });
  $("#review-scope").textContent=I18n.t("Review scope ·")+" "+($("#stats-min").value || "0")+"–"+($("#stats-max").value || I18n.t("Unlimited"))+" "+I18n.t("Minutes")+" · "+($("#stats-cohort").value==="xml"?I18n.t("XML siblings"):I18n.t("All backup tracks"));
  if(native)$('#review-scope').textContent=I18n.t('Captured collection')+' · '+data.note;
  const labels=[
    ["total",I18n.t("Total songs"),I18n.t("Within the selected length range")],
    ["analysed",I18n.t("Analyzed songs"),I18n.t("Saved analysis flag in the backup")],...CloudAnalysis.cards(),
    ["rated",I18n.t("Starred songs"),I18n.t("Saved rating above zero")],
    ["full_manual",I18n.t("Full manual cues"),I18n.t("Every cue lacks an automatic label")],
    ["mixed",I18n.t("Half-automated cues"),I18n.t("A mix of automatic and other cues")],
    ["only_auto",I18n.t("Only automatic cues"),I18n.t("Every cue has an automatic label")],
    ["no_cues_no_plays",I18n.t("No cues · zero play count"),I18n.t("Both saved counters are zero")],
    ["no_cues",I18n.t("Songs with no cues"),I18n.t("Any recorded play count")],
    ["albums",I18n.t("Albums"),I18n.t("Distinct album names in this scope")],
    ["authors",I18n.t("Authors / artists"),I18n.t("Distinct primary artist names")],
    ["composers",I18n.t("Composers"),I18n.t("Distinct saved composer names")],
    ["total_playlists",I18n.t("Playlists"),I18n.t("Active native playlists, excluding folders")],
    ["playlists",I18n.t("Playlists in this range"),I18n.t("Playlists containing a selected track")],
    ["broken_xml_targets",I18n.t("Broken XML playlist targets"),I18n.t("Targets outside the XML Collection")],
    ["broken_database_links",I18n.t("Broken database links"),I18n.t("Active native links without an active track")],
    ["orphan_analysis_folders",I18n.t("Unlinked analysis folders"),I18n.t("Folders with no active native reference")],
    ["missing_media",I18n.t("Missing audio files"),I18n.t("Not established by exports; see Media inventory")],
    ["orphan_media",I18n.t("Confirmed orphaned audio"),I18n.t("Unverified until media inventory")]];
  const visible=labels.filter(([key])=>!preferences.get().hide_unknown||data.counters[key]!==null&&data.counters[key]!==undefined);
  $("#stats-cards").innerHTML=visible.map(([key,title,note])=>'<article class="stat-card"'+(['dropbox_paths','google_drive_paths'].includes(key)?' data-cloud-provider="'+key.replace('_paths','')+'"':'')+'><span>'+esc(title)+'</span><strong'+(data.counters[key]===null?' class="value-unverified" title="'+esc(I18n.t("Not counted in this source"))+'"':'')+'>'+(data.counters[key]===null?I18n.t("Unverified"):num(data.counters[key]))+'</strong><small>'+esc(note)+'</small></article>').join("");
  $('#stats-omitted').textContent=[visible.length<labels.length?I18n.t('{count} unverified counters hidden',{count:num(labels.length-visible.length)}):'',preferences.sidecarNote(data)].filter(Boolean).join(' · ');
  for(const [name,id] of [['duration','length-histogram'],['added','added-histogram'],['genre','genre-histogram']])$('#'+id).innerHTML=renderCollectionChart(data.charts[name]);
  renderReleaseYearChart(data.charts.release_year);
  let note=$('#stats-source-note');if(!note){note=document.createElement('p');note.id='stats-source-note';note.className='callout';$('#stats-cards').before(note);}
  note.hidden=!native;if(native)note.textContent=data.note;
  ResultNavigation.commit($('#stats-cards'),native?selectedSource:'workspace:'+workspaceId);
  reveal?.($('#stats-cards'),{label:'Collection statistics'});
}
function renderReleaseYearChart(chart){
  const host=$('#release-histogram');let order=$('#statistics-release-order');
  if(!order){
    const heading=host.parentElement.querySelector('h3'),toolbar=document.createElement('div');
    toolbar.className='statistics-chart-heading';heading.replaceWith(toolbar);toolbar.append(heading);
    order=document.createElement('select');order.id='statistics-release-order';toolbar.append(order);
  }
  const saved=window.BrowseState?.value('statistics-release-order');
  const selected=saved==='count_desc'?'count_desc':'year_desc';
  order.replaceChildren(new Option(I18n.t('Newest years first'),'year_desc'),new Option(I18n.t('Most tracks first'),'count_desc'));
  order.value=selected;order.disabled=false;order.setAttribute('aria-label',I18n.t('Release year distribution'));
  const rows=[...chart.rows].sort((a,b)=>Number(Boolean(a.unknown))-Number(Boolean(b.unknown))||
    (selected==='count_desc'?Number(b.count)-Number(a.count):0)||Number(b.label)-Number(a.label));
  host.innerHTML=renderCollectionChart({...chart,rows});
  host.setAttribute('role','region');host.setAttribute('aria-label',I18n.t('Release year distribution'));
  order.onchange=()=>{window.BrowseState?.set('statistics-release-order',order.value);renderReleaseYearChart(chart);host.scrollTop=0;};
}
function renderCollectionChart(chart){
  const max=Math.max(1,...chart.rows.map(row=>row.count));
  return chart.rows.map(row=>'<div class="hist-row" data-chart-unknown="'+Boolean(row.unknown)+'"><span>'+esc(row.unknown?I18n.t('Unknown'):row.other?I18n.t('Other saved genres')+' · '+num(row.categories)+' '+I18n.t('Categories'):row.label)+'</span><div class="hist-bar"><i style="width:'+100*row.count/max+'%"></i></div><b>'+num(row.count)+'</b></div>').join('')+'<p class="chart-exclusion-note">'+num(chart.displayed)+' / '+num(chart.total)+' '+I18n.t('entries')+(chart.excluded?' · '+I18n.t('{count} unknown hidden',{count:num(chart.excluded)}):'')+'</p>';
}
window.addEventListener('workbench-display-preferences',()=>{if(!$('#view-statistics').hidden)renderStatistics().catch(notifyError);});
$("#stats-apply").onclick=wrap(async event=>{await renderStatistics(ResultNavigation.after(event));offset=0;await loadPairs();});
$("#stats-cohort").onchange=wrap(async event=>{await renderStatistics(ResultNavigation.after(event));offset=0;await loadPairs();});
$("#stats-preset").onchange=wrap(async e=>{
  const range={all:["0",""],music:["1","15"],sets:["30",""],samples:["0","1"]}[e.target.value];
  $("#stats-min").value=range[0];$("#stats-max").value=range[1];
  await renderStatistics(ResultNavigation.after(e));offset=0;await loadPairs();
});
$("#export-zip").onclick=wrap(async()=>generateExport("zip"));

$("#undo-batch").onclick=wrap(async()=>{
  if (!session) return;
  const result=await api("/api/bulk/undo",{method:"POST",body:"{}"});
  session=result.session;renderSession();await loadPairs();notify(num(result.count)+" "+I18n.t("batch decisions undone"));
});

$("#feature-filter").onchange=wrap(async event=>{offset=0;await loadPairs(ResultNavigation.after(event));});

$("#clear-evidence").onclick=wrap(async event=>{evidenceSelected.clear();offset=0;await loadPairs(ResultNavigation.after(event));});
async function loadPresets() {
  const result=await api("/api/presets");
  const current=$("#saved-filter").value;
  $("#saved-filter").innerHTML=("<option value=\"\">"+esc(I18n.t("Choose a preset"))+"</option>")+Object.keys(result.presets).map(name=>'<option>'+esc(name)+'</option>').join("");
  $("#saved-filter").value=current;
  $("#saved-filter").presets=result.presets;
}
$("#save-filter").onclick=()=>$("#preset-dialog").showModal();
$("#preset-form").onsubmit=wrap(async e=>{
  e.preventDefault();
  await api("/api/presets",{method:"POST",body:JSON.stringify({name:$("#preset-name").value.trim(),criteria:scopeValues()})});
  $("#preset-dialog").close();await loadPresets();notify(I18n.t("Filter preset saved"));
});
$("#saved-filter").onchange=wrap(async e=>{
  const values=e.target.presets[e.target.value];if (!values) return;
  $("#search").value=values.q || "";$("#feature-filter").value=values.feature || "all";
  $("#stats-min").value=values.min || "0";$("#stats-max").value=values.max || "";
  $("#stats-cohort").value=values.cohort || "all";
  evidenceSelected=new Set((values.evidence || "").split(",").filter(Boolean));
  metadataFields.forEach(k=>$("#filter-"+k).value=values[k] || "");
  const reveal=ResultNavigation.after(e);
  offset=0;await renderStatistics();await loadPairs(reveal);
});
$("#apply-metadata").onclick=wrap(async event=>{offset=0;await loadPairs(ResultNavigation.after(event));});
async function openSavedSessions() {
  const result=await api("/api/sessions");
  $("#sessions-list").innerHTML=result.sessions.map(s=>'<div class="session-option"><div>'+esc(s.name)+'<small>'+num(s.staged)+(" "+I18n.t("Staged")+" \u00b7 ")+esc(new Date(s.updated*1000).toLocaleString(I18n.language))+(s.available?'':" "+I18n.t("· temporary inputs cleaned or originals unavailable"))+'</small></div><button class="button secondary small" '+(s.available?'data-resume':'data-reattach')+'="'+esc(s.id)+'">'+(s.available?I18n.t("Resume"):I18n.t("Reattach originals"))+'</button></div>').join("") || ("<p>"+esc(I18n.t("No saved workspace yet. Load a matching ZIP and XML to begin."))+"</p>");
  $$('[data-reattach]').forEach(b=>b.onclick=wrap(async()=>{
    resumeTarget=b.dataset.reattach;$('#sessions-dialog').close();await loadWorkspace();$('#resume-import-note').hidden=false;$('#import-dialog').showModal();
  }));
  $$("[data-resume]").forEach(b=>b.onclick=wrap(async()=>{
    $("#sessions-dialog").close();
    const result=await api("/api/sessions/"+b.dataset.resume+"/resume",{method:"POST",body:"{}"});
    await poll(result.job);selected=null;currentGroup=null;offset=0;await refresh();notify(I18n.t("Saved workspace resumed"));
  }));
  $("#sessions-dialog").showModal();
}
for(const button of $$("[data-open-sessions]"))button.onclick=wrap(openSavedSessions);
$("#review-mode").onchange=wrap(async e=>{
  groupMode=e.target.value==="groups";currentGroup=null;selected=null;offset=0;
  $$("[data-review-group-key]").forEach(node=>node.hidden=!groupMode);
  await loadPairs();
});
async function selectGroup(group) {
  const sameGroup=currentGroup?.id===group.id;
  const previousKeeper=sameGroup?currentGroup.keeper:null;
  const previousPair=sameGroup?selected?.id:null;
  const previousChosen=sameGroup?chosen:null;
  const preferences=sameGroup?{excluded:currentGroup.excluded,prefer_auto:currentGroup.prefer_auto,prefer_rating:currentGroup.prefer_rating,
    rating_rule:currentGroup.rating_rule,donor_rule:currentGroup.donor_rule,keep_grid:currentGroup.keep_grid}:{};
  const detail=await api("/api/group/details?ids="+encodeURIComponent(group.track_ids.join(",")));
  currentGroup={...group,detail,...preferences,excluded:new Set([...(preferences.excluded || [])].filter(id=>group.track_ids.includes(id))),keeper:group.track_ids.includes(previousKeeper)?previousKeeper:detail.keeper};
  currentGroup.excluded.delete(currentGroup.keeper);
  // Filtered group rows contain only the comparisons still available in this scope.
  const comparison=group.pair_ids.includes(previousPair)?previousPair:group.representative;
  await selectPair(comparison,comparison===previousPair?previousChosen:null);
}
function groupRequest(group) {
  return {track_ids:group.track_ids,keeper:group.keeper,excluded:[...group.excluded],prefer_auto:!!group.prefer_auto,prefer_rating:!!group.prefer_rating,
    ...(group.rating_rule?{rating_rule:"highest"}:{}),...(group.donor_rule?{donor_rule:"newest"}:{}),...(group.keep_grid?{grid:"keeper"}:{})};
}
async function refreshGroupPlan(group,box) {
  const revision=group.previewRevision=(group.previewRevision || 0)+1;
  const button=$('#stage-group');button.disabled=true;
  box.querySelector('#group-plan-summary').textContent=I18n.t("Checking the combined cue and rating choices…");
  const result=await api("/api/group/preview",{method:"POST",body:JSON.stringify(groupRequest(group))});
  if(currentGroup!==group || !box.isConnected || revision!==group.previewRevision)return;
  const labels={keeper:I18n.t("Keeper"),ready:I18n.t("Ready to stage"),held:I18n.t("Held for review"),excluded:I18n.t("Excluded"),already_staged:I18n.t("Already staged")};
  for(const row of result.rows){
    const node=[...box.querySelectorAll('[data-group-status]')].find(n=>n.dataset.groupStatus===row.track_id);
    if(!node)continue;
    node.dataset.status=row.status;node.textContent=labels[row.status];
    if(row.reason){const reason=document.createElement('small');reason.textContent=row.reason;node.append(reason);}
    const checkbox=[...box.querySelectorAll('[data-group-donor]')].find(n=>n.dataset.groupDonor===row.track_id);
    if(checkbox && row.status==='already_staged'){checkbox.checked=true;checkbox.disabled=true;}
  }
  box.querySelector('#group-plan-summary').textContent=I18n.t("Group plan: {ready} ready · {held} held · {excluded} excluded · {staged} already staged",{...result.counts,staged:result.counts.already_staged});
  button.disabled=result.counts.ready===0;
}
function renderGroupControls() {
  const group=currentGroup;
  const box=document.createElement("div");box.className="group-toolbar";
  const names=new Map(group.detail.tracks.map((track,index)=>[track.track_id,I18n.t("Sibling")+' '+num(index+1)]));
  box.innerHTML='<h4>'+esc(I18n.t("Recording group ·"))+' '+num(group.track_count)+' '+esc(I18n.t("siblings"))+'</h4><p>'+esc(I18n.t("Choose one keeper and include the copies to merge. Leave alternate mixes separate. Existing staged merges are unchanged by exclusions."))+'</p><div class="group-options"><label>'+esc(I18n.t("Keep this sibling"))+'<select id="group-keeper">'+group.detail.tracks.map(t=>'<option value="'+esc(t.track_id)+'" '+(group.keeper===t.track_id?'selected':'')+'>'+esc(names.get(t.track_id)+' · '+t.cue_summary.other+' '+I18n.t("other cues ·")+' '+date(t.date_added))+'</option>').join('')+'</select></label><label>'+esc(I18n.t("Inspect a pair"))+'<select id="group-comparison">'+group.pair_ids.map(id=>'<option value="'+esc(id)+'" '+(selected.id===id?'selected':'')+'>'+esc(id.split('~').map(identity=>names.get(identity)).join(' ↔ '))+'</option>').join('')+'</select></label></div><div class="group-members" role="table" aria-label="'+esc(I18n.t("Recording group members"))+'">'+group.detail.tracks.map(t=>'<div class="group-member" role="row"><label role="cell"><input type="checkbox" data-group-donor="'+esc(t.track_id)+'" '+(t.track_id===group.keeper?'disabled':group.excluded.has(t.track_id)?'':'checked')+'><span>'+TrackPlayback.button('',t.track_id,session.id)+'<b class="track-cell-title" dir="auto">'+esc(t.title || I18n.t("Untitled"))+'</b><span class="track-cell-meta"><bdi>'+esc(t.artist || I18n.t("Unknown"))+'</bdi>'+catalogTrackIdentifier(t.catalog_ids)+'</span></span></label><div role="cell"><span>'+num(t.cue_summary.other)+' '+esc(I18n.t("Other cues"))+' · '+num(t.cue_summary.auto)+' '+esc(I18n.t("Auto cues"))+'</span>'+InlineRating.render(t.track_id,t.rating,'session:'+session.id)+'<small>'+esc(date(t.date_added))+'</small></div><div role="cell" class="group-member-status" data-group-status="'+esc(t.track_id)+'">…</div><code class="group-member-path">'+esc(t.xml_location || t.current_path || t.original_path || '')+'</code></div>').join('')+'</div><div class="group-flags"><label><input type="checkbox" id="group-auto" '+(group.prefer_auto?'checked':'')+'>'+esc(I18n.t("Keep the group keeper’s cue when a donor cue is automatic"))+'</label><label><input type="checkbox" id="group-rating" '+(group.prefer_rating?'checked':'')+'>'+esc(I18n.t("Keep the group keeper’s rating when stars disagree"))+'</label><label><input type="checkbox" id="group-rule-rating" '+(group.rating_rule?'checked':'')+'>'+esc(I18n.t("Highest rating wins"))+'</label><label><input type="checkbox" id="group-rule-newest" '+(group.donor_rule?'checked':'')+'>'+esc(I18n.t("When donors disagree, the newest donor wins, by last cue edit or else creation date (cues and beat grid)"))+'</label><label><input type="checkbox" id="group-grid" '+(group.keep_grid?'':'checked')+'>'+esc(I18n.t("Bring a donor's beat grid with its cues when the files are byte-identical"))+'</label></div><p id="group-plan-summary" class="group-plan-summary" role="status"></p><button class="button" id="stage-group" disabled>'+esc(I18n.t("Stage this recording group"))+'</button>';
  $("#detail-panel").prepend(box);
  $("#group-keeper").onchange=wrap(async e=>{group.keeper=e.target.value;group.excluded.delete(group.keeper);renderDetail();});
  $("#group-comparison").onchange=wrap(async e=>selectPair(e.target.value));
  box.querySelectorAll('[data-group-donor]').forEach(input=>input.onchange=wrap(async()=>{if(input.checked)group.excluded.delete(input.dataset.groupDonor);else group.excluded.add(input.dataset.groupDonor);await refreshGroupPlan(group,box);}));
  for(const [id,field] of [['group-auto','prefer_auto'],['group-rating','prefer_rating'],['group-rule-rating','rating_rule'],['group-rule-newest','donor_rule']])box.querySelector('#'+id).onchange=wrap(async e=>{
    group[field]=e.target.checked;
    // One rule for conflicting ratings at a time.
    const other={prefer_rating:['group-rule-rating','rating_rule'],rating_rule:['group-rating','prefer_rating']}[field];
    if(other&&e.target.checked){group[other[1]]=false;box.querySelector('#'+other[0]).checked=false;}
    await refreshGroupPlan(group,box);});
  box.querySelector('#group-grid').onchange=wrap(async e=>{group.keep_grid=!e.target.checked;await refreshGroupPlan(group,box);});
  // The button is enabled while the plan of this group is shown, and stages the group as that plan shows it.
  $("#stage-group").onclick=wrap(()=>{
    const request=groupRequest(group);
    return reviewDecision(currentGroup===group,()=>stageGroup(request));
  });
  refreshGroupPlan(group,box).catch(error=>{if(box.isConnected)box.querySelector('#group-plan-summary').textContent=error.message;});
}
async function stageGroup(request) {
  const at=candidateIndex();
  const result=await api("/api/group/stage",{method:"POST",body:JSON.stringify(request)});
  session=result.session;renderSession();await loadPairs(null,Math.max(0,at));notify(result.count+" "+I18n.t("siblings staged ·")+" "+Object.keys(result.held).length+" "+I18n.t("held for review"));
}

$('#stop-desktop').onclick=wrap(()=>openCleanupDialog());
async function loadAnalyzer() {
  const data=await api("/api/analyzer");
  analyzerInfo=data;
  if(typeof renderDiscoveryHints==='function')await renderDiscoveryHints(data.discovery);
  $("#analyzer-directory").textContent=data.directory;
  $("#analyzer-sources").innerHTML=data.suggestions.map(path=>'<option value="'+esc(path)+'"></option>').join("");
  $("#analyzer-location-guide").innerHTML='<p class="subtle">'+esc(data.discovery.help)+'</p>'+data.discovery.found.map(row=>'<div class="detected-source"><code>'+esc(row.path)+'</code><small>'+esc(row.origin)+'</small><button class="text-button" data-use-source="'+esc(row.path)+("\">"+esc(I18n.t("Use this folder"))+"</button></div>")).join("")+(data.discovery.found.length?"":("<p class=\"subtle\">"+esc(I18n.t("No local database was detected in the standard locations. Enter any accessible source-folder path below."))+"</p>"));
  $$("[data-use-source]").forEach(button=>button.onclick=()=>{$("#analyzer-path").value=button.dataset.useSource;});
  $("#compatibility-matrix").innerHTML=data.compatibility.map(row=>'<div class="compatibility-row"><strong>'+esc(row.version)+'</strong><div><b>'+esc(row.format)+'</b><span>'+esc(row.status)+'</span><small>'+esc(row.detail)+'</small></div></div>').join("");
  $("#analyzer-history").innerHTML=data.reports.map(report=>'<article class="analyzer-history-record"><div><strong>'+esc(report.format)+'</strong><span>'+esc(new Date(report.created).toLocaleString(I18n.language))+' · '+esc(report.read_status.replaceAll("_"," "))+'</span><code>'+esc(report.name||report.source)+'</code></div><button class="button secondary small" data-open-analysis="'+esc(report.id)+("\">"+esc(I18n.t("Open report"))+"</button></article>")).join("") || ("<p class=\"subtle\">"+esc(I18n.t("No saved source-folder reports yet."))+"</p>");
  $$("[data-open-analysis]").forEach(button=>button.onclick=wrap(async()=>{const report=await api('/api/analyzer/'+button.dataset.openAnalysis);renderAnalysis(report);if(report.metadata_available && window.Journeys){await Journeys.load();await Journeys.selectContext('capture:'+report.id,true);}$("#analyzer-result").scrollIntoView({behavior:"smooth",block:"start"});}));
}
let journalReport=null,journalStamp=null,journalStable=0,journalLastRefresh=0,journalActive=false,journalPolling=false,journalRevision=0;
function setJournalStatus(keys,suffix='',tail=[]){
  const element=$('#analyzer-journal-state');if(!element)return;
  element.removeAttribute('data-i18n');
  element.dataset.messageKeys=JSON.stringify(keys);
  element.dataset.messageSuffix=suffix;
  element.dataset.messageTail=JSON.stringify(tail);
  element.textContent=keys.map(key=>I18n.t(key)).join('')+suffix+tail.map(key=>I18n.t(key)).join('');
}
window.addEventListener('workbench-language',()=>{
  const element=$('#analyzer-journal-state');
  if(!element?.dataset.messageKeys)return;
  const keys=JSON.parse(element.dataset.messageKeys),tail=JSON.parse(element.dataset.messageTail||'[]');
  element.textContent=keys.map(key=>I18n.t(key)).join('')+(element.dataset.messageSuffix||'')+tail.map(key=>I18n.t(key)).join('');
});
function journalCaptureSelected(report){
  journalRevision++;
  journalReport=report?.format==='Modern desktop master.db'?report:null;
  journalStamp=null;journalStable=0;
  if($('#analyzer-journal-state'))
    setJournalStatus([journalReport?'Source captured · monitoring is available':'Journal monitoring requires a modern source database capture']);
}
async function pollAnalyzerJournal(){
  if(!$('#analyzer-journal-watch')?.checked || !journalReport || $('#view-analyzer').hidden || document.hidden || busy || journalActive || journalPolling)return;
  const old=journalReport,revision=journalRevision;
  const current=()=>revision===journalRevision && journalReport===old && $('#analyzer-journal-watch').checked && !$('#view-analyzer').hidden && !document.hidden;
  journalPolling=true;
  try{
    const state=await api('/api/analyzer/'+encodeURIComponent(old.id)+'/journal-status',{feedback:false});
    if(!current())return;
    if(!state.supported){setJournalStatus(['Journal monitor unavailable: '],state.message);return;}
    if(!state.changed){
      journalStamp=null;journalStable=0;
      setJournalStatus(['Source files match this capture · no changes detected']);
      return;
    }
    if(state.signature===journalStamp)journalStable++;
    else{journalStamp=state.signature;journalStable=1;}
    setJournalStatus(['Database/journal activity detected · ',journalStable<2?'waiting for stable files':'stable changes detected',...(state.wal_present?[' · WAL present']:[])]);
    if(journalStable<2 || Date.now()-journalLastRefresh<30000 || busy)return;
    journalActive=true;journalLastRefresh=Date.now();
    try{
      const job=await api('/api/analyzer',{method:'POST',body:JSON.stringify({path:old.source,version:old.version_hint||'',recursive_inventory:old.footprint?.scope==='recursive'})});
      const result=await poll(job.job);
      if(!current())return;
      renderAnalysis(result);const appliedRevision=journalRevision;await loadAnalyzer();
      const stillSelected=()=>appliedRevision===journalRevision && $('#analyzer-journal-watch').checked && !$('#view-analyzer').hidden && !document.hidden;
      if(!stillSelected())return;
      if(result.metadata_available && window.Journeys){await Journeys.load();if(!stillSelected())return;await Journeys.selectContext('capture:'+result.id,true);}
      setJournalStatus(['New read-only snapshot captured · '],snapshotMoment(result.created));
    }catch(error){
      if(current())setJournalStatus(['Capture not applied: '],error.message,[' · retry after files are stable']);
    }finally{journalActive=false;}
  }catch(error){if(current())setJournalStatus(['Journal monitor unavailable: '],error.message);}
  finally{journalPolling=false;}
}
$('#analyzer-journal-watch').onchange=()=>{
  journalRevision++;
  journalStamp=null;journalStable=0;
  if(!$('#analyzer-journal-watch').checked)setJournalStatus(['Journal monitoring disabled']);
  else void pollAnalyzerJournal();
};
setInterval(()=>{void pollAnalyzerJournal();},4000);
function renderAnalysis(report) {
  journalCaptureSelected(report);
  const target=$("#analyzer-result");target.hidden=false;
  const db=report.database, inventory=report.footprint;
  const status={get checked(){return I18n.t("Read completed");},get needs_review(){return I18n.t("Needs review");},get unsupported(){return I18n.t("Database unreadable");},get inventory_only(){return I18n.t("File inventory only");}}[report.read_status];
  const metric=(label,value,note="")=>'<article class="stat-card"><span>'+esc(label)+'</span><strong>'+(value===null || value===undefined?I18n.t("Unavailable"):num(value))+'</strong><small>'+esc(note)+'</small></article>';
  const counters=db?.counters || report.xml?.counters || {};
  const health=db?.health || {};
  target.innerHTML=("<article class=\"wide-card analysis-report\"><div class=\"section-heading\"><div><span class=\"eyebrow\">"+esc(I18n.t("READ-ONLY REPORT ·"))+" ")+esc(status)+'</span><h2>'+esc(report.format)+'</h2><p>'+esc(new Date(report.created).toLocaleString(I18n.language))+' · '+(report.version_hint?(report.xml?I18n.t("XML product version")+" ":I18n.t("User-supplied version")+" ")+esc(report.version_hint):I18n.t("Exact application version not inferred"))+'</p></div><a class="button secondary" href="/api/analyzer/'+esc(report.id)+("/report\">"+esc(I18n.t("Download JSON report ↓"))+"</a></div><code class=\"report-source\">")+esc(report.name||report.source)+'</code><p class="read-only-confirmation">'+(report.xml?I18n.t("The XML was read without changing it. No native database conversion was performed."):I18n.t("No changes were written to the source folder. Database queries ran on a temporary private snapshot."))+'</p><div class="analyzer-messages">'+report.messages.map(message=>'<p class="analysis-message '+esc(message.level)+'">'+esc(message.message_key && I18n.has(message.message_key)?I18n.t(message.message_key,message.message_params):message.text)+'</p>').join("")+'</div>'+
    (db?("<div class=\"database-status\"><span>"+esc(I18n.t("Database integrity"))+" "+"<b>")+esc(db.integrity_ok?I18n.t("Passed"):db.integrity.join('; '))+("</b></span><span>"+esc(I18n.t("Storage"))+" "+"<b>")+esc(db.encryption)+("</b></span><span>"+esc(I18n.t("Schema"))+" "+"<b>")+num(db.table_count)+' tables</b></span></div><div class="stats-cards">'+[[I18n.t("Tracks"),"tracks"],[I18n.t("Analyzed tracks"),'analysed'],[I18n.t("Starred tracks"),'rated'],[I18n.t("Playlists"),'playlists'],[I18n.t("Albums"),'albums'],[I18n.t("Artists"),'artists'],[I18n.t("Native cue rows"),'cue_rows'],[I18n.t("Only auto cues"),'only_auto'],[I18n.t("Full manual cues"),'full_manual'],[I18n.t("Half-automated cues"),'mixed'],[I18n.t("No cues"),'no_cues'],[I18n.t("No cues · zero plays"),'no_cues_no_plays']].map(([label,key])=>metric(label,counters[key])).join("")+("</div><h3>"+esc(I18n.t("References and candidate issues"))+"</h3><div class=\"stats-cards\">")+[[I18n.t("Broken track links"),'broken_track_links'],[I18n.t("Repeated recorded-path groups"),'duplicate_recorded_path_groups'],[I18n.t("Tracks in repeated paths"),'tracks_in_duplicate_paths'],[I18n.t("Analysis folders found"),'analysis_folders_found'],[I18n.t("Analysis folders without active links"),'unlinked_analysis_folders'],[I18n.t("Referenced analysis folders absent here"),'analysis_folders_not_found_here']].map(([label,key])=>metric(label,health[key])).join("")+'</div><ul class="analysis-notes">'+db.notes.map(note=>'<li>'+esc(note)+'</li>').join("")+'</ul>':"")+
    (report.xml?("<h3>"+esc(I18n.t("Exported XML metadata"))+"</h3><div class=\"stats-cards\">")+[[I18n.t("Tracks"),"tracks"],[I18n.t("Artists"),'artists'],[I18n.t("Albums"),'albums'],[I18n.t("Genres"),'genres'],[I18n.t("Playlists"),'playlists'],[I18n.t("Tracks with BPM"),'bpm_known'],[I18n.t("Tracks with duration"),'duration_known']].map(([label,key])=>metric(label,counters[key])).join('')+("</div><p class=\"subtle\">"+esc(I18n.t("Title, artist, BPM, duration and other available tags can be browsed in Quick export. These counts describe this XML, rather than native .edb records. Unexported fields remain unknown."))+"</p>"):'')+
    ("<h3>"+esc(I18n.t("Selected-source footprint"))+"</h3><div class=\"footprint-summary\"><strong>")+esc(bytes(inventory.bytes))+'</strong><span>'+num(inventory.files)+" "+I18n.t("files · logical file sizes ·")+" "+num(inventory.cloud_placeholders)+(" "+esc(I18n.t("cloud placeholders"))+"</span></div><div class=\"footprint-table\"><div class=\"footprint-row footprint-header\"><span>"+esc(I18n.t("File type"))+"</span><span>"+esc(I18n.t("Files"))+"</span><span>"+esc(I18n.t("Size"))+"</span><span>"+esc(I18n.t("Share of footprint"))+"</span></div>")+inventory.extensions.map(row=>'<div class="footprint-row"><code>'+esc(row.extension)+'</code><span>'+num(row.files)+'</span><span>'+esc(bytes(row.bytes))+'</span><div class="hist-bar"><i style="width:'+Math.max(0,Math.min(100,100*row.bytes/Math.max(1,inventory.bytes)))+'%"></i></div></div>').join("")+'</div>'+(report.track_paths_available?("<button class=\"button secondary\" id=\"audit-report-storage\">"+esc(I18n.t("Compare music locations for this report →"))+"</button>"):'')+'</article>';
  if ($("#audit-report-storage")) $("#audit-report-storage").onclick=wrap(async()=>{
    await loadAnalyzer();await loadStorageInfo();$("#storage-source-report").value=report.id;showView("storage");
  });
}
$("#analyzer-form").onsubmit=wrap(async event=>{
  event.preventDefault();if (busy) return;
  const button=event.target.querySelector('button[type="submit"]');button.disabled=true;
  try {
    const started=await api("/api/analyzer",{method:"POST",body:JSON.stringify({path:$("#analyzer-path").value,version:$("#analyzer-version").value,recursive_inventory:$("#analyzer-recursive").checked})});
    const report=await poll(started.job);renderAnalysis(report);await loadAnalyzer();if(report.metadata_available && window.Journeys){await Journeys.load();await Journeys.selectContext('capture:'+report.id,true);}
    notify(I18n.t("Read-only source report saved"));if(report.metadata_available)await window.LibraryPreparation?.loaded("capture:"+report.id);$("#analyzer-result").scrollIntoView({behavior:"smooth",block:"start"});
  } finally {button.disabled=false;}
});
$("#refresh-source-locations").onclick=wrap(async()=>{await loadAnalyzer();notify(I18n.t("Default locations and saved database paths checked"));});

const storageNames={get local(){return I18n.t("Other local folders");},get dropbox(){return I18n.t("Dropbox-visible files");},get google_drive(){return I18n.t("Google Drive-visible files");}};
function addStorageRoot(value={}) {
  const row=document.createElement("div");row.className="storage-root";
  row.innerHTML=("<label>"+esc(I18n.t("Folder on this computer"))+"<input class=\"storage-root-path\" value=\"")+esc(value.root || "")+("\" placeholder=\""+esc(I18n.t("Full path to a music folder"))+"\"></label><label>"+esc(I18n.t("Location type"))+"<select class=\"storage-root-kind\"><option value=\"local\">"+esc(I18n.t("Other local folder"))+"</option><option value=\"dropbox\">"+esc(I18n.t("Dropbox folder"))+"</option><option value=\"google_drive\">"+esc(I18n.t("Google Drive folder"))+"</option></select></label><label>"+esc(I18n.t("Recorded prefix · optional"))+"<input class=\"storage-root-prefix\" value=\"")+esc(value.recorded_prefix || "")+("\" placeholder=\""+esc(I18n.t("Old database path, e.g. C:/Music"))+"\"></label><button type=\"button\" class=\"text-button\" aria-label=\""+esc(I18n.t("Remove music folder"))+"\">"+esc(I18n.t("Remove"))+"</button>");
  row.querySelector("select").value=value.kind || "local";
  row.querySelector("button").onclick=()=>row.remove();$("#storage-roots").append(row);
}
addStorageRoot();addStorageRoot({kind:"dropbox"});
$("#add-storage-root").onclick=()=>addStorageRoot();
async function loadStorageInfo() {
  const data=await api("/api/storage");
  const selected=$("#storage-source-report").value;
  $("#storage-source-report").innerHTML=("<option value=\"\">"+esc(I18n.t("Compare folders without a source report"))+"</option>")+(analyzerInfo?.reports || []).filter(row=>row.track_paths_available).map(row=>'<option value="'+esc(row.id)+'">'+esc(new Date(row.created).toLocaleString(I18n.language)+" · "+(row.name||row.source))+'</option>').join("");
  $("#storage-source-report").value=selected;
  $("#storage-suggestions").innerHTML=data.suggestions.length?("<p class=\"subtle\">"+esc(I18n.t("Detected cloud folders · choose only those containing the music you want to compare"))+"</p>")+data.suggestions.map((row,index)=>'<button class="button secondary small" type="button" data-storage-suggestion="'+index+'">'+esc(row.kind==="dropbox"?"Dropbox":"Google Drive")+' · '+esc(row.root)+'</button>').join(""): ("<p class=\"subtle\">"+esc(I18n.t("You can enter any accessible cloud or local folder. Google Drive may use a custom drive letter or mount point."))+"</p>");
  $$("[data-storage-suggestion]").forEach(button=>button.onclick=()=>addStorageRoot(data.suggestions[Number(button.dataset.storageSuggestion)]));
  $("#storage-history").innerHTML=data.reports.map(row=>'<article class="analyzer-history-record"><div><strong>'+num(row.file_locations)+" "+I18n.t("file locations ·")+" "+num(row.totals.cloud_local_candidate_groups)+(" "+esc(I18n.t("cloud/local candidate groups"))+"</strong><span>")+esc(new Date(row.created).toLocaleString(I18n.language))+" "+I18n.t("· policy hint:")+" "+esc(row.policy_hint)+'</span></div><button class="button secondary small" data-storage-open="'+esc(row.id)+("\">"+esc(I18n.t("Open comparison"))+"</button></article>")).join("") || ("<p class=\"subtle\">"+esc(I18n.t("No saved comparisons yet."))+"</p>");
  $$("[data-storage-open]").forEach(button=>button.onclick=wrap(async()=>{storageOffset=0;await loadStorageAudit(button.dataset.storageOpen);$("#storage-result").scrollIntoView({behavior:"smooth",block:"start"});}));
}
function storageBar(locations,key) {
  const total=locations.reduce((sum,row)=>sum+row[key],0);
  return '<div class="storage-bar">'+locations.map(row=>'<span class="storage-color-'+row.kind+'" style="width:'+100*row[key]/Math.max(1,total)+'%" title="'+esc(storageNames[row.kind]+": "+bytes(row[key]))+'"></span>').join("")+'</div><div class="storage-legend">'+locations.map(row=>'<span><i class="storage-color-'+row.kind+'"></i>'+esc(storageNames[row.kind])+' · '+esc(bytes(row[key]))+'</span>').join("")+'</div>';
}
async function loadStorageAudit(id) {
  const scope=$("#storage-scope")?.value || "all";
  storageAudit=await api("/api/storage/"+id+"?"+new URLSearchParams({offset:storageOffset,scope,...CollectionSort.args("storage")}));
  const audit=storageAudit,t=audit.totals,target=$("#storage-result");target.hidden=false;
  const cloudBytes=audit.locations.filter(row=>row.kind!=="local").reduce((sum,row)=>sum+row.logical_bytes,0);
  const allocated=audit.locations.reduce((sum,row)=>sum+row.known_allocated_bytes,0);
  target.innerHTML=("<article class=\"wide-card storage-overview\"><div class=\"section-heading\"><div><span class=\"eyebrow\">"+esc(I18n.t("READ-ONLY COMPARISON ·"))+" ")+esc(new Date(audit.created).toLocaleString(I18n.language))+("</span><h2>"+esc(I18n.t("Visible files and possible copies"))+"</h2><p>"+esc(I18n.t("User policy hint:"))+" ")+esc(audit.policy_hint)+' · '+num(audit.matched_database_tracks)+" "+I18n.t("database tracks matched")+(audit.source_report?'':" "+I18n.t("· no database report linked"))+'</p></div><a class="button secondary" href="/api/storage/'+esc(id)+("/report\">"+esc(I18n.t("Download JSON report ↓"))+"</a></div><div class=\"storage-metrics\">")+[[I18n.t("Cloud-folder logical bytes"),bytes(cloudBytes)],[I18n.t("Known local disk allocation"),bytes(allocated)],[I18n.t("Cloud/local candidate groups"),num(t.cloud_local_candidate_groups)],[I18n.t("Possible extra logical bytes"),bytes(t.potential_extra_logical_bytes)],[I18n.t("Last verified extra identical bytes"),bytes(t.last_verified_extra_logical_bytes)],[I18n.t("Repeated DB reference groups"),num(t.database_reference_groups)]].map(([label,value])=>'<article class="stat-card"><span>'+esc(label)+'</span><strong>'+esc(value)+'</strong></article>').join("")+("</div><h3>"+esc(I18n.t("Logical media size by visible location"))+"</h3>")+storageBar(audit.locations,"logical_bytes")+("<h3>"+esc(I18n.t("Known disk allocation by location"))+"</h3>")+storageBar(audit.locations,"known_allocated_bytes")+("<p class=\"subtle\">"+esc(I18n.t("Cloud-folder logical bytes can also occupy local disk. These measures overlap; they are not account quota usage. Allocation is OS-reported and may be partial on some filesystems."))+"</p><div class=\"storage-location-table\"><div class=\"storage-location-row storage-location-header\"><span>"+esc(I18n.t("Location"))+"</span><span>"+esc(I18n.t("Files"))+"</span><span>"+esc(I18n.t("Logical size"))+"</span><span>"+esc(I18n.t("Known disk allocation"))+"</span><span>"+esc(I18n.t("Detected placeholders"))+"</span></div>")+audit.locations.map(row=>'<div class="storage-location-row"><strong>'+esc(storageNames[row.kind])+'</strong><span>'+num(row.files)+'</span><span>'+esc(bytes(row.logical_bytes))+'</span><span>'+esc(bytes(row.known_allocated_bytes))+(row.unknown_allocation_files?' · '+num(row.unknown_allocation_files)+(" "+I18n.t("Unknown")+""):'')+'</span><span>'+num(row.cloud_placeholders)+'</span></div>').join("")+'</div>'+audit.warnings.map(warning=>'<p class="analysis-message warning">'+esc(warning)+'</p>').join("")+'<ul class="analysis-notes">'+audit.notes.map(note=>'<li>'+esc(note)+'</li>').join("")+("</ul></article><div class=\"section-heading storage-group-heading\"><div><h2>"+esc(I18n.t("Evidence to review"))+"</h2><p>"+esc(I18n.t("Hash verification reads the selected group’s local bytes. No file is deleted or moved."))+"</p></div><select id=\"storage-scope\" aria-label=\""+esc(I18n.t("Storage group scope"))+"\"><option value=\"all\">"+esc(I18n.t("All candidate and reference groups"))+"</option><option value=\"cloud_local\">"+esc(I18n.t("Cloud / local groups only"))+"</option></select></div><div class=\"storage-groups\">")+audit.groups.map(group=>{
    const verified=group.verification;
    const label=verified?(verified.same_file_bytes?I18n.t("Identical bytes verified"):I18n.t("Hash differences found")):group.physical_files===1?(group.files.length>1?I18n.t("Link aliases · one physical file"):I18n.t("Repeated DB references · one file")):group.cloud_local?I18n.t("Possible cloud/local copies"):I18n.t("Possible extra files");
    const held=group.files.some(file=>file.cloud_only);
    return '<article class="wide-card storage-group"><div class="storage-group-header"><strong>'+esc(label)+'</strong><span>'+num(group.physical_files)+" "+I18n.t("physical files ·")+" "+num(group.track_ids.length)+(" "+esc(I18n.t("matched DB records"))+"</span></div><p class=\"subtle\">")+esc(group.evidence.join(" + ").replaceAll("_"," ") || I18n.t("Multiple database references to one scanned path"))+'</p>'+group.files.map(file=>'<div class="storage-file"><span>'+esc(file.kind==="local"?I18n.t("Local"):file.kind==="dropbox"?"Dropbox":"Google Drive")+'</span><code>'+esc(file.path)+'</code><span>'+esc(bytes(file.size))+(file.cloud_only?" "+I18n.t("· placeholder"):'')+'</span></div>').join("")+'<div class="storage-group-actions"><button class="button secondary small" data-storage-verify="'+esc(group.id)+'" '+(held || group.physical_files<2?'disabled':'')+(">"+esc(I18n.t("Verify this group’s file bytes"))+"</button><span class=\"subtle\">")+(held?I18n.t("Download cloud-only files outside this tool first."):verified?I18n.t("Last checked")+" "+esc(new Date(verified.created).toLocaleString(I18n.language))+'. '+I18n.t('Re-scan after file changes.'):I18n.t("Filename/size and path evidence remain unverified until hashing."))+'</span></div></article>';
  }).join("")+'</div><div class="pagination"><span>'+num(audit.group_total?storageOffset+1:0)+'–'+num(Math.min(storageOffset+30,audit.group_total))+" "+I18n.t("of")+" "+num(audit.group_total)+(" "+esc("groups")+"</span><div><button class=\"button secondary small\" id=\"storage-prev\" ")+(storageOffset?'':'disabled')+(">"+esc(I18n.t("← Previous"))+"</button><button class=\"button secondary small\" id=\"storage-next\" ")+(storageOffset+30<audit.group_total?'':'disabled')+(">"+esc(I18n.t("Next →"))+"</button></div></div>");
  CollectionSort.list(".storage-groups","storage",["physical_files"],async()=>{storageOffset=0;await loadStorageAudit(id);});
  $("#storage-scope").value=scope;
  $("#storage-scope").onchange=wrap(async()=>{storageOffset=0;await loadStorageAudit(id);});
  $("#storage-prev").onclick=wrap(async()=>{storageOffset=Math.max(0,storageOffset-30);await loadStorageAudit(id);});
  $("#storage-next").onclick=wrap(async()=>{storageOffset+=30;await loadStorageAudit(id);});
  $$("[data-storage-verify]").forEach(button=>button.onclick=wrap(async()=>{
    if (busy) return;
    const started=await api("/api/storage/"+id+"/verify",{method:"POST",body:JSON.stringify({group:button.dataset.storageVerify})});
    const verified=await poll(started.job);await loadStorageAudit(id);await loadStorageInfo();notify(verified.same_file_bytes?I18n.t("Identical file bytes confirmed"):I18n.t("File contents differ · review this group"));
  }));
}
$("#storage-form").onsubmit=wrap(async event=>{
  event.preventDefault();if (busy) return;
  const roots=$$(".storage-root").map(row=>({root:row.querySelector("input").value.trim(),kind:row.querySelector("select").value,recorded_prefix:row.querySelector(".storage-root-prefix").value.trim()})).filter(row=>row.root);
  const started=await api("/api/storage/scan",{method:"POST",body:JSON.stringify({roots,policy:$("#storage-policy").value,source_report:$("#storage-source-report").value})});
  const result=await poll(started.job);storageOffset=0;await loadStorageAudit(result.id);await loadStorageInfo();$("#storage-result").scrollIntoView({behavior:"smooth",block:"start"});notify(I18n.t("Folder comparison saved · no media content read"));
});
// After a reload, follow again the jobs this tab was following that are still running.
async function resumeTrackedJobs(){
  const tracked=trackedJobs.read();
  if(!tracked.length)return;
  const running=new Set((await api('/api/tasks?active=1',{feedback:false})).tasks.map(task=>task.id));
  const resumed=tracked.filter(id=>running.has(id));
  trackedJobs.write(resumed);
  // Each job is followed on its own, so a failed one does not leave the others untracked.
  for(const job of resumed)await wrap(async()=>{
    await poll(job);
    await refresh();
    notify(I18n.t('The operation that was running when the page reloaded has finished.'));
  })();
}
document.addEventListener('DOMContentLoaded',wrap(async()=>{
  await Activity.loadView($('#view-start'),[refresh()]);
  // The initial refresh already populated the shared context and workspace.
  window.BrowseState?.start({refreshJourneys:false,refreshWorkspace:false});
  await resumeTrackedJobs();
}),{once:true});

window.addEventListener('workbench-stale',()=>{
  let banner=document.getElementById('workspace-stale');
  if(!banner){banner=document.createElement('div');banner.id='workspace-stale';banner.className='callout';banner.setAttribute('role','alert');document.getElementById('page-title').after(banner);}
  banner.innerHTML='<p>'+esc(I18n.t('Workspace changed. Reload it before reviewing or staging more changes.'))+'</p><button class="button" type="button">'+esc(I18n.t('Reload workspace'))+'</button>';
  banner.querySelector('button').onclick=wrap(async()=>{selected=null;chosen=null;currentGroup=null;ReviewWorkspace.closeAll();await refresh();banner.remove();showView('files');});
});
