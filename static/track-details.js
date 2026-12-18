/* A single-track file view. Comments, stars and colours stage in the private sidecar. */
let trackDetailState=null,trackDetailRevision=0;
const trackDialog=$('#track-detail-dialog'),trackExitDialog=$('#track-detail-dismiss');
let trackExitChoice=null,trackOutsidePress=null,trackBackdropClick=false;

function pendingTrackEdits(state){
  const comment=$('#track-comment-text');
  const fields=[...trackDialog.querySelectorAll('[data-track-edit-field]')].filter(input=>{
    const field=input.dataset.trackEditField;
    return input.validity.badInput || input.value!==String(state.record.overrides[field]?.value ?? state.record.original[field] ?? '');
  });
  const ids=trackCatalogAssignment(state) || state.record.file_catalog_ids;
  const track=$('#track-catalog-id').value.trim(),release=$('#track-catalog-release').value.trim();
  return {
    comment:comment.value!==(state.record.overrides.comment?.value ?? state.record.original.comment ?? '')?comment.value:null,
    fields,
    catalog:track!==String(ids?.track_id ?? '') || release!==String(ids?.release_id ?? '')?{track,release}:null
  };
}
function trackEditBusy(s){return s.saving || s.catalogBusy || s.unlocking;}
async function confirmTrackExit(state){
  if(!trackDialog.open || trackDetailState!==state)return false;
  if(trackEditBusy(state) || trackExitChoice)return false;
  const {comment,fields,catalog}=pendingTrackEdits(state);
  if(comment===null && !fields.length && !catalog)return true;
  const status=$('#track-detail-dismiss-status');
  status.textContent='';
  return new Promise(resolve=>{
    trackExitChoice={state,resolve,focus:document.activeElement,resume:Activity.pause()};
    trackExitDialog.showModal();
    const keep=$('#track-detail-keep');
    keep.focus({preventScroll:true});
    if(document.activeElement===trackExitDialog)requestAnimationFrame(()=>{
      if(trackExitChoice?.state===state && document.activeElement===trackExitDialog)keep.focus({preventScroll:true});
    });
  });
}
function finishTrackExitChoice(leave){
  const choice=trackExitChoice;
  if(!choice)return;
  trackExitChoice=null;
  choice.resume();
  trackExitDialog.close();
  if(!leave && choice.focus?.isConnected)choice.focus.focus({preventScroll:true});
  choice.resolve(leave);
}
function closeTrackDetails(state){
  if(trackDetailState!==state || !trackDialog.open)return;
  ++trackDetailRevision;
  trackDetailState=null;
  trackOutsidePress=null;
  trackDialog.close();
}
async function requestTrackClose(){
  const state=trackDetailState;
  if(state && await confirmTrackExit(state))closeTrackDetails(state);
}
$('#track-detail-close').onclick=wrap(requestTrackClose);
trackDialog.addEventListener('cancel',event=>{event.preventDefault();void requestTrackClose();});
// Keep the Escape that opened a confirmation from reaching the new topmost
// dialog's native close watcher in engines that handle Escape after dispatch.
function trackEscape(event,action){
  if(event.key!=='Escape' || event.defaultPrevented || event.isComposing)return;
  event.preventDefault();
  if(!event.repeat)action();
}
trackDialog.addEventListener('keydown',event=>trackEscape(event,()=>{void requestTrackClose();}));

function isTrackBackdrop(event){
  if(event.target!==trackDialog)return false;
  const r=trackDialog.getBoundingClientRect();
  return event.clientX<r.left || event.clientX>=r.right || event.clientY<r.top || event.clientY>=r.bottom;
}
trackDialog.addEventListener('pointerdown',event=>{
  trackBackdropClick=false;
  trackOutsidePress=event.isPrimary && event.button===0 && isTrackBackdrop(event)?event.pointerId:null;
});
trackDialog.addEventListener('pointerup',event=>{
  trackBackdropClick=event.pointerId===trackOutsidePress && isTrackBackdrop(event);
  trackOutsidePress=null;
});
trackDialog.addEventListener('pointercancel',()=>{trackOutsidePress=null;trackBackdropClick=false;});
trackDialog.addEventListener('click',event=>{
  const dismiss=trackBackdropClick && isTrackBackdrop(event);
  trackBackdropClick=false;
  if(dismiss){event.preventDefault();void requestTrackClose();}
});
const trackExitButtons=[...trackExitDialog.querySelectorAll('button')];
const chooseTrackExit=leave=>{if(!trackExitDialog.hasAttribute('aria-busy'))finishTrackExitChoice(leave);};
$('#track-detail-keep').onclick=()=>chooseTrackExit(false);
$('#track-detail-discard').onclick=()=>chooseTrackExit(true);
trackExitDialog.addEventListener('cancel',event=>{event.preventDefault();chooseTrackExit(false);});
trackExitDialog.addEventListener('keydown',event=>trackEscape(event,()=>chooseTrackExit(false)));
$('#track-detail-save-close').onclick=async()=>{
  const choice=trackExitChoice,state=choice?.state,status=$('#track-detail-dismiss-status');
  if(!state || state!==trackDetailState || trackExitDialog.hasAttribute('aria-busy') || trackEditBusy(state))return;
  const {comment,fields,catalog}=pendingTrackEdits(state);
  if(fields.some(input=>!input.validity.valid) || fields.length && !state.record.unlocked ||
     catalog && (!catalogTrackPattern.test(catalog.track) || catalog.release && !catalogTrackPattern.test(catalog.release))){
    status.textContent=I18n.t('Review invalid or locked fields before saving.');
    return;
  }
  trackExitDialog.setAttribute('aria-busy','true');
  for(const button of trackExitButtons)button.disabled=true;
  status.textContent=I18n.t('Saving working edits…');
  try{
    if(comment!==null && !await trackStoreEdit(state,'comment',comment))throw new Error();
    for(const input of fields){
      const field=input.dataset.trackEditField;
      if(!await trackStoreEdit(state,field,input.value))throw new Error();
      input.value=state.record.overrides[field]?.value ?? state.record.original[field] ?? '';
    }
    if(catalog)await stageTrackCatalog(state,{snapshot:state.snapshot,track_id:state.trackId,expected_revision:trackCatalogAssignment(state)?.revision ?? 0});
    if(trackExitChoice===choice && trackDetailState===state)finishTrackExitChoice(true);
  }catch(error){
    if(trackExitChoice===choice)status.textContent=error.message || I18n.t('Could not save the working edits.');
  }finally{
    trackExitDialog.removeAttribute('aria-busy');
    for(const button of trackExitButtons)button.disabled=false;
    if(trackExitChoice===choice)$('#track-detail-keep').focus();
  }
};

const trackHasOverride=(record,field)=>Object.hasOwn(record.overrides,field);
function trackRatingValue(record){
  const value=trackHasOverride(record,'rating')?record.overrides.rating.value:record.original.rating;
  return value==null?null:Number(value);
}
function renderTrackRating(s){
  if(trackDetailState!==s)return;
  const value=trackRatingValue(s.record),palette=$('#track-rating-palette');
  palette.innerHTML=Array.from({length:6},(_,n)=>{
    const label=n?num(n)+' ★':I18n.t('Unrated');
    return '<button type="button" class="track-rating-choice" data-track-rating="'+n+'" aria-pressed="'+(value===n)+'" aria-label="'+esc(I18n.t('Personal stars')+': '+(n?num(n)+' / 5':I18n.t('Unrated')))+'"'+(s.saving?' disabled':'')+'>'+esc(label)+'</button>';
  }).join('');
  palette.setAttribute('aria-busy',String(s.saving));
  $('#track-rating-reset').disabled=s.saving || !trackHasOverride(s.record,'rating');
  const original=s.record.original.rating;
  $('#track-rating-original').textContent=I18n.t('Captured:')+' '+(original==null?I18n.t('Unknown'):num(original)+' / 5');
  $('#track-rating-state').textContent=s.saving?I18n.t('Saving working edits…'):trackHasOverride(s.record,'rating')?I18n.t('Staged working edits')+': '+num(value)+' / 5':I18n.t('No staged changes');
}
function trackColourValue(record){return trackHasOverride(record,'colour')?record.overrides.colour.value:record.original.colour;}
function trackPaletteLabel(item){return I18n.t(item.name)+(item.native_name && item.native_name!==item.name?' · '+item.native_name:'');}
function trackColourLabel(record,value){
  if(value==='')return I18n.t('No assigned colour');
  if(value===null || value===undefined)return I18n.t('Not captured');
  const option=(record.colour_palette || []).find(item=>item.value===value);
  return option?trackPaletteLabel(option):String(value);
}
function renderTrackWorkingEdits(s){
  if(trackDetailState!==s)return;
  const entries=Object.entries(s.record.overrides);
  $('#track-working-count').textContent=num(entries.length);
  $('#track-working-empty').hidden=Boolean(entries.length);
  $('#track-working-list').innerHTML=entries.map(([field,edit])=>{
    const value=field==='colour'?trackColourLabel(s.record,edit.value):String(edit.value ?? '');
    let provenance='';try{const p=JSON.parse(edit.origin);if(p.provider==='MusicBrainz')provenance='<details><summary>MusicBrainz · '+esc(I18n.t('Provenance'))+'</summary><pre>'+esc(JSON.stringify(p,null,2))+'</pre></details>';}catch{}
    return '<li><b>'+esc(field==='colour'?I18n.t('Track colour'):I18n.field(field))+'</b><span>'+esc(value || I18n.t('Empty value'))+'</span>'+provenance+'</li>';
  }).join('');
}
function renderTrackColour(s){
  if(trackDetailState!==s)return;
  const r=s.record,value=trackColourValue(r),editable=r.colour_editable===true;
  $('#track-colour-palette').innerHTML=(r.colour_palette || []).map(item=>{
    const supported=editable && item.supported!==false,selected=value===item.value;
    const hex=/^#[0-9a-f]{6}$/i.test(item.hex || '')?item.hex:null;
    return '<button type="button" class="track-colour-choice" data-track-colour="'+esc(item.value)+'" aria-pressed="'+selected+'"'+(!supported || s.saving?' disabled':'')+(item.reason?' title="'+esc(item.reason)+'"':'')+'><span class="track-colour-swatch'+(hex?'':' unassigned')+'" aria-hidden="true"'+(hex?' style="--track-colour:'+hex+'"':'')+'></span><span>'+esc(trackPaletteLabel(item))+'</span><span class="track-colour-check" aria-hidden="true">'+(selected?'✓':'')+'</span></button>';
  }).join('');
  $('#track-colour-reset').disabled=s.saving || !trackHasOverride(r,'colour');
  $('#track-colour-original').textContent=I18n.t('Captured:')+' '+(r.original.color_name || trackColourLabel(r,r.original.colour));
  $('#track-colour-state').textContent=s.saving?I18n.t('Saving working edits…'):!editable?r.colour_edit_reason || I18n.t('Track colour is unavailable for this snapshot.'):trackHasOverride(r,'colour')?I18n.t('Track colour saved locally. It will be reviewed with the export.')+' '+trackColourLabel(r,value):I18n.t('Choose a colour to save a working edit. No unlock is required.');
  $('#track-colour-palette').setAttribute('aria-busy',String(s.saving));
}
function renderTrackCommentState(s){
  if(trackDetailState!==s)return;
  const saved=s.record.overrides.comment?.value ?? s.record.original.comment ?? '';
  const draft=$('#track-comment-text').value!==saved;
  $('#track-comment-reset').disabled=s.saving || !trackHasOverride(s.record,'comment');
  $('#track-comment-save').disabled=s.saving || !draft;
  $('#track-comment-state').textContent=draft?I18n.t('Unsaved comment changes'):trackHasOverride(s.record,'comment')?I18n.t('Comment saved locally and retained after temporary-file cleanup.'):I18n.t('Comments stage locally without unlocking other fields. Originals and audio tags remain unchanged.');
}
async function trackStoreEdit(s,field,value,reset=false){
  if(s.saving)return false;
  const focusedColour=document.activeElement?.dataset.trackColour;
  const focusedRating=document.activeElement?.dataset.trackRating;
  s.saving=true;renderTrackRating(s);renderTrackColour(s);renderTrackCommentState(s);
  try{
    const body={snapshot:s.snapshot,track_id:s.trackId,field,edit_revision:s.record.edit_revision};
    const result=reset?await api('/api/lab/overrides',{method:'DELETE',body:JSON.stringify(body)}):await labPost('overrides',{...body,value});
    if(result.overrides)s.record.overrides=result.overrides;
    else if(reset)delete s.record.overrides[field];
    else s.record.overrides[field]={value:result.value};
    s.record.edit_revision=result.edit_revision;
    renderTrackWorkingEdits(s);
    window.dispatchEvent(new CustomEvent('workbench-metadata-saved',{detail:{scope:s.record.scope,trackId:s.trackId,record:s.record}}));
    // Refresh export counters without reopening the editor or replacing its drafts.
    const status=await api('/api/status');
    if(session && status.session?.id===session.id){session=status.session;renderSession();}
    return true;
  }finally{
    s.saving=false;renderTrackRating(s);renderTrackColour(s);renderTrackCommentState(s);
    if(trackDetailState===s && focusedColour!==undefined && $('#track-detail-dialog').open){
      const choice=[...$('#track-colour-palette').querySelectorAll('[data-track-colour]')].find(button=>button.dataset.trackColour===focusedColour);
      choice?.focus({preventScroll:true});
    }
    if(trackDetailState===s && focusedRating!==undefined && $('#track-detail-dialog').open)
      $('#track-rating-palette [data-track-rating="'+focusedRating+'"]')?.focus({preventScroll:true});
  }
}

const catalogTrackPattern=/^[1-9][0-9]{0,18}$/;
const catalogApi=(path,body)=>api('/api/onetagger/'+path,{method:'POST',body:JSON.stringify(body)});

function trackCatalogAssignment(state){
  return state.record.catalog_ids?.beatport;
}

function renderTrackCatalog(state,initialize=false){
  const assigned=trackCatalogAssignment(state),fileIds=state.record.file_catalog_ids;
  const track=$('#track-catalog-id'),release=$('#track-catalog-release');
  const hint=$('#track-catalog-hint'),confirm=$('#track-catalog-confirm');
  if(initialize){
    const ids=assigned || fileIds;
    track.value=ids?.track_id ?? '';release.value=ids?.release_id ?? '';
    $('#track-catalog-panel').open=false;
    $('#track-catalog-library').textContent=state.trackId;
    $('#track-catalog-candidate').textContent='';
    $('#track-catalog-status').textContent=assigned?I18n.t('Catalog IDs saved in Workbench'):
      fileIds?.track_id?I18n.t('Catalog IDs read from MP3 tags'):'';
  }
  hint.hidden=Boolean(assigned?.track_id || !state.record.catalog_hint);
  hint.textContent=hint.hidden?'':I18n.t('Filename suggests Beatport track ID {id}',{id:state.record.catalog_hint});
  const preview=state.catalogPreview;
  $('#track-catalog-review').hidden=!preview;
  if(preview){
    $('#track-catalog-filename').textContent=preview.filename;
    $('#track-catalog-before').textContent=catalogPair(preview.before);
    $('#track-catalog-after').textContent=catalogPair(preview.after);
  }else confirm.checked=false;
  track.disabled=release.disabled=Boolean(state.catalogBusy);
  const valid=catalogTrackPattern.test(track.value.trim());
  const unchanged=valid && assigned?.track_id===track.value.trim() && (assigned?.release_id ?? '')===release.value.trim();
  $('#track-catalog-lookup').disabled=Boolean(state.catalogBusy || !catalogTrackPattern.test(track.value.trim() || state.record.catalog_hint || ''));
  $('#track-catalog-stage').disabled=Boolean(state.catalogBusy || !valid || (release.value.trim() && !catalogTrackPattern.test(release.value.trim())) || unchanged);
  $('#track-catalog-preview').disabled=Boolean(state.catalogBusy || !unchanged);
  confirm.disabled=Boolean(state.catalogBusy || !preview?.changed);
  $('#track-catalog-write').disabled=Boolean(state.catalogBusy || !preview?.changed || !confirm.checked);
}

function catalogPair(ids){
  return [ids?.track_id,ids?.release_id].map(id=>id || I18n.t('Unknown')).join(' / ');
}

async function withTrackCatalog(action){
  const state=trackDetailState;
  if(!state || state.catalogBusy)return;
  state.catalogBusy=true;
  renderTrackCatalog(state);
  const body={snapshot:state.snapshot,track_id:state.trackId,expected_revision:trackCatalogAssignment(state)?.revision ?? 0};
  try{await action(state,body);}
  catch(error){
    if(trackDetailState===state){
      $('#track-catalog-status').textContent=error.message;
      state.catalogPreview=null;
    }
  }finally{
    state.catalogBusy=false;
    if(trackDetailState===state)renderTrackCatalog(state);
  }
}

for(const input of [$('#track-catalog-id'),$('#track-catalog-release')]){
  input.addEventListener('input',()=>{
    const state=trackDetailState;if(!state)return;
    state.catalogPreview=null;
    $('#track-catalog-candidate').textContent='';
    renderTrackCatalog(state);
  });
}
$('#track-catalog-lookup').onclick=wrap(()=>withTrackCatalog(async (state,body)=>{
  const catalog_track_id=$('#track-catalog-id').value.trim() || state.record.catalog_hint;
  $('#track-catalog-candidate').textContent='';
  $('#track-catalog-status').textContent=I18n.t('Looking up Beatport track…');
  const result=await catalogApi('catalog-lookup',{snapshot:body.snapshot,track_id:body.track_id,catalog_track_id});
  if(trackDetailState!==state)return;
  const candidate=result.candidate;
  if(!candidate){
    $('#track-catalog-status').textContent=I18n.t('No unique Beatport track found');
    return;
  }
  state.catalogPreview=null;
  $('#track-catalog-id').value=candidate.track_id;
  $('#track-catalog-release').value=candidate.release_id;
  $('#track-catalog-candidate').textContent=candidate.artist+' · '+candidate.title;
  $('#track-catalog-status').textContent=I18n.t('Review the catalog match before staging');
}));
async function stageTrackCatalog(state,body){
  const track=$('#track-catalog-id').value.trim(),release=$('#track-catalog-release').value.trim();
  const result=await catalogApi('catalog-ids/stage',{...body,provider:'beatport',catalog_track_id:track,catalog_release_id:release || null});
  window.dispatchEvent(new CustomEvent('workbench-catalog-ids-saved',{
    detail:{scope:state.record.scope,trackId:state.trackId,catalogIds:result.catalog_ids}
  }));
  if(trackDetailState!==state)return;
  state.record.catalog_ids=result.catalog_ids;
  const assigned=trackCatalogAssignment(state);
  $('#track-catalog-id').value=assigned.track_id;
  $('#track-catalog-release').value=assigned.release_id ?? '';
  state.catalogPreview=null;
  $('#track-catalog-status').textContent=I18n.t('Catalog IDs saved in Workbench');
}
$('#track-catalog-form').onsubmit=wrap(async event=>{
  event.preventDefault();
  if($('#track-catalog-stage').disabled)return;
  await withTrackCatalog(stageTrackCatalog);
});
$('#track-catalog-preview').onclick=wrap(()=>withTrackCatalog(async (state,body)=>{
  $('#track-catalog-confirm').checked=false;
  $('#track-catalog-status').textContent=I18n.t('Reading MP3 tags…');
  const preview=await catalogApi('catalog-ids/preview',body);
  if(trackDetailState!==state)return;
  state.catalogPreview=preview;
  $('#track-catalog-status').textContent=I18n.t(preview.changed?'Review the current and staged MP3 tags':'The MP3 already has these catalog IDs');
}));
$('#track-catalog-confirm').onchange=()=>renderTrackCatalog(trackDetailState);
$('#track-catalog-write').onclick=wrap(()=>{
  if($('#track-catalog-write').disabled)return;
  return withTrackCatalog(async (state,body)=>{
    const preview=state.catalogPreview;
    $('#track-catalog-confirm').checked=false;
    $('#track-catalog-status').textContent=I18n.t('Saving MP3 tags…');
    const result=await catalogApi('catalog-ids/write',{...body,confirmed:true,review_revision:preview.review_revision});
    const saved=await poll(result.job);
    if(trackDetailState!==state)return;
    if(saved?.written!==1)throw new Error(I18n.t('Could not verify the MP3 write'));
    state.catalogPreview=null;
    $('#track-catalog-status').textContent=I18n.t('Catalog IDs saved to MP3 tags');
  });
});

async function openTrackDetails(snapshot,trackId){
  const previous=trackDetailState;
  if(trackDialog.open && previous){
    if(previous.snapshot!==snapshot || String(previous.trackId)!==String(trackId)){
      if(!await confirmTrackExit(previous))return;
      closeTrackDetails(previous);
    }else if(trackExitChoice || trackEditBusy(previous))return;
  }
  const revision=++trackDetailRevision;
  const record=await api('/api/lab/track?'+new URLSearchParams({snapshot,track_id:trackId}));
  if(revision!==trackDetailRevision)return;
  const t=record.original,key=DisplayPreferences.group(t.tonality);
  const nearbyKey=Object.hasOwn(window.WORKBENCH_KEY_NOTATION.keys,key)?key:null;
  const s=trackDetailState={snapshot,trackId,record,nearbyKey,saving:false};
  const title=esc(t.title || I18n.t("Untitled track"));
  $('#track-detail-title').innerHTML=TrackPlayback.button(snapshot,trackId)+
    '<bdi id="track-detail-title-text" class="track-cell-title" title="'+title+'">'+title+'</bdi>';
  $('#track-detail-scope').textContent=record.snapshot_label+' · '+record.scope+' · '+(record.scope.startsWith('session:')?I18n.t("Working edits attach to prepared XML/ZIP copies from this workspace."):I18n.t("Source-snapshot edits remain local to this scope; they do not attach to a different XML/ZIP workspace."));
  const unknown=I18n.t('Unknown');
  const metadata=[
    ['Artist',esc(t.artist || unknown)],['Album',esc(t.album || unknown)],
    ['Saved genre',esc(t.genre || unknown)],
    ['Tonality',DisplayPreferences.keyBadge(t.tonality)+'<small>'+esc(I18n.t('Captured:')+' '+(t.tonality || unknown))+'</small>','track-key-value'],
    ['BPM',esc(insightValue(t.bpm))],['Duration',esc(insightDuration(t.duration))],
    ['Track colour',esc(t.color_name || I18n.t(t.color_status==='unassigned'?'No assigned colour':'Not captured'))],
    ['Saved play count',esc(insightValue(t.play_count))]
  ];
  $('#track-detail-metadata').innerHTML=metadata.map(([label,value,id])=>'<div'+(id?' id="'+id+'"':'')+
    '><span>'+esc(I18n.t(label))+'</span>'+(id?value:'<b>'+value+'</b>')+'</div>').join('');
  const nearby=$('#track-find-nearby');
  nearby.hidden=!nearbyKey;
  nearby.disabled=false;
  if(!$('#track-key-preferences')){const preferences=document.createElement('div');preferences.id='track-key-preferences';preferences.innerHTML=DisplayPreferences.controls({unknown:false});$('#track-detail-metadata').before(preferences);}DisplayPreferences.sync();
  $('#track-native-evidence').hidden=!record.native_evidence;
  $('#track-native-evidence pre').textContent=record.native_evidence?JSON.stringify(record.native_evidence,null,2):'';
  $('#track-comments-panel').open=true;$('#track-advanced-panel').open=false;
  $('#track-comment-text').value=record.overrides.comment?.value ?? t.comment ?? '';
  $('#track-comment-provenance').textContent=(record.comment_captured?I18n.t("Original comment captured."):I18n.t("Original comment not captured. Recapture matching inputs before applying this working comment to an export."))+" "+I18n.t("Comments are excluded from insight tables, CSV and shareable HTML. Rekordbox can append My Tags to comments; retain any text you want to preserve.");
  renderTrackCommentState(s);renderTrackRating(s);renderTrackColour(s);renderTrackWorkingEdits(s);
  $('#track-detail-fields').innerHTML=record.editable_fields.filter(field=>!['comment','colour'].includes(field)).map(field=>{
    const value=record.overrides[field]?.value ?? t[field];
    return '<label>'+esc(I18n.field(field))+'<input data-track-edit-field="'+esc(field)+'" '+(['rating','year'].includes(field)?'type="number" step="1" '+(field==='rating'?'min="0" max="5"':'min="1000" max="'+(new Date().getFullYear()+1)+'"'):'maxlength="255"')+' value="'+esc(value ?? '')+'" '+(!record.unlocked?'disabled':'')+("><small class=\"subtle\">"+esc(I18n.t("Captured:"))+" ")+esc(t[field] ?? I18n.t("Unknown"))+'</small>'+(record.overrides[field]?'<button type="button" class="text-button" data-track-field-reset="'+esc(field)+'" '+(!record.unlocked?'disabled':'')+(">"+esc(I18n.t("Reset override"))+"</button>"):'')+'</label>';
  }).join('');$('#track-detail-unlock').checked=record.unlocked;$('#track-detail-save').disabled=!record.unlocked;$('#track-detail-edit-state').textContent=I18n.t("Other fields start locked. Changes are staged for generated copies only.");
  $$('[data-track-field-reset]').forEach(button=>button.onclick=wrap(async()=>{
    if(!await trackStoreEdit(s,button.dataset.trackFieldReset,undefined,true) || trackDetailState!==s)return;
    $('[data-track-edit-field="'+button.dataset.trackFieldReset+'"]').value=t[button.dataset.trackFieldReset] ?? '';button.hidden=true;notify(I18n.t("Restored the captured field value"));
  }));
  renderTrackCatalog(s,true);
  // Library history for entries of a saved source capture (design 2026-12-13).
  const historyPanel=$('#track-history-panel'),scope=String(record.scope||'');
  historyPanel.hidden=!scope.startsWith('capture:');historyPanel.open=false;
  if(!historyPanel.hidden && window.LibraryHistory)LibraryHistory.fillTrack($('#track-detail-history'),scope,trackId).then(()=>{if(trackDetailState===s)historyPanel.open=true;});
  if(!trackDialog.open){
    trackDialog.showModal();
    $('#track-detail-scroll').scrollTop=0;
    $('#track-detail-close').focus({preventScroll:true});
  }
}
function bindTrackDetails(selector,snapshot){
  TrackPlayback.bind(selector,snapshot);
  InlineRating.bind(selector,snapshot);
  $$(selector+' [data-insight-open]').forEach(button=>button.onclick=wrap(()=>openTrackDetails(snapshot,button.dataset.insightOpen)));
}
async function openTrackDetailsFromSource(source,trackId){
  if(source.startsWith('snapshot:'))return openTrackDetails(source.slice(9),trackId);
  const current=Boolean(session && source==='session:'+session.id);
  if(!current && !source.startsWith('capture:'))throw new Error(I18n.t('Load a workspace to inspect this track'));
  const info=await api('/api/lab');
  let saved=info.snapshots.find(row=>row.scope_key===source);
  if(!saved){
    if(busy)throw new Error(I18n.t('Wait for the current operation before capturing a track snapshot'));
    const result=await labPost('snapshots',{source:current?'session':source.slice(8),label:I18n.t('Track details · loaded collection')});
    saved=await poll(result.job);
  }
  await openTrackDetails(saved.id,trackId);
}

async function openWorkspaceTrack(trackId){
  if(!session)throw new Error(I18n.t('Load a workspace to inspect this track'));
  await openTrackDetailsFromSource('session:'+session.id,trackId);
}
$('#track-find-nearby').onclick=wrap(async event=>{
  const action=event.currentTarget,s=trackDetailState,dialog=$('#track-detail-dialog');
  if(!s?.nearbyKey || s.saving || !dialog.open || action.disabled)return;
  action.disabled=true;
  try{
    if(!await confirmTrackExit(s))return;
    closeTrackDetails(s);
    const revision=trackDetailRevision;
    if(Journeys.context()?.snapshot!==s.snapshot)await Journeys.selectContext('snapshot:'+s.snapshot);
    if(revision!==trackDetailRevision || Journeys.context()?.snapshot!==s.snapshot)return;
    showView('tonality',{nearbyTrack:{snapshot:s.snapshot,key:s.nearbyKey,bpm:s.record.original.bpm}});
  }finally{if(trackDetailState===s)action.disabled=false;}
});
$('#track-comment-save').onclick=wrap(async()=>{
  const s=trackDetailState;if(!s)return;
  if(await trackStoreEdit(s,'comment',$('#track-comment-text').value))notify(I18n.t("Working comment saved"));
});
$('#track-comment-reset').onclick=wrap(async()=>{
  const s=trackDetailState;if(!s)return;
  if(!await trackStoreEdit(s,'comment',undefined,true) || trackDetailState!==s)return;
  $('#track-comment-text').value=s.record.original.comment ?? '';renderTrackCommentState(s);
});
$('#track-comment-text').addEventListener('input',()=>{if(trackDetailState)renderTrackCommentState(trackDetailState);});
$('#track-rating-palette').addEventListener('click',wrap(async event=>{
  const button=event.target.closest('[data-track-rating]'),s=trackDetailState;
  if(!button || button.disabled || !s || trackRatingValue(s.record)===Number(button.dataset.trackRating))return;
  if(await trackStoreEdit(s,'rating',Number(button.dataset.trackRating)))notify(I18n.t('Staged working edits'));
}));
$('#track-rating-reset').onclick=wrap(async()=>{
  const s=trackDetailState;if(s)await trackStoreEdit(s,'rating',undefined,true);
});
$('#track-colour-palette').addEventListener('click',wrap(async event=>{
  const button=event.target.closest('[data-track-colour]'),s=trackDetailState;
  if(!button || button.disabled || !s || trackColourValue(s.record)===button.dataset.trackColour)return;
  if(await trackStoreEdit(s,'colour',button.dataset.trackColour))notify(I18n.t('Working colour saved'));
}));
$('#track-colour-reset').onclick=wrap(async()=>{
  const s=trackDetailState;if(s)await trackStoreEdit(s,'colour',undefined,true);
});
$('#track-detail-unlock').onchange=wrap(async()=>{
  const s=trackDetailState,control=$('#track-detail-unlock');if(!s || s.unlocking)return;
  s.unlocking=true;control.disabled=true;
  try{
    const r=await labPost('unlock',{snapshot:s.snapshot,unlocked:control.checked});
    if(trackDetailState!==s)return;
    s.record.unlocked=r.unlocked;
    for(const input of $$('[data-track-edit-field],[data-track-field-reset]'))input.disabled=!r.unlocked;
    $('#track-detail-save').disabled=!r.unlocked;$('#track-detail-edit-state').textContent=r.unlocked?I18n.t("Staging unlocked for this snapshot scope. Review edited metadata before generating copies."):I18n.t('Other metadata is locked. Comments and colours remain editable.');
  }finally{
    s.unlocking=false;
    if(trackDetailState===s){control.checked=s.record.unlocked;control.disabled=false;}
  }
});
$('#track-detail-edit-form').onsubmit=wrap(async event=>{
  event.preventDefault();const s=trackDetailState;if(!s || !s.record.unlocked)return;let count=0;
  for(const input of $$('[data-track-edit-field]')){
    if(trackDetailState!==s)return;
    const field=input.dataset.trackEditField,previous=s.record.overrides[field]?.value ?? s.record.original[field];
    if(String(previous ?? '')===input.value)continue;
    if(await trackStoreEdit(s,field,input.value))count++;
  }
  $('#track-detail-edit-state').textContent=num(count)+" "+I18n.t("field changes staged locally. Insights continue to show captured values; working edits remain separate.");notify(num(count)+" "+I18n.t("metadata changes staged"));
});
