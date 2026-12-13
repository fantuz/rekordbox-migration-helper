/* Dedicated, opt-in enrichment page with local-only target selection. */
let musicBrainzInfo=null,musicBrainzRevision=0,musicBrainzTargetRevision=0;
let musicBrainzContext={sources:[],snapshots:[]};
let musicBrainzSourceRead=false,musicBrainzPreparing=false,musicBrainzFeatureWrite=false;
const musicBrainzTargetCache=new Map(),musicBrainzTargetPending=new Map();
const musicBrainzSnapshot=()=>$('#musicbrainz-snapshot').value;
const musicBrainzReady=()=>musicBrainzContext.snapshots.some(s=>s.id===musicBrainzSnapshot()&&s.scope_key===$('#musicbrainz-library').value);
const musicBrainzRequiresValue=()=>['genre','album','year','playlist'].includes($('#lab-pilot-target').value);
const musicBrainzHasTarget=()=>!musicBrainzRequiresValue() || Boolean($('#lab-pilot-target-value').value);
function musicBrainzIndicator(anchor,id,active,label='Loading'){
  let notice=$('#'+id);
  if(!notice && active){
    notice=document.createElement('p');notice.id=id;notice.className='subtle scoped-loading';
    notice.setAttribute('role','status');anchor.before(notice);
  }
  if(!notice)return;
  notice.hidden=!active;
  if(active && notice.textContent!==I18n.t(label))notice.textContent=I18n.t(label);
}
async function musicBrainzPoll(job,indicator){
  const cancel=document.createElement('button');
  cancel.id=indicator+'-cancel';cancel.type='button';cancel.className='button secondary small';
  cancel.textContent=I18n.t('Cancel');
  $('#'+indicator).after(cancel);
  try{return await poll(job,null,undefined,{scoped:true,cancelButton:cancel});}
  finally{cancel.remove();}
}
function musicBrainzSourceBusy(){return musicBrainzSourceRead || musicBrainzPreparing;}
function musicBrainzSourceButtons(){
  const pending=musicBrainzSourceBusy(),library=$('#musicbrainz-library');
  const snapshot=$('#musicbrainz-snapshot'),source=library.value;
  library.disabled=pending || !musicBrainzContext.sources.length;
  snapshot.disabled=pending || snapshot.options.length<2;
  $('#musicbrainz-prepare').disabled=pending || !source;
  $('#lab-pilot-enabled').disabled=pending || musicBrainzFeatureWrite || musicBrainzInfo?.musicbrainz_forced_off || !source;
  $('#musicbrainz-source-note').hidden=pending || Boolean(source);
  const region=library.closest('.musicbrainz-source');
  region.setAttribute('aria-busy',String(pending));
  musicBrainzIndicator($('#musicbrainz-source-note'),'musicbrainz-source-reading',pending,musicBrainzPreparing?'Working':'Loading');
  labPilotButtons();
}
function musicBrainzSelectionChanged(){
  // A prior preview does not authorize a different target/sample.
  labPilotSnapshot=null;
  labPilotPreviewDirty=true;
  $('#lab-pilot-consent').checked=false;
  labPilotButtons();
}
async function musicBrainzTargetOptions(){
  const revision=++musicBrainzTargetRevision,snapshot=musicBrainzSnapshot(),target=$('#lab-pilot-target').value;
  const label=$('#musicbrainz-target-value-label'),selector=$('#lab-pilot-target-value');
  const values={genre:'genres',album:'albums',year:'years',playlist:'playlists'};
  label.hidden=!musicBrainzRequiresValue();
  $('#lab-pilot-top').closest('label').hidden=target!=='balanced';
  const hints={
    balanced:'Balance tracks across saved genres.',
    random:'The same seed repeats the random selection.',
    genre:'Only tracks matching the selected saved value are included.',
    album:'Only tracks matching the selected saved value are included.',
    year:'Only tracks matching the selected saved value are included.',
    playlist:'Only tracks matching the selected saved value are included.',
    missing_genre:'Only tracks with missing tags are included.',
    missing_album:'Only tracks with missing tags are included.',
    missing_year:'Only tracks with missing tags are included.'
  };
  $('#musicbrainz-target-hint').textContent=I18n.t(hints[target]||hints.balanced);
  if(!musicBrainzRequiresValue() || !snapshot || !musicBrainzReady()){
    selector.replaceChildren();selector.disabled=true;selector.removeAttribute('aria-busy');$('#musicbrainz-target-retry').hidden=true;labPilotButtons();return;
  }
  const old=selector.value || window.BrowseState?.value(selector.id);
  let choices=musicBrainzTargetCache.get(snapshot);
  $('#musicbrainz-target-retry').hidden=true;
  try{
    if(!choices){
      selector.replaceChildren(new Option(I18n.t('Loading'),''));selector.disabled=true;selector.setAttribute('aria-busy','true');
      $('#musicbrainz-target-hint').textContent=I18n.t('Loading');
      labPilotButtons();
      if(!musicBrainzTargetPending.has(snapshot)){
        const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),15000);
        const pending=api('/api/lab/musicbrainz/targets?'+new URLSearchParams({snapshot}),{feedback:false,signal:controller.signal})
          .finally(()=>{clearTimeout(timer);musicBrainzTargetPending.delete(snapshot);});
        musicBrainzTargetPending.set(snapshot,pending);
      }
      choices=await musicBrainzTargetPending.get(snapshot);
      if(musicBrainzTargetCache.size>=10)musicBrainzTargetCache.delete(musicBrainzTargetCache.keys().next().value);
      musicBrainzTargetCache.set(snapshot,choices);
    }
    if(revision!==musicBrainzTargetRevision || snapshot!==musicBrainzSnapshot() || target!==$('#lab-pilot-target').value)return;
    $('#musicbrainz-target-hint').textContent=I18n.t(hints[target]||hints.balanced);
    const rows=choices[values[target]]||[];
    selector.innerHTML='<option value="">'+esc(I18n.t(rows.length?'Choose a target':'No matching references'))+'</option>'+
      rows.map(r=>'<option value="'+esc(r.value)+'">'+esc(r.label)+' · '+esc(I18n.t('{count} tracks',{count:Number(r.tracks||0)}))+'</option>').join('');
    if(rows.some(r=>r.value===old))selector.value=old;
    else if(rows.length)selector.value=rows[0].value;
    selector.disabled=!rows.length;selector.removeAttribute('aria-busy');
  }catch(error){
    if(revision===musicBrainzTargetRevision){selector.replaceChildren(new Option(I18n.t('The action could not be completed'),''));selector.disabled=true;selector.removeAttribute('aria-busy');$('#musicbrainz-target-hint').textContent=error.message;$('#musicbrainz-target-retry').hidden=false;}
  }
  labPilotButtons();
}
async function loadMusicBrainz(sync=false,requestedSnapshot=''){
  const revision=++musicBrainzRevision;
  musicBrainzSourceRead=true;musicBrainzSourceButtons();
  try{
    const [info,context]=await Promise.all([api('/api/lab'),api('/api/lab/musicbrainz/context')]);
    if(revision!==musicBrainzRevision)return;
    const previousSource=$('#musicbrainz-library').value,previousSnapshot=musicBrainzSnapshot();
    musicBrainzInfo=info;
    musicBrainzContext=context;
    const oldSource=previousSource || window.BrowseState?.value('musicbrainz-library');
    labSelect('#musicbrainz-library',context.sources,s=>s.label);
    const shared=window.Journeys?.context?.();
    const sharedScope=info.snapshots.find(s=>s.id===shared?.snapshot)?.scope_key||shared?.source;
    const requestedScope=context.snapshots.find(s=>s.id===requestedSnapshot)?.scope_key;
    const source=requestedSnapshot
      ? context.sources.find(s=>s.id===requestedScope)
      : context.sources.find(s=>sync&&s.id===sharedScope)||context.sources.find(s=>s.id===oldSource)||context.sources.find(s=>s.id===sharedScope)||context.sources.find(s=>s.kind==='workspace')||context.sources[0];
    $('#musicbrainz-library').value=source?.id||'';
    musicBrainzSelectPrepared(requestedSnapshot);
    if(previousSnapshot && (previousSource!==$('#musicbrainz-library').value || previousSnapshot!==musicBrainzSnapshot()))
      musicBrainzSelectionChanged();
    if(!musicBrainzFeatureWrite)$('#lab-pilot-enabled').checked=info.musicbrainz_enabled;
    musicBrainzSourceRead=false;musicBrainzSourceButtons();
    await Promise.all([musicBrainzTargetOptions(),AudioPaths.load($('#musicbrainz-audio-paths'),source?.id||'')]);
  }finally{
    if(revision===musicBrainzRevision){musicBrainzSourceRead=false;musicBrainzSourceButtons();}
  }
  if(revision!==musicBrainzRevision)return;
  await BackgroundPilot.refresh({readResults:false});
  if(labBatch && revision===musicBrainzRevision && !labPilotResultRead)
    await labLoadPilot(labPilotPaintedBatch!==labBatch);
}
function musicBrainzSelectPrepared(requestedSnapshot=''){
  const choices=musicBrainzContext.snapshots.filter(s=>s.scope_key===$('#musicbrainz-library').value);
  const old=requestedSnapshot || musicBrainzSnapshot() || window.BrowseState?.value('musicbrainz-snapshot');
  labSelect('#musicbrainz-snapshot',choices,s=>s.label+' · '+snapshotMoment(s.created));
  $('#musicbrainz-snapshot').value=choices.some(s=>s.id===old)?old:choices[0]?.id||'';
}
$('#musicbrainz-library').onchange=wrap(async()=>{
  musicBrainzSelectionChanged();musicBrainzSelectPrepared();musicBrainzSourceButtons();
  await Promise.all([musicBrainzTargetOptions(),AudioPaths.load($('#musicbrainz-audio-paths'),$('#musicbrainz-library').value)]);
});
$('#musicbrainz-prepare').onclick=wrap(async()=>{
  const source=$('#musicbrainz-library').value;if(!source || musicBrainzSourceBusy())return;
  musicBrainzPreparing=true;musicBrainzSelectionChanged();musicBrainzSourceButtons();
  try{
    const job=await api('/api/lab/musicbrainz/prepare',{method:'POST',body:JSON.stringify({source})});
    const result=await musicBrainzPoll(job.job,'musicbrainz-source-reading');
    if($('#musicbrainz-library').value!==source)return;
    await loadMusicBrainz();
    if(![source,result.source].includes($('#musicbrainz-library').value))return;
    $('#musicbrainz-library').value=result.source;musicBrainzSelectPrepared();$('#musicbrainz-snapshot').value=result.id;
    await Promise.all([musicBrainzTargetOptions(),AudioPaths.load($('#musicbrainz-audio-paths'),result.source)]);
  }finally{musicBrainzPreparing=false;musicBrainzSourceButtons();}
});
$('#musicbrainz-target-retry').onclick=wrap(()=>musicBrainzTargetOptions());
$('#musicbrainz-snapshot').onchange=wrap(async()=>{
  musicBrainzSelectionChanged();
  const snapshot=musicBrainzSnapshot();
  await musicBrainzTargetOptions();
  if(snapshot && snapshot===musicBrainzSnapshot())await Journeys.selectContext('snapshot:'+snapshot);
});
$('#lab-pilot-target').onchange=wrap(async()=>{musicBrainzSelectionChanged();await musicBrainzTargetOptions();});
$('#lab-pilot-target-value').onchange=musicBrainzSelectionChanged;
$('#lab-pilot-include-unavailable').onchange=musicBrainzSelectionChanged;
for(const id of ['lab-pilot-size','lab-pilot-top','lab-pilot-seed','lab-pilot-speed']){
  $('#'+id).addEventListener('change',musicBrainzSelectionChanged);
}
window.addEventListener('workbench-context',()=>{
  if(!$('#view-musicbrainz').hidden)loadMusicBrainz(true).catch(error=>notify(error.message,true));
});
window.addEventListener('workbench-language',()=>{
  if(!$('#view-musicbrainz').hidden)void musicBrainzTargetOptions();
});

window.addEventListener('workbench-audio-paths',()=>{musicBrainzSelectionChanged();});

musicBrainzSourceButtons();
