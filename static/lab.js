/* All library-derived strings are escaped; mutations use the local action token. */
let labInfo=null,labReport=null,labReportOffset=0,labReportRevision=0,labTrackOffset=0,labTrackRows=[],labEdited=null,labUnlocked=false,labTracksRevision=0;
let labBatch=null,labPilotOffset=0,labPilotTimer=null,labPilotStatus=null,labPilotRevision=0,labPilotSnapshot=null,labPilotPreviewDirty=false,labPilotSort=preferences.get('workbench-mb-sort')||'sample',labPilotDirection=preferences.get('workbench-mb-direction')||'asc';
let labPilotResultRead=0,labPilotResultTotal=0,labPilotResultSignature='',labPilotPaintedBatch=null;
let labPilotPreviewBusy=false,labPilotStartBusy=false,labPilotCancelBusy=false;
const labPilotSortChoices=[['sample','Original order'],['title','Title'],['artist','Artist'],['genre','Genre'],['status','Status'],['confidence','Similarity'],['candidate','Candidate title'],['year','Year'],['community','Community rating'],['file_status','File status']];
if(!labPilotSortChoices.some(([field])=>field===labPilotSort))labPilotSort='sample';
if(!['asc','desc'].includes(labPilotDirection))labPilotDirection='asc';
function rememberPilotSort(){
  preferences.set('workbench-mb-sort',labPilotSort);preferences.set('workbench-mb-direction',labPilotDirection);
}
function pilotFileStatus(status){
  const labels={playable:'Accessible',missing:'Missing',inaccessible:'Inaccessible',unverified:'Unverified',unchecked:'Unchecked'};
  return esc(I18n.t(labels[status]||'Unchecked'));
}
const labPost=(url,data)=>api('/api/lab/'+url,{method:'POST',body:JSON.stringify(data)});
const labSnapshot=()=>$('#lab-snapshot').value;
const labStemsFields=['asset_family','provider','cache_state','eligibility','source_provider','recordbox_variant'];
const labReportFilterFields=['severity','validation',...labStemsFields];
const labStemsLabels={
  asset_family:{candidate:'Candidate assets',stem_container:'Stem containers',separation_cache:'Separation caches',preparation_manifest:'Preparation manifests',retention_set:'Retention sets',source_eligibility:'STEMS eligibility',analysis:'Analysis',capture:'DRUM CAPTURE',player_settings:'Player settings',device_catalog:'Device catalogs'},
  provider:{unknown:'Unknown',native_instruments:'Native Instruments',rbstemsplus:'RB Stems Plus',recordbox:'Recordbox',rekordbox:'rekordbox'},
  cache_state:{unknown:'Unknown',present:'Present',consistent:'Manifest consistent',incomplete:'Incomplete',stale:'Stale',profile_mismatch:'Profile mismatch',unavailable:'Unavailable'},
  eligibility:{unknown:'Unknown',candidate:'Candidate',blocked:'Blocked'},
  source_provider:{unknown:'Unknown',local:'Local files',apple_music:'Apple Music',spotify:'Spotify',other_streaming:'Other streaming'},
  recordbox_variant:{speed:'Speed',quality:'Sound quality',unidentified:'Unknown'}
};
const labStemsAll={asset_family:'All asset families',provider:'All asset providers',cache_state:'All cache states',eligibility:'All eligibility states',source_provider:'All source providers',recordbox_variant:'All Recordbox models'};
const labReportName=r=>r.kind+' · '+new Date(r.created).toLocaleString(I18n.language);
const labReportFilters=()=>Object.fromEntries(labReportFilterFields.map(field=>[field,$('#lab-report-'+field).value]));
const labSummaryLabels=Object.freeze({
  saved_sessions:'Saved sessions',saved_entries:'Saved entries',track_order_captured:'Track order captured',
  entries:'Entries',distinct_tracks:'Distinct tracks',repeated_entries:'Repeated entries',missing_metadata:'Missing track metadata',
  collection_tracks:'Collection tracks',playlists:'Playlists',captured_sessions:'Captured sessions',
  outside_playlists:'Tracks outside playlists',history_metadata_missing:'History entries without track metadata',
  tracks_checked:'Tracks checked',window_seconds:'Seconds heard per track',grid_matches:'Matches',grid_offset:'Offset',
  grid_tempo:'Tempo differs',grid_different_audio:'Looks like different audio',grid_not_checked:'Could not check'
});
const labSummary=data=>'<div class="lab-summary">'+Object.entries(data || {}).filter(([,v])=>v===null || typeof v!=='object').map(([k,v])=>'<div><span>'+esc(I18n.t(Object.hasOwn(labSummaryLabels,k)?labSummaryLabels[k]:k.replaceAll('_',' ')))+'</span><b>'+esc(v===null?I18n.t("Unknown"):v===true?I18n.t("Yes"):v===false?I18n.t("No"):v)+'</b></div>').join('')+'</div>';
function labSelect(selector,items,label,empty=I18n.t("Choose a snapshot")) {
  const el=$(selector),old=el.value || window.BrowseState?.value(el.id);el.innerHTML='<option value="">'+esc(empty)+'</option>'+items.map(r=>'<option value="'+esc(r.id)+'">'+esc(label(r))+'</option>').join('');
  if(items.some(r=>r.id===old))el.value=old;
}
async function loadLab() {
  labInfo=await api('/api/lab');
  window.GridNudge?.setWorkspace(labInfo.workspace);
  window.AudioGrid?.setWorkspace(labInfo.workspace);
  const sources=[...(labInfo.workspace?[{id:'session',get label(){return I18n.t("Loaded XML + ZIP workspace");}},{id:'orphans',get label(){return I18n.t("Unreferenced local tags (scan Media inventory first)");}}]:[]),...labInfo.sources.map(r=>({...r,label:I18n.t("Source capture ·")+" "+snapshotMoment(r.created)+' · '+r.label}))];
  labSelect('#lab-source',sources,r=>r.label,I18n.t("Choose input capture"));
  const label=r=>r.label+' · '+snapshotMoment(r.created);
  for(const selector of ['#lab-snapshot','#lab-before','#lab-after'])labSelect(selector,labInfo.snapshots,label);
  const shared=window.Journeys?.context?.();
  if(!labSnapshot() && shared?.snapshot && labInfo.snapshots.some(r=>r.id===shared.snapshot))$('#lab-snapshot').value=shared.snapshot;
  if(!labSnapshot() && shared && !shared.snapshot){$('#lab-snapshot').value='';$('#lab-tracks').replaceChildren();$('#lab-edit-form').hidden=true;}
  if(!shared && !labSnapshot() && labInfo.snapshots.length)$('#lab-snapshot').value=labInfo.snapshots[0].id;
  labSelect('#lab-report-select',labInfo.reports,labReportName,I18n.t("Choose an evidence report"));
  labLimitRender();$('#lab-report-delete').hidden=!$('#lab-report-select').value;
  $('#lab-pilot-enabled').checked=labInfo.musicbrainz_enabled;$('#lab-pilot-enabled').disabled=labInfo.musicbrainz_forced_off;
  labPilotButtons();await labSnapshotChanged(false);
  if(window.BackgroundPilot)await BackgroundPilot.refresh();
  if(typeof renderDiscoveryHints==='function')await renderDiscoveryHints();
}
async function labSnapshotChanged(clear=true) {
  const s=labInfo.snapshots.find(r=>r.id===labSnapshot());
  $('#lab-unlock').disabled=!s;
  for(const kind of ['backup','readiness','tempo'])$('#lab-'+kind).disabled=!s;
  if(!s){labEdited=null;labUnlocked=false;$('#lab-unlock').checked=false;$('#lab-tracks').replaceChildren();$('#lab-tracks-count').textContent='';$('#lab-edit-form').hidden=true;$('#lab-edit-state').textContent=I18n.t('Read-only');}
  $('#lab-snapshot-info').textContent=s?I18n.t("Scope:")+" "+s.scope_key+" "+I18n.t("· Original snapshots remain immutable.")+" "+(s.scope_key.startsWith('session:')?I18n.t("Staged edits apply to copy exports from this same workspace."):I18n.t("Edits apply to offline HTML; they do not attach to a different XML/ZIP workspace.")):I18n.t("Save a snapshot from a loaded workspace or Source analyzer capture.");
  if(clear){labTrackOffset=0;labEdited=null;$('#lab-edit-form').hidden=true;}
  if(s)await labLoadTracks();
}
async function labShowReport(result) {
  await loadLab();
  if(result?.id && result.summary){$('#lab-report-select').value=result.id;labReportOffset=0;for(const id of ['section',...labReportFilterFields])$('#lab-report-'+id).value='';await labLoadReport();}
}
async function labRun(url,data) {
  const r=await labPost(url,data),result=await poll(r.job);await labShowReport(result);
  return result;
}
$$('[data-lab-tab]').forEach(b=>b.onclick=()=>{
  $$('.lab-panel').forEach(p=>p.hidden=p.id!=='lab-panel-'+b.dataset.labTab);
  $$('[data-lab-tab]').forEach(t=>t.classList.toggle('selected',t===b));
});
$('#lab-capture-form').onsubmit=wrap(async e=>{e.preventDefault();const r=await labRun('snapshots',{source:$('#lab-source').value,label:$('#lab-label').value});if(window.Journeys){await Journeys.load();await Journeys.selectContext('snapshot:'+r.id);}$('#lab-snapshot').value=r.id;await labSnapshotChanged();if(r.files_not_read)notify(I18n.t('Snapshot saved. The tag capture limit left {skipped} of {total} files unread.',{skipped:r.files_not_read,total:r.files_total}));
  else notify(I18n.t("Immutable snapshot saved locally"));});
$('#lab-snapshot').onchange=wrap(()=>labSnapshotChanged());
for(const kind of ['consistency','coverage','assets'])$('#lab-'+kind).onclick=wrap(()=>labRun('check',{snapshot:labSnapshot(),kind,working:$('#lab-working').checked,min_cues:$('#lab-min-cues').value,min_manual:$('#lab-min-manual').value,require_analysis:$('#lab-analysis-required').checked,paths:pathLines($('#lab-assets-path').value),verify:$('#lab-assets-verify').checked}));
for(const kind of ['backup','readiness','tempo'])$('#lab-'+kind).onclick=wrap(()=>labRun('check',{
  snapshot:labSnapshot(),kind,working:$('#lab-working').checked,
  path:$('#lab-backup-path').value,verify:$('#lab-backup-verify').checked,
  profile:$('#lab-readiness-profile').value,filesystem:$('#lab-readiness-filesystem').value
}));
$('#lab-formats').onclick=wrap(()=>labRun('check',{snapshot:labSnapshot(),kind:'formats',paths:pathLines($('#lab-formats-path').value),verify:$('#lab-formats-verify').checked}));
$('#lab-source-insights').onclick=wrap(()=>labRun('check',{snapshot:labSnapshot(),kind:'source_insights'}));
$('#lab-stems').onclick=wrap(()=>labRun('check',{snapshot:labSnapshot(),kind:'stems',paths:pathLines($('#lab-stems-path').value),verify:$('#lab-stems-verify').checked,
  recordbox_sources:pathLines($('#lab-stems-recordbox-sources').value),
  profile:Object.fromEntries(['target','enabled','mode','quality','parts','source_provider','platform','architecture','app_version','engine_version','runtime_version','model_sha256'].map(field=>[field,$('#lab-stems-'+field).value]))}));
$('#lab-compare-form').onsubmit=wrap(async e=>{e.preventDefault();await labRun('compare',{before:$('#lab-before').value,after:$('#lab-after').value,tolerance_ms:$('#lab-tolerance').value});});

function labFindingName(section) {
  if(section.startsWith('grid_') && Object.hasOwn(labSummaryLabels,section))return I18n.t(labSummaryLabels[section]);
  if(section==='usb_catalog_folder')return I18n.t('USB catalog folder');
  return section==='recordbox_stems_pair'?I18n.t('Speed and quality pair'):section.replaceAll('_',' ');
}

const labGridReasons=Object.freeze({
  no_grid:'No saved beat grid in the backup.',no_file:'No readable local audio file at the recorded paths.',
  not_readable:'The audio file cannot be read.',cloud_placeholder:'Online-only cloud file. It was not downloaded, so it was not checked.',
  synced_folder:'In a synced cloud folder. Allow reading such files to check it.',no_ffmpeg:'FFmpeg was not found on this computer.',
  model_unavailable:'The beat tracker model is missing or damaged.',not_decodable:'FFmpeg could not decode this file.',
  few_beats_heard:'Too few beats heard in this piece.',few_grid_beats:'The saved grid has too few beats in this piece.'
});
function labGridDetail(row) {
  const folded=row.checked_at==='double'?' '+I18n.t('Compared at double the saved tempo, because the tracker hears 70 to 180 BPM.'):
    row.checked_at==='half'?' '+I18n.t('Compared at half the saved tempo, because the tracker hears 70 to 180 BPM.'):'';
  return labGridResult(row)+(row.result==='not_checked'?'':folded);
}
function labGridResult(row) {
  const ms=value=>I18n.number(Math.round(Math.abs(value)));
  if(row.result==='matches')return I18n.t('Matches: the beats heard follow the saved grid ({offset} ms, {bpm} BPM).',{offset:(row.offset_ms<0?'−':'+')+ms(row.offset_ms),bpm:I18n.number(row.heard_bpm)});
  if(row.result==='offset')return I18n.t(row.offset_ms>0?'Offset: the saved grid is {offset} ms later than the beats heard.':'Offset: the saved grid is {offset} ms earlier than the beats heard.',{offset:ms(row.offset_ms)})+
    (row.mp3_delay?' '+I18n.t('Likely the MP3 start delay, which rekordbox counts and FFmpeg skips.'):'');
  if(row.result==='tempo')return I18n.t('Tempo differs: heard {heard} BPM, the saved grid has {grid} BPM.',{heard:I18n.number(row.heard_bpm),grid:I18n.number(row.grid_bpm)})+
    (row.octave==='double'?' '+I18n.t('The grid has double the tempo heard.'):row.octave==='half'?' '+I18n.t('The grid has half the tempo heard.'):'');
  if(row.result==='different')return I18n.t('Looks like different audio: the beats heard do not line up with the saved grid.');
  return I18n.t('Could not check: {reason}',{reason:Object.hasOwn(labGridReasons,row.reason)?I18n.t(labGridReasons[row.reason]):String(row.reason||'')});
}
function labFindingDetail(row) {
  if(String(row.section||'').startsWith('grid_') && row.result)return labGridDetail(row);
  if(row.section==='usb_catalog_folder'){
    const names=Object.entries(row.catalog_filenames).map(([name,count])=>count>1?name+' × '+num(count):name);
    return I18n.t(row.detail)+' '+names.join(', ');
  }
  if(row.section==='recordbox_stems_pair'){
    const sizes=I18n.t('Speed {speed} · Sound quality {quality} · Total {total}',{
      speed:bytes(row.speed_bytes),quality:bytes(row.quality_bytes),total:bytes(row.bytes)
    });
    if(row.matching_frame_counts===false){
      return sizes+' · '+I18n.t('Frame counts differ (Speed {speed}, Sound quality {quality}).',{
        speed:row.speed_frames,quality:row.quality_frames
      });
    }
    return sizes;
  }
  if(row.validation==='recognized' && (row.recordbox_variant==='speed' || row.recordbox_variant==='quality')){
    const detail=I18n.t('Filename indicates {variant} ({model}).',{
      variant:row.recordbox_variant==='speed'?I18n.t('Speed'):I18n.t('Sound quality'),model:row.recordbox_model
    });
    return row.recordbox_pair_ambiguous?detail+' '+I18n.t('Multiple files name the same model in this folder.'):detail;
  }
  return row.detail;
}

function labPhraseSections(row, rowIndex) {
  if(row.validation !== 'recognized')return '';
  return (row.phrase_structure_evidence || []).map((section,index)=>{
    if(section.validation !== 'recognized' || !Array.isArray(section.phrase_rows))return '';
    return '<details data-phrase-row="'+rowIndex+'" data-phrase-section="'+index+'"><summary>'+
      esc(I18n.t('Phrase entries'))+' · '+num(section.phrase_rows.length)+' / '+num(section.entries)+'</summary></details>';
  }).join('');
}

function labPhraseTable(section) {
  const warning=section.starts_in_order_and_range===false
    ? '<p>'+esc(I18n.t('Check phrase order against the source grid.'))+'</p>' : '';
  const rows=section.phrase_rows.map(row=>{
    const verse=/^Verse ([1-6])$/.exec(row.kind_label);
    const label=verse ? I18n.t('Verse {number}',{number:num(Number(verse[1]))}) : I18n.t(row.kind_label || 'Unknown');
    return '<tr><td>'+num(row.index)+'</td><td>'+num(row.start_beat)+'</td><td>'+
      esc(label)+' ('+num(row.kind)+')</td><td><code>'+
      esc(row.extra_words.map(word=>word.toString(16).padStart(4,'0')).join(' '))+'</code></td></tr>';
  });
  return '<p><code>PSSI[28] = '+num(section.header_byte_28)+' · PSSI[29] = '+num(section.header_byte_29)+'</code></p>'+warning+
    '<div class="lab-table"><table><thead><tr><th>#</th><th>'+esc(I18n.t('Start beat (source grid)'))+'</th><th>'+
    esc(I18n.t('Phrase type'))+'</th><th>'+esc(I18n.t('Raw words (hex)'))+'</th></tr></thead><tbody>'+rows.join('')+'</tbody></table></div>';
}

function labRecordboxSummary(saved) {
  return '<div class="stems-summary" id="lab-recordbox-stems"><h3>'+esc(I18n.t('Recordbox saved STEMS'))+'</h3>'+
    labSummary({'Speed files':num(saved.speed_files),'Sound quality files':num(saved.quality_files),
      'Files with unknown variant':num(saved.unidentified_files),'Keys with both variants':num(saved.paired_keys),
      'Total size of recognized files':bytes(saved.recognized_bytes),
      ...(saved.ambiguous_keys?{'Ambiguous keys':num(saved.ambiguous_keys)}:{}),
      ...(saved.unconfirmed_pairs?{'Unconfirmed pairs (partial ZIP scan)':num(saved.unconfirmed_pairs)}:{})})+
    '<p>'+esc(I18n.t('Variants are identified by filename. Pairs share a cache key and folder.'))+'</p></div>';
}

function labRecordboxSourceSummary(matches) {
  return '<div class="stems-summary" id="lab-recordbox-source-matches"><h3>'+esc(I18n.t('Recordbox source matches'))+'</h3>'+
    labSummary({'Source paths checked':num(matches.source_paths_checked),
      'Source paths unavailable':num(matches.source_paths_unavailable),'Matched cache files':num(matches.matched_cache_files),
      'Ambiguous cache files':num(matches.ambiguous_cache_files),'Source check complete':matches.source_check_complete})+
    matches.source_folders.filter(folder=>!folder.available).map(folder=>
      '<p class="subtle recordbox-source-match">'+esc(I18n.t('Unavailable'))+' · <code>'+esc(folder.path)+'</code></p>').join('')+
    '</div>';
}

function labRecordboxSourceMatch(row) {
  const timelines={legacy:'Legacy MP3 timeline',rekordbox:'Rekordbox MP3 timeline',standard:'Standard timeline'};
  const timeline=timelines[row.recordbox_source_timeline];
  if(!timeline || !row.recordbox_source_path)return '';
  const title=[row.recordbox_source_title,row.recordbox_source_artist].filter(Boolean).join(' · ') || row.recordbox_source_path;
  return '<div class="subtle recordbox-source-match">'+esc(I18n.t('Source metadata match: {title} ({timeline})',{
    title,timeline:I18n.t(timeline)
  }))+'</div>';
}

// Time-budget warnings have translations. Other warnings, such as file system errors, are shown as the server wrote them.
function labScopeWarning(warning) {
  const known={
    'Time budget reached before every provider cache file and manifest entry was checked; results are partial. Choose narrower paths.':
      ()=>I18n.t('Time budget reached before every provider cache file and manifest entry was checked; results are partial. Choose narrower paths.'),
    'Time budget reached before every selected source file was checked; results are partial. Choose narrower paths.':
      ()=>I18n.t('Time budget reached before every selected source file was checked; results are partial. Choose narrower paths.')};
  return Object.hasOwn(known,warning)?known[warning]():warning;
}

// Findings kept per list: offered choices with their measured cost; a choice applies to new reports.
function labLimitRender() {
  const choices=labInfo?.report_row_limits||[],current=labInfo?.report_row_limit;
  if(!choices.length)return;
  $('#lab-report-limit-summary').textContent=I18n.t('Findings kept per list: {count}',{count:num(current)});
  const box=$('#lab-report-limit-choices'),focused=box.contains(document.activeElement)?document.activeElement.value:null;
  box.innerHTML=choices.map(c=>'<label class="lab-limit-choice"><input type="radio" name="lab-report-limit" value="'+esc(c.limit)+'"'+(c.limit===current?' checked':'')+'><span><b>'+
    esc(I18n.t('{count} findings',{count:num(c.limit)}))+'</b>'+(c.default?' <span class="lab-limit-default">'+esc(I18n.t('Default'))+'</span>':'')+'<br><span class="subtle">'+
    esc(I18n.t('Each list that reaches this limit takes {low} to {high} on disk, {memoryLow} to {memoryHigh} of memory while the check runs, and about {save} s to save. Sorting or searching that many findings takes about {view} s.',
      {low:bytes(c.disk_bytes[0]),high:bytes(c.disk_bytes[1]),memoryLow:bytes(c.memory_bytes[0]),memoryHigh:bytes(c.memory_bytes[1]),
        save:num(c.save_seconds),view:num(c.view_seconds)}))+'</span></span></label>').join('');
  $('#lab-report-limit-scope').textContent=I18n.t('The limit applies to each list a check keeps: Native source insights, STEMS eligibility and provider cache evidence. Checks of folders and ZIPs also keep findings for the files and folders they inspect and for missing analysis folders, whatever the limit; they read at most {files} files.',{files:num(labInfo.inventory_file_limit)});
  if(focused)box.querySelector('input[value="'+CSS.escape(focused)+'"]')?.focus();
}
// The lists of a report that counted more findings than they kept. A source-insights report is one such list
// (name ''); a STEMS or Formats report has two, beside rows that no limit caps. A summary saved before 1.3.19
// gives no row_limit: a list that stopped then kept exactly its limit.
const labLimitedLists={provider:()=>I18n.t('Provider cache evidence'),eligibility:()=>I18n.t('STEMS eligibility')};
// Before 1.3.19 the provider list kept at most 10,000 findings and recorded neither that limit nor how many findings
// there were. Its chunk-set counters went on past the limit, so they give a lower bound of what it did not keep.
const labEarlierProviderLimit=10000;
function labEarlierProvider(part,sections) {
  if(!part || typeof part.retained_findings==='number' || part.findings_complete!==false)return null;
  const count=section=>sections.find(row=>row.section===section)?.count||0;
  const chunks=count('stems_cache_chunk'),kept=chunks+count('stems_preparation');
  const sets=['present','incomplete','unknown'].reduce((sum,state)=>sum+(Number(part['chunk_sets_'+state])||0),0);
  // Fewer findings kept than the limit, with every chunk set kept: the time budget stopped the list, not the limit.
  if(sets<=chunks && kept<labEarlierProviderLimit)return null;
  return {name:'provider',kept,limit:labEarlierProviderLimit,omitted:Math.max(sets-chunks,1),lowerBound:true};
}
function labOmitted(summary,sections) {
  const lists=[];
  for(const [name,part] of [['',summary],['provider',summary?.format_inspection?.provider_cache],['eligibility',summary?.stems_eligibility]]){
    const earlier=name==='provider'?labEarlierProvider(part,sections):null;
    if(earlier){lists.push(earlier);continue;}
    if(!part || typeof part.retained_findings!=='number')continue;
    const total=typeof part.findings==='number'?part.findings:part.tracks;
    if(typeof total!=='number' || total<=part.retained_findings)continue;
    lists.push({name,total,kept:part.retained_findings,omitted:total-part.retained_findings,
      limit:typeof part.row_limit==='number'?part.row_limit:part.retained_findings});
  }
  return lists;
}
// What the report kept comes from its stored rows, so rows that no limit caps are counted too.
function labOmittedNotice(lists,sections) {
  const kept=num(sections.reduce((sum,row)=>sum+row.count,0));
  if(lists.length===1 && !lists[0].name)return '<p>'+esc(I18n.t('This report kept {kept} findings and did not keep {count} more.',{kept,count:num(lists[0].omitted)}))+'</p>';
  const heading=lists.some(list=>list.lowerBound)?I18n.t('This report kept {kept} findings. Some lists stopped at their limit:',{kept}):
    I18n.t('This report kept {kept} findings. Some lists stopped at their limit and counted the rest:',{kept});
  return '<p>'+esc(heading)+'</p><ul>'+lists.filter(list=>labLimitedLists[list.name]).map(list=>{
    const values={list:labLimitedLists[list.name](),kept:num(list.kept),total:num(list.total),count:num(list.omitted),limit:num(list.limit)};
    return '<li>'+esc(list.lowerBound?I18n.t('{list}: {kept} kept, at least {count} not kept (limit {limit}).',values):
      I18n.t('{list}: {kept} of {total} kept, {count} not kept (limit {limit}).',values))+'</li>';
  }).join('')+'</ul>';
}
async function labLoadReport() {
  const id=$('#lab-report-select').value;if(!id){labClearReport();return;}
  const revision=++labReportRevision;
  const section=$('#lab-report-section').value,q=$('#lab-report-search').value,filters=labReportFilters(),{severity,validation}=filters;
  const report=await api('/api/lab/reports/'+encodeURIComponent(id)+'?'+new URLSearchParams({offset:labReportOffset,section,q,...filters,...CollectionSort.args('lab-report')}));
  if(revision!==labReportRevision || id!==$('#lab-report-select').value)return;
  labReport=report;
  $('#lab-report-summary').innerHTML=labSummary(labReport.summary);
  const summary=labReport.summary;
  if(summary.scopes){
    const locations=summary.scopes.map(row=>'<p class="subtle">'+esc(row.kind)+' · <code>'+esc(row.path)+'</code></p>').join('');
    const formats=summary.analysis_extensions.map(row=>'<tr><td>'+esc(row.extension)+'</td><td>'+num(row.files)+
      '</td><td data-sort-value="'+esc(row.bytes)+'">'+esc(bytes(row.bytes))+'</td></tr>').join('');
    $('#lab-report-summary').insertAdjacentHTML('beforeend','<h4>'+esc(I18n.t('Inspected locations'))+'</h4>'+locations+
      '<div class="lab-table"><table><thead><tr><th>'+esc(I18n.t('Analysis extension'))+'</th><th>'+esc(I18n.t('Files'))+
      '</th><th data-sort-type="number">'+esc(I18n.t('Logical size'))+'</th></tr></thead><tbody>'+formats+'</tbody></table></div>');
  }
  if(summary.stems)$('#lab-report-summary').insertAdjacentHTML('beforeend',("<div class=\"stems-summary\"><h3>"+esc(I18n.t("STEMS evidence"))+"</h3><p>")+esc(summary.stems.preparation_status)+'</p>'+labSummary({prepared_tracks:summary.stems.prepared_tracks,related_candidate_files:summary.stems.related_candidate_files,rbsc_drum_capture_files:summary.stems.rbsc_drum_capture_files})+("<p>"+esc(I18n.t("Related candidate file size:"))+" ")+esc(bytes(summary.stems.related_candidate_bytes))+'. '+esc(summary.stems.note)+'</p></div>');
  if(summary.format_inspection)$('#lab-report-summary').insertAdjacentHTML('beforeend','<div class="stems-summary"><h3>'+esc(I18n.t('Format inspection'))+'</h3>'+labSummary(summary.format_inspection)+'</div>');
  const saved=summary.format_inspection?.recordbox_saved_stems;
  if(saved && (saved.recognized_bytes || saved.ambiguous_keys || saved.unconfirmed_pairs)){
    $('#lab-report-summary').insertAdjacentHTML('beforeend',labRecordboxSummary(saved));
  }
  const matches=summary.format_inspection?.recordbox_source_matches;
  if(matches)$('#lab-report-summary').insertAdjacentHTML('beforeend',labRecordboxSourceSummary(matches));
  if(summary.format_inspection?.provider_cache)$('#lab-report-summary').insertAdjacentHTML('beforeend','<div class="stems-summary"><h3>'+esc(I18n.t('Provider cache evidence'))+'</h3>'+labSummary(summary.format_inspection.provider_cache)+'</div>');
  if(summary.stems_eligibility)$('#lab-report-summary').insertAdjacentHTML('beforeend','<div class="stems-summary"><h3>'+esc(I18n.t('STEMS session evidence'))+'</h3>'+labSummary(summary.stems_eligibility)+'<p>'+esc(I18n.t('Session settings are declared; cache consistency does not establish native preparation.'))+'</p><details><summary>'+esc(I18n.t('Show evidence'))+'</summary><pre>'+esc(JSON.stringify(summary.stems_eligibility.profile,null,2))+'</pre></details></div>');
  if(summary.scope_warnings?.length)$('#lab-report-summary').insertAdjacentHTML('beforeend',summary.scope_warnings.map(w=>'<p class="subtle">'+esc(labScopeWarning(w))+'</p>').join(''));
  const omitted=labOmitted(summary,labReport.sections);
  if(omitted.length)$('#lab-report-summary').insertAdjacentHTML('beforeend','<div class="callout lab-limit-notice"><div>'+labOmittedNotice(omitted,labReport.sections)+
    '</div><button class="button secondary" type="button" data-lab-limit-open>'+esc(I18n.t('Raise the limit for new reports'))+'</button></div>');
  $('#lab-report-section').innerHTML=("<option value=\"\">"+esc(I18n.t("All findings"))+"</option>")+labReport.sections.map(r=>'<option value="'+esc(r.section)+'">'+esc(labFindingName(r.section))+' · '+num(r.count)+'</option>').join('');$('#lab-report-section').value=section;
  $('#lab-report-validation').innerHTML='<option value="">'+esc(I18n.t('All validation states'))+'</option>'+(labReport.validations || []).map(r=>'<option value="'+esc(r.validation)+'">'+esc(I18n.t(({recognized:'Recognized',corrupt:'Corrupt',unsupported:'Unsupported',not_checked:'Not checked'})[r.validation] || r.validation))+' · '+num(r.count)+'</option>').join('');$('#lab-report-validation').value=validation;
  for(const field of labStemsFields){const el=$('#lab-report-'+field);el.innerHTML='<option value="">'+esc(I18n.t(labStemsAll[field]))+'</option>'+(labReport.filter_facets?.[field]||[]).map(row=>'<option value="'+esc(row.value)+'">'+esc(I18n.t(labStemsLabels[field][row.value]||row.value))+' · '+num(row.count)+'</option>').join('');el.value=filters[field];}
  $('#lab-report-download').hidden=false;$('#lab-report-delete').hidden=false;$('#lab-report-download').href='/api/lab/reports/'+encodeURIComponent(id)+'/download?'+new URLSearchParams({section,q,...filters,...CollectionSort.args('lab-report')});
  $('#lab-report-rows').innerHTML=("<table><thead><tr><th>"+esc(I18n.t("Finding"))+"</th><th>"+esc(I18n.t("Track / group"))+"</th><th>"+esc(I18n.t("Evidence"))+"</th></tr></thead><tbody>")+labReport.rows.map((r,i)=>'<tr><td>'+esc(labFindingName(r.section))+'</td><td>'+((labReport.sources?.length===1&&r.track_id)?(String(labReport.sources[0]).startsWith('session:')?TrackPlayback.button('',r.track_id,labReport.sources[0].slice(8)):TrackPlayback.button(labReport.sources[0],r.track_id)):'')+'<strong>'+esc(r.title || r.playlist || r.name || I18n.t("Group"))+'</strong>'+'<br><span class="subtle">'+esc(r.artist || '')+'</span></td><td>'+esc(labFindingDetail(r))+labRecordboxSourceMatch(r)+labPhraseSections(r,i)+'<details data-lab-evidence="'+i+'"><summary>'+esc(I18n.t("Show evidence"))+'</summary></details>'+(r.section==='variant'?'<button class="button secondary" data-lab-normalize="'+i+("\">"+esc(I18n.t("Stage"))+" "+"")+num(r.track_ids.length)+' as “'+esc(r.canonical)+'”</button>':'')+'</td></tr>').join('')+'</tbody></table>';
  $$('#lab-report-rows [data-phrase-section]').forEach(el=>el.ontoggle=()=>{
    if(el.open && !el.querySelector('table'))el.insertAdjacentHTML('beforeend',
      labPhraseTable(report.rows[Number(el.dataset.phraseRow)].phrase_structure_evidence[Number(el.dataset.phraseSection)]));
  });
  $$('#lab-report-rows [data-lab-evidence]').forEach(el=>el.ontoggle=()=>{
    if(!el.open || el.querySelector('pre'))return;
    const pre=document.createElement('pre');pre.textContent=JSON.stringify(report.rows[Number(el.dataset.labEvidence)],null,2);el.append(pre);
  });
  CollectionSort.bind('#lab-report-rows','lab-report',['section',['title','artist'],'detail'],labReport.rows,async()=>{labReportOffset=0;await labLoadReport();});
  $('#lab-report-count').textContent=I18n.t('{count} findings',{count:num(labReport.total)})+' · '+num(labReport.total?labReportOffset+1:0)+'–'+num(Math.min(labReportOffset+50,labReport.total));
  $('#lab-report-prev').disabled=labReportOffset===0;$('#lab-report-next').disabled=labReportOffset+50>=labReport.total;
  $$('[data-lab-normalize]').forEach(b=>b.onclick=wrap(async()=>{
    const r=labReport.rows[Number(b.dataset.labNormalize)];
    if(labReport.sources[0]!==labSnapshot())throw new Error(I18n.t("Select the snapshot used by this report before staging normalization"));
    const result=await labPost('normalize',{snapshot:labSnapshot(),track_ids:r.track_ids,field:r.field,value:r.canonical,edit_revision:labReport.summary.edit_revision});
    labReport.summary.edit_revision=result.edit_revision;
    await labLoadTracks();notify(num(result.count)+" "+I18n.t("field overrides staged; reset individual fields in Metadata editor"));
  }));
}
$('#lab-report-select').onchange=wrap(async()=>{labReportOffset=0;for(const id of ['section',...labReportFilterFields])$('#lab-report-'+id).value='';await labLoadReport();});
for(const id of ['#lab-report-section',...labReportFilterFields.map(field=>'#lab-report-'+field),'#lab-report-find'])$(id)[id.endsWith('find')?'onclick':'onchange']=wrap(async()=>{labReportOffset=0;await labLoadReport();});
$('#lab-report-summary').addEventListener('click',event=>{
  if(!event.target.closest('[data-lab-limit-open]'))return;
  const details=$('#lab-report-limit');details.open=true;
  const choice=$('#lab-report-limit-choices input:checked')||$('#lab-report-limit-choices input');
  details.scrollIntoView({block:'nearest'});choice?.focus();
});
$('#lab-report-limit-choices').addEventListener('change',wrap(async event=>{
  const input=event.target;if(input.name!=='lab-report-limit')return;
  const box=$('#lab-report-limit-choices'),previous=labInfo.report_row_limit;
  box.setAttribute('aria-busy','true');
  try{labInfo.report_row_limit=(await labPost('report-limit',{limit:Number(input.value)})).report_row_limit;}
  catch(error){const back=box.querySelector('input[value="'+previous+'"]');if(back)back.checked=true;throw error;}
  finally{box.removeAttribute('aria-busy');}
  $('#lab-report-limit-summary').textContent=I18n.t('Findings kept per list: {count}',{count:num(labInfo.report_row_limit)});
  $('#lab-report-status').textContent=I18n.t('New reports keep up to {count} findings in each list.',{count:num(labInfo.report_row_limit)});
}));
window.addEventListener('workbench-language',()=>{$('#lab-report-status').textContent='';if(labInfo)labLimitRender();});
function labClearReport() {
  labReport=null;labReportRevision++;
  $('#lab-report-summary').replaceChildren();$('#lab-report-count').textContent='';
  $('#lab-report-rows').innerHTML='<p class="subtle">'+esc(I18n.t('Run a check to see evidence and individual review items.'))+'</p>';
  $('#lab-report-download').hidden=true;$('#lab-report-delete').hidden=true;
}
// Deleting one saved report: a preview names it and its size, a confirmation deletes only that report.
let labDeletePreview=null,labDeleteConfirmed=false;
function labDeleteMessage(r) {
  const size=bytes(r.freed_bytes);
  if(r.reason==='compacted')return I18n.t('Report deleted. The database file went from {before} to {after}.',{before:bytes(r.file_bytes_before),after:bytes(r.file_bytes_after)});
  if(r.reason==='reading')return I18n.t('Report deleted. The database file shrinks when the download that is still open ends.');
  if(r.reason==='no_room')return I18n.t('Report deleted. {size} stays free inside the database file for new reports. The disk did not have the {needed} that shrinking the file needs.',{size,needed:bytes(r.needed_bytes)});
  if(r.reason==='busy')return I18n.t('Report deleted. {size} stays free inside the database file for new reports. The file is not shrunk while MusicBrainz lookups run.',{size});
  if(r.reason==='stopped')return I18n.t('Report deleted. {size} stays free inside the database file for new reports. Shrinking the file was stopped.',{size});
  return I18n.t('Report deleted. {size} stays free inside the database file for new reports. The file could not be shrunk.',{size});
}
// Saved work that uses a report: journeys by their name in the page's language, cleaned snapshots by their label.
function labDeleteUsers(used) {
  const list=names=>{
    const unique=[...new Set(names)];
    try{return new Intl.ListFormat(I18n.language,{type:'conjunction'}).format(unique);}catch{return unique.join(', ');}
  };
  const journeys=used.filter(user=>'journey' in user).map(user=>I18n.t(user.title));
  const snapshots=used.filter(user=>'snapshot' in user).map(user=>user.snapshot);
  return [journeys.length?I18n.t('Used by these journeys: {names}',{names:list(journeys)}):'',
    snapshots.length?I18n.t('Used by these cleaned snapshots: {names}',{names:list(snapshots)}):''].filter(Boolean);
}
$('#lab-report-delete').onclick=wrap(async()=>{
  const id=$('#lab-report-select').value;if(!id)return;
  const preview=labDeletePreview=await labPost('reports/'+encodeURIComponent(id)+'/delete-preview',{});
  // The kind and the time are isolated, so a right-to-left page shows each in its own direction.
  const isolate=text=>Object.assign(document.createElement('bdi'),{textContent:text});
  $('#lab-delete-name').replaceChildren(isolate(preview.kind),' · ',isolate(new Date(preview.created).toLocaleString(I18n.language)));
  $('#lab-delete-size').textContent=I18n.t('{count} findings · about {size}',{count:num(preview.rows),size:bytes(preview.bytes)});
  $('#lab-delete-space').textContent=preview.room
    ?I18n.t('The database file ({file}) then shrinks by about {size}. This needs {needed} of free disk space for a moment.',{file:bytes(preview.file_bytes),size:bytes(preview.bytes),needed:bytes(preview.needed_bytes)})
    :I18n.t('The disk has less than the {needed} of free space that shrinking the database file needs. The space stays free inside the file ({file}), and new reports reuse it.',{needed:bytes(preview.needed_bytes),file:bytes(preview.file_bytes)});
  const blocked=$('#lab-delete-blocked');blocked.hidden=!preview.blocked;
  blocked.textContent=preview.blocked?[I18n.error(preview.blocked),...labDeleteUsers(preview.used_by)].join(' '):'';
  // The description read with the dialog: the report, what is deleted, the disk space and, if any, why it cannot go.
  $('#lab-delete-dialog').setAttribute('aria-describedby','lab-delete-report lab-delete-scope lab-delete-space'+(preview.blocked?' lab-delete-blocked':''));
  $('#lab-delete-confirm').disabled=Boolean(preview.blocked);
  labDeleteConfirmed=false;$('#lab-delete-dialog').showModal();$('#lab-delete-cancel').focus();
});
$('#lab-delete-cancel').onclick=()=>$('#lab-delete-dialog').close();
$('#lab-delete-dialog').addEventListener('close',()=>{if(!labDeleteConfirmed)$('#lab-report-delete').focus();});
$('#lab-delete-form').addEventListener('submit',wrap(async event=>{
  event.preventDefault();
  const preview=labDeletePreview;if(!preview || preview.blocked)return;
  labDeleteConfirmed=true;$('#lab-delete-dialog').close();
  // Focus waits on the button that opened the dialog, and returns there when an error is dismissed.
  const opener=$('#lab-report-delete');opener.focus();
  const select=$('#lab-report-select'),index=[...select.options].map(o=>o.value).filter(Boolean).indexOf(preview.id);
  $('#lab-report-status').textContent='';
  try{
    const job=await labPost('reports/'+encodeURIComponent(preview.id)+'/delete',{token:preview.token,confirmed:true});
    const result=await poll(job.job);
    await loadLab();
    // The report that took its place in the list, or the one before it when the last one was deleted.
    const left=[...select.options].map(o=>o.value).filter(Boolean);
    select.value=left[Math.min(Math.max(index,0),left.length-1)]||'';
    labReportOffset=0;for(const id of ['section',...labReportFilterFields])$('#lab-report-'+id).value='';
    await labLoadReport();
    $('#lab-report-status').textContent=labDeleteMessage(result);
    select.focus();
  }catch(error){
    notify(error,error?.name!=='OperationCancelled',opener.getClientRects().length?opener:select);
  }
}));
$('#lab-report-prev').onclick=wrap(async()=>{labReportOffset=Math.max(0,labReportOffset-50);await labLoadReport();});
$('#lab-report-next').onclick=wrap(async()=>{labReportOffset+=50;await labLoadReport();});

async function labLoadTracks() {
  const revision=++labTracksRevision,snapshot=labSnapshot();if(!snapshot)return;
  const r=await api('/api/lab/tracks?'+new URLSearchParams({snapshot,offset:labTrackOffset,q:$('#lab-track-search').value,...CollectionSort.args('lab-tracks')}));
  if(revision!==labTracksRevision || snapshot!==labSnapshot())return;
  labTrackRows=r.rows;labUnlocked=r.unlocked;$('#lab-unlock').checked=labUnlocked;
  $('#lab-edit-state').textContent=(labUnlocked?I18n.t("Staging unlocked"):I18n.t("Read-only"))+' · '+num(r.override_fields)+" "+I18n.t("field overrides in this scope. Source database and audio tags stay unchanged.");
  $('#lab-tracks').innerHTML=("<table><thead><tr><th>"+esc(I18n.t("Track"))+"</th><th>"+esc(I18n.t("Artist"))+"</th><th>"+esc(I18n.t("Year / stars / genre"))+"</th><th></th></tr></thead><tbody>")+r.rows.map((item,i)=>{
    const t={...item.original,...Object.fromEntries(Object.entries(item.overrides).map(([k,v])=>[k,v.value]))};
    return '<tr><td><div class="track-cell-line">'+TrackPlayback.button(snapshot,t.id)+
      '<strong class="track-cell-title" dir="auto">'+esc(t.title)+'</strong></div><div class="track-cell-meta">'+
      catalogTrackIdentifier(item.catalog_ids)+'</div></td><td><bdi>'+esc(t.artist)+'</bdi></td><td><div class="track-metadata-values"><bdi>'+
      esc(t.year || '—')+'</bdi>'+InlineRating.render(t.id,t.rating,snapshot)+'<bdi>'+esc(t.genre || I18n.t("Unknown"))+
      '</bdi></div></td><td><button class="button secondary" data-lab-edit="'+i+'">'+esc(I18n.t("Inspect / edit"))+
      (Object.keys(item.overrides).length?" "+I18n.t("· staged"):'')+'</button></td></tr>';
  }).join('')+'</tbody></table>';
  CollectionSort.bind('#lab-tracks','lab-tracks',['title','artist',['year','rating','genre','album'],null,'file_status'],r.rows,async()=>{labTrackOffset=0;await labLoadTracks();});
  $('#lab-tracks-count').textContent=trackCount(r.total)+' · '+num(labTrackOffset+1)+'–'+num(Math.min(labTrackOffset+30,r.total));$('#lab-tracks-prev').disabled=!labTrackOffset;$('#lab-tracks-next').disabled=labTrackOffset+30>=r.total;
  $$('[data-lab-edit]').forEach(b=>b.onclick=wrap(()=>openTrackDetails(labSnapshot(),labTrackRows[Number(b.dataset.labEdit)].original.id)));
  if(labEdited){const updated=r.rows.find(t=>t.original.id===labEdited.original.id);if(updated)labEdit(updated);else $('#lab-edit-save').disabled=!labUnlocked;}
}
function labEdit(item) {
  labEdited=item;$('#lab-edit-form').hidden=false;
  $('#lab-edit-title').innerHTML='<span class="track-cell-line">'+TrackPlayback.button(labSnapshot(),item.original.id)+
    '<bdi class="track-cell-title">'+esc(item.original.title)+'</bdi></span><span class="track-cell-meta">'+
    catalogTrackIdentifier(item.catalog_ids)+'</span>';
  $('#lab-edit-fields').innerHTML=labInfo.fields.map(field=>{
    const edit=item.overrides[field],value=edit?edit.value:item.original[field];
    return '<label>'+esc(I18n.field(field))+'<input data-lab-field="'+field+'" '+(['rating','year'].includes(field)?'type="number" step="1" '+(field==='rating'?'min="0" max="5"':'min="1000" max="'+(new Date().getFullYear()+1)+'"'):'maxlength="255"')+' value="'+esc(value ?? '')+'" '+(!labUnlocked?'disabled':'')+("><small class=\"subtle\">"+esc(I18n.t("Captured:"))+" ")+esc(item.original[field] ?? I18n.t("Unknown"))+'</small>'+(edit?'<button class="text-button" type="button" data-lab-reset="'+field+'" '+(!labUnlocked?'disabled':'')+(">"+esc(I18n.t("Reset override"))+"</button>"):'')+'</label>';
  }).join('');$('#lab-edit-save').disabled=!labUnlocked;
  $$('[data-lab-reset]').forEach(b=>b.onclick=wrap(async()=>{await api('/api/lab/overrides',{method:'DELETE',body:JSON.stringify({snapshot:labSnapshot(),track_id:item.original.id,field:b.dataset.labReset,edit_revision:item.edit_revision})});await labLoadTracks();}));
}
$('#lab-unlock').onchange=wrap(async()=>{try{await labPost('unlock',{snapshot:labSnapshot(),unlocked:$('#lab-unlock').checked});}finally{await labLoadTracks();}});
$('#lab-edit-form').onsubmit=wrap(async e=>{
  e.preventDefault();if(!labEdited)return;let count=0;
  for(const input of $$('[data-lab-field]')){
    const field=input.dataset.labField,previous=labEdited.overrides[field]?.value ?? labEdited.original[field];
    if(String(previous ?? '')===input.value)continue;
    const result=await labPost('overrides',{snapshot:labSnapshot(),track_id:labEdited.original.id,field,value:input.value,edit_revision:labEdited.edit_revision});
    labEdited.edit_revision=result.edit_revision;labEdited.overrides=result.overrides;count++;
  }
  await labLoadTracks();notify(num(count)+" "+I18n.t("field changes staged locally"));
});
$('#lab-track-find').onclick=wrap(async()=>{labTrackOffset=0;await labLoadTracks();});
$('#lab-tracks-prev').onclick=wrap(async()=>{labTrackOffset=Math.max(0,labTrackOffset-30);await labLoadTracks();});
$('#lab-tracks-next').onclick=wrap(async()=>{labTrackOffset+=30;await labLoadTracks();});
$('#lab-html').onclick=wrap(async()=>{
  const r=await labPost('offline-export',{snapshot:labSnapshot(),working:$('#lab-html-working').checked});const result=await poll(r.job);
  $('#lab-html-result').innerHTML=("<p>"+esc(I18n.t("Offline explorer saved."))+" "+"<a class=\"button secondary\" href=\"/api/quick-export/")+esc(result.id)+'/html">HTML ↓</a> <a class="button secondary" href="/api/quick-export/'+esc(result.id)+("/zip\">"+esc(I18n.t("Minisite ZIP ↓"))+"</a></p>");
});

function labPilotButtons() {
  const sourceBusy=musicBrainzSourceBusy(),reading=Boolean(labPilotResultRead);
  const changingBatch=reading || labPilotPreviewBusy;
  const preview=$('#lab-pilot-preview'),results=$('#lab-pilot-results');
  preview.disabled=sourceBusy || labPilotPreviewBusy || !musicBrainzReady() || !musicBrainzHasTarget();
  $('#lab-pilot-refresh-local').disabled=preview.disabled || $('#lab-pilot-include-unavailable').checked;
  preview.setAttribute('aria-busy',String(labPilotPreviewBusy));
  musicBrainzIndicator(preview,'musicbrainz-preview-reading',labPilotPreviewBusy,'Working');
  $('#lab-pilot-start').disabled=sourceBusy || changingBatch || labPilotStartBusy || !musicBrainzReady() || !labBatch || labPilotPreviewDirty || labPilotSnapshot!==musicBrainzSnapshot() || ['running','queued','complete'].includes(labPilotStatus) || !$('#lab-pilot-enabled').checked || !$('#lab-pilot-consent').checked;
  $('#lab-pilot-cancel').disabled=labPilotCancelBusy || !['running','queued'].includes(labPilotStatus);
  $('#lab-pilot-prev').disabled=reading || !labBatch || !labPilotOffset;
  $('#lab-pilot-next').disabled=reading || !labBatch || labPilotOffset+50>=labPilotResultTotal;
  $('#lab-pilot-batches').disabled=changingBatch;
  for(const button of $('#lab-pilot-queue').querySelectorAll('[data-pilot-batch]'))button.disabled=changingBatch;
  results.inert=reading;
  results.setAttribute('aria-busy',String(reading));
  musicBrainzIndicator(results,'musicbrainz-results-reading',reading);
}
$('#lab-pilot-consent').onchange=labPilotButtons;
$('#lab-pilot-enabled').onchange=wrap(async()=>{
  const checkbox=$('#lab-pilot-enabled'),requested=checkbox.checked;
  if(checkbox.disabled)return;
  musicBrainzFeatureWrite=true;musicBrainzSourceButtons();
  try{
    const r=await labPost('features',{musicbrainz_enabled:requested});
    checkbox.checked=r.musicbrainz_enabled;
    if(musicBrainzInfo)musicBrainzInfo.musicbrainz_enabled=r.musicbrainz_enabled;
  }catch(error){checkbox.checked=!requested;throw error;}
  finally{musicBrainzFeatureWrite=false;musicBrainzSourceButtons();}
});
const labPilotSelection=()=>({snapshot:musicBrainzSnapshot(),
  top_genres:$('#lab-pilot-top').value,seed:$('#lab-pilot-seed').value,
  speed:$('#lab-pilot-speed').value,sample_size:$('#lab-pilot-size').value,
  target:$('#lab-pilot-target').value,target_value:$('#lab-pilot-target-value').value,
  include_unavailable:$('#lab-pilot-include-unavailable').checked,
  refresh_local:!$('#lab-pilot-include-unavailable').checked && $('#lab-pilot-refresh-local').checked});
$('#lab-pilot-preview').onclick=wrap(async()=>{
  if($('#lab-pilot-preview').disabled)return;
  const requested=labPilotSelection(),signature=JSON.stringify(requested),previousBatch=labBatch;
  labPilotPreviewBusy=true;labPilotButtons();
  try{
    const preview=await labPost('musicbrainz/preview',requested);
    const r=preview.job?await musicBrainzPoll(preview.job,'musicbrainz-preview-reading'):preview;
    if(previousBatch!==labBatch)return;
    labBatch=r.id;labPilotOffset=0;
    // Do not authorize a preview after its sample parameters changed.
    labPilotPreviewDirty=JSON.stringify(labPilotSelection())!==signature;
    preferences.set('workbench-lab-batch',labBatch);$('#lab-pilot-consent').checked=false;
    await labLoadPilot();
  }finally{labPilotPreviewBusy=false;labPilotButtons();}
});
function clearLabPilotDisplay(){
  labPilotSnapshot=null;labPilotStatus=null;labPilotResultTotal=0;labPilotResultSignature='';labPilotPaintedBatch=null;
  for(const id of ['musicbrainz-availability-summary','musicbrainz-batch-source','lab-pilot-progress','lab-pilot-summary','lab-pilot-results','lab-pilot-count'])$('#'+id).replaceChildren();
}
function clearLabPilotResult(){
  labPilotRevision++;labBatch=null;labPilotOffset=0;labPilotPreviewDirty=false;
  preferences.remove('workbench-lab-batch');
  $('#lab-pilot-batches').value='';$('#lab-pilot-consent').checked=false;
  clearLabPilotDisplay();labPilotButtons();
}
async function labLoadPilot(feedback=true,signal) {
  if(!labBatch || (!feedback && (labPilotResultRead || $('#lab-pilot-results').contains(document.activeElement))))return;
  const revision=++labPilotRevision,batch=labBatch;
  const args=new URLSearchParams({offset:labPilotOffset,sort:labPilotSort,direction:labPilotDirection});
  if(feedback){
    labPilotResultRead=revision;
    // Preserve rows for a page/sort read, but never expose the old batch
    // as a failed read of a different selected batch.
    if(labPilotPaintedBatch!==batch)clearLabPilotDisplay();
    labPilotButtons();
  }
  try{
    return await readLabPilot(batch,revision,args,feedback,signal);
  }finally{
    if(feedback && labPilotResultRead===revision){labPilotResultRead=0;labPilotButtons();}
  }
}
async function readLabPilot(batch,revision,args,feedback,signal){
  let r;
  try{
    r=await api('/api/lab/musicbrainz/'+encodeURIComponent(batch)+'?'+args,{feedback,signal});
  }catch(error){
    if(Activity.responseStatus(error)!==404)throw error;
    if(revision===labPilotRevision && batch===labBatch)clearLabPilotResult();
    return;
  }
  if(revision!==labPilotRevision || batch!==labBatch)return;
  const signature=JSON.stringify([batch,args.toString(),I18n.language,r]);
  if(!feedback && (signature===labPilotResultSignature || $('#lab-pilot-results').contains(document.activeElement)))return r;
  labPilotResultSignature=signature;labPilotPaintedBatch=batch;
  labPilotSnapshot=r.snapshot_id;labPilotStatus=r.status;labPilotResultTotal=r.total;labPilotButtons();
  $('#musicbrainz-availability-summary').textContent=I18n.t(r.summary.playable_only?'Accessible tracks only':'Include tracks with unavailable or unverified audio')+' · '+I18n.t('Excluded unavailable tracks')+': '+num(r.summary.excluded_unplayable||0)+' · '+I18n.t('Skipped unavailable tracks')+': '+num(r.summary.skipped_unplayable||0);
  const batchSource=musicBrainzInfo?.snapshots.find(s=>s.id===r.snapshot_id);
  $('#musicbrainz-batch-source').textContent=I18n.t('Source snapshot')+' · '+(batchSource?.label || r.snapshot_id)+(r.summary.target && r.summary.target!=='balanced'?' · '+I18n.t('Quick enrichment target')+': '+I18n.t(({balanced:'Balanced genres',random:'Random selection',genre:'Genre',album:'Album',year:'Year',playlist:'Playlist',missing_genre:'Missing genre',missing_album:'Missing album',missing_year:'Missing year'})[r.summary.target]||r.summary.target)+(r.summary.target_value?' · '+r.summary.target_value:''):'');
  $('#lab-pilot-progress').textContent=I18n.t(r.status)+' · '+num(r.summary.done)+' / '+I18n.t('{count} tracks',{count:Number(r.total||0)})+' · '+num(r.summary.requests)+' '+I18n.t('requests')+' · '+num(r.summary.cache_hits)+' '+I18n.t('cached')+(r.summary.message?' · '+r.summary.message:'');
  $('#lab-pilot-summary').innerHTML=labSummary(Object.fromEntries(['tracks','done','candidate_matches','rating_available','genre_available','tags_available','year_available','service_errors'].filter(k=>r.summary[k]!=null).map(k=>[k,r.summary[k]])))+'<p class="subtle">'+r.summary.groups.map(g=>esc(g.genre)+': '+num(g.sampled)+(g.requested==null?'':' / '+num(g.requested))).join(' · ')+'</p>';
  const pilotHeader=(fields,label)=>{
    const field=fields.includes(labPilotSort)?labPilotSort:fields[0];
    const order=labPilotSort===field?(labPilotDirection==='asc'?'ascending':'descending'):'none';
    const criterion=labPilotSortChoices.find(([value])=>value===field)[1];
    return '<th scope="col" aria-sort="'+order+'"><button type="button" class="result-sort-button" data-lab-pilot-sort="'+field+'" title="'+esc(I18n.t('Sort all results by')+' '+I18n.t(criterion))+'" aria-label="'+esc(I18n.t('Sort all results by')+' '+I18n.t(criterion))+'">'+esc(I18n.t(label))+'</button></th>';
  };
  const controls='<div class="file-health-controls"><label><span>'+esc(I18n.t('Sort all results by'))+'</span><select id="lab-pilot-sort">'+labPilotSortChoices.map(([field,label])=>'<option value="'+field+'"'+(field===labPilotSort?' selected':'')+'>'+esc(I18n.t(label))+'</option>').join('')+'</select></label><label><span>'+esc(I18n.t('Sort direction'))+'</span><select id="lab-pilot-direction"><option value="asc"'+(labPilotDirection==='asc'?' selected':'')+'>'+esc(I18n.t('Ascending'))+'</option><option value="desc"'+(labPilotDirection==='desc'?' selected':'')+'>'+esc(I18n.t('Descending'))+'</option></select></label></div><p class="subtle">'+esc(I18n.t('File status uses the last File Health scan; playback buttons check current availability.'))+'</p>';
  $('#lab-pilot-results').innerHTML=controls+('<table data-sort-scope="server"><thead><tr>'+pilotHeader(['title','artist','genre'],'Local tags')+pilotHeader(['confidence','candidate','status'],'Selected candidate · review required')+pilotHeader(['year','community'],'Community evidence')+pilotHeader(['file_status'],'File status')+'</tr></thead><tbody>')+r.rows.map(t=>{
    const c=t.candidates?.find(c=>c.mbid===t.selected_mbid)||t.candidates?.[0],p=t.proposal;
    return '<tr data-mb-track="'+esc(t.id)+'"><td>'+TrackPlayback.button(r.snapshot_id,t.id)+esc(t.title)+'<br><span class="subtle">'+esc(t.artist)+' · '+esc(t.genre || I18n.t("Unknown genre"))+'</span></td><td>'+(c?'<a href="https://musicbrainz.org/recording/'+encodeURIComponent(c.mbid)+'" target="_blank" rel="noopener noreferrer">'+esc(c.title)+' · '+esc(c.artist)+("</a><br><span class=\"subtle\">"+esc(I18n.t("Similarity"))+" ")+esc(c.confidence)+" "+I18n.t("· duration Δ")+" "+esc(c.duration_delta ?? I18n.t('Unknown'))+'s'+(c.version_needs_review?" "+I18n.t("· version mismatch"):'')+'</span><br><button class="button secondary" data-lab-approve="'+esc(t.id)+'" data-approved="'+(t.match_approved?'false':'true')+'">'+(t.match_approved?I18n.t("Undo identity approval"):I18n.t("Approve this identity"))+'</button>'+musicBrainzCandidateMarkup(t):esc(t.error || I18n.t(t.status))+musicBrainzEvidenceMarkup(t))+'</td><td>'+(p?'<strong>'+esc(p.community_score ?? I18n.t("No rating returned"))+'</strong> / 5 · '+num(p.votes)+(" "+I18n.t('votes')+"<br>"+esc(I18n.t("Year"))+" ")+esc(p.year ?? I18n.t('Unknown'))+' · '+esc(p.genre || I18n.t("No genre"))+'<br><span class="subtle">'+esc(I18n.t(p.year_basis))+'</span>'+(p.tags?.length?'<p class="community-tags">'+p.tags.map(tag=>esc(tag.name)+' ('+num(tag.count)+')').join(' · ')+'</p>':'')+(t.match_approved?'<div class="lab-actions">'+(['year','genre'].filter(f=>p[f]!=null).map(f=>'<button class="text-button" data-lab-proposal="'+esc(t.id)+'" data-field="'+f+("\">"+esc(I18n.t("Stage"))+" "+"")+f+': '+esc(p[f])+'</button>').join(''))+'</div>':''):'—')+musicBrainzReleaseMarkup(t)+'</td><td class="lab-pilot-file-status" data-file-status="'+esc(t.file_status)+'">'+pilotFileStatus(t.file_status)+'</td></tr>';
  }).join('')+'</tbody></table>';
  $('#lab-pilot-count').textContent=num(r.total)+" "+I18n.t("selected tracks ·")+" "+num(labPilotOffset+1)+'–'+num(Math.min(labPilotOffset+50,r.total));
  $('#lab-pilot-sort').onchange=wrap(async()=>{
    labPilotSort=$('#lab-pilot-sort').value;labPilotOffset=0;rememberPilotSort();
    await labLoadPilot();$('#lab-pilot-sort')?.focus({preventScroll:true});
  });
  $('#lab-pilot-direction').onchange=wrap(async()=>{
    labPilotDirection=$('#lab-pilot-direction').value;labPilotOffset=0;rememberPilotSort();
    await labLoadPilot();$('#lab-pilot-direction')?.focus({preventScroll:true});
  });
  $('#lab-pilot-results').querySelectorAll('[data-lab-pilot-sort]').forEach(button=>button.onclick=wrap(async()=>{
    const field=button.dataset.labPilotSort;
    if(field===labPilotSort)labPilotDirection=labPilotDirection==='asc'?'desc':'asc';
    else{labPilotSort=field;labPilotDirection='asc';}
    labPilotOffset=0;rememberPilotSort();
    await labLoadPilot();
    $('#lab-pilot-results [data-lab-pilot-sort="'+field+'"]')?.focus({preventScroll:true});
  }));
  $$('[data-lab-approve]').forEach(b=>b.onclick=wrap(async()=>{const row=r.rows.find(t=>t.id===b.dataset.labApprove);await labPost('musicbrainz/'+labBatch+'/review',{track_id:row.id,approved:b.dataset.approved==='true',review_revision:row.review_revision,edit_revision:row.edit_revision});await labLoadPilot();}));
  $$('[data-lab-proposal]').forEach(b=>b.onclick=wrap(async()=>{
    const t=r.rows.find(t=>t.id===b.dataset.labProposal);if(r.snapshot_id!==musicBrainzSnapshot())throw new Error(I18n.t("Select the snapshot used for this pilot before staging suggestions"));
    await labPost('musicbrainz/'+labBatch+'/stage',{track_id:t.id,field:b.dataset.field,review_revision:t.review_revision,edit_revision:t.edit_revision});notify(I18n.t("Proposed")+" "+b.dataset.field+" "+I18n.t("staged after identity approval"));await labLoadTracks();await labLoadPilot();
  }));
  bindMusicBrainzChoices(r,batch);
  return r;
}
// Saved scan evidence stays consistent with server sorting; live probes only update playback buttons.
$('#lab-pilot-start').onclick=wrap(async()=>{
  const batch=labBatch;if($('#lab-pilot-start').disabled)return;
  labPilotStartBusy=true;labPilotButtons();
  try{
    await labPost('musicbrainz/'+batch+'/start',{query_consent:$('#lab-pilot-consent').checked});
    await BackgroundPilot.refresh({readResults:false});if(batch===labBatch)await labLoadPilot();
  }finally{labPilotStartBusy=false;labPilotButtons();}
});
$('#lab-pilot-cancel').onclick=wrap(async()=>{
  const batch=labBatch;if(!batch || $('#lab-pilot-cancel').disabled)return;
  labPilotCancelBusy=true;labPilotButtons();
  try{
    await labPost('musicbrainz/'+batch+'/cancel',{});
    await BackgroundPilot.refresh({readResults:false});
  }finally{labPilotCancelBusy=false;labPilotButtons();}
});
$('#lab-pilot-prev').onclick=wrap(async()=>{labPilotOffset=Math.max(0,labPilotOffset-50);await labLoadPilot();});
$('#lab-pilot-next').onclick=wrap(async()=>{labPilotOffset+=50;await labLoadPilot();});
labBatch=preferences.get('workbench-lab-batch');
