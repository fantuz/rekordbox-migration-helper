/* Histories are immutable native snapshot data; never reconstructed from counts. */
let historySourceSeen='',historyOffset=0,historyEntryOffset=0,historySelected=null,historyListRevision=0,historySessionRevision=0;
async function loadHistory(){
  const info=await api('/api/lab');
  const choices=[...info.snapshots,...info.sources.map(s=>({...s,id:'capture:'+s.id}))];
  labSelect('#history-snapshot',choices,r=>r.label+' · '+snapshotMoment(r.created),I18n.t("Choose a saved snapshot"));
  const shared=window.Journeys?.context();
  if(shared && !$('#history-snapshot').value){const selected=shared.snapshot || (shared.source?.startsWith('capture:')?shared.source:'');$('#history-snapshot').value=choices.some(s=>s.id===selected)?selected:'';}
  else if(!$('#history-snapshot').value && choices.length)$('#history-snapshot').value=choices[0].id;
  const sources=[...(info.workspace?[{id:'session',get label(){return I18n.t("Loaded XML + ZIP workspace");}}]:[]),...info.sources.map(r=>({id:r.id,label:I18n.t("Source capture ·")+" "+snapshotMoment(r.created)+' · '+r.label}))];
  labSelect('#history-source',sources,r=>r.label,I18n.t("Choose a native input capture"));$('#history-capture').disabled=!sources.length;
  await loadHistoryList();if(historySelected)await loadHistorySession();else $('#history-session').hidden=true;
}
async function loadHistoryList(){
  const revision=++historyListRevision,snapshot=$('#history-snapshot').value;
  if(historySourceSeen!==snapshot){historyOffset=0;historyEntryOffset=0;historySelected=null;$('#history-session').hidden=true;historySourceSeen=snapshot;}
  if(!snapshot){$('#history-status').textContent=I18n.t("Load a native ZIP workspace or capture a source folder, then save a history snapshot. XML alone does not contain the native History tab.");$('#history-list').innerHTML='';$('#history-summary').innerHTML='';return;}
  const r=await api('/api/lab/history?'+new URLSearchParams({snapshot,year:$('#history-year').value || window.BrowseState?.value('history-year') || '',q:$('#history-search').value,offset:historyOffset,...CollectionSort.args('history-list')}));
  if(revision!==historyListRevision || snapshot!==$('#history-snapshot').value)return;
  const oldYear=$('#history-year').value || window.BrowseState?.value('history-year') || '';
  $('#history-year').innerHTML=("<option value=\"\">"+esc(I18n.t("All session years"))+"</option>")+r.years.map(y=>'<option value="'+esc(y.year)+'">'+esc(y.year)+' · '+num(y.sessions)+(" "+esc(I18n.t("sessions"))+"</option>")).join('')+(r.unknown_dates?("<option value=\"unknown\">"+esc(I18n.t("Date not captured ·"))+" ")+num(r.unknown_dates)+'</option>':'');$('#history-year').value=oldYear;
  $('#history-status').textContent=r.available?I18n.t(r.note):I18n.t("History was not decoded in this snapshot. XML-only and legacy .edb inputs do not supply native session history. For older native captures, capture the original ZIP workspace or source folder again.");
  $('#history-summary').innerHTML=labSummary({saved_sessions:r.available?r.sessions_total:null,saved_entries:r.available?r.entries_total:null,track_order_captured:r.available?r.order_available:null});
  $('#history-added').innerHTML=renderAddedYears(r.addition_dates);
  $('#history-list').innerHTML=r.available?("<table><thead><tr><th>"+esc(I18n.t("Saved session"))+"</th><th>"+esc(I18n.t("Recorded date"))+"</th><th>"+esc(I18n.t("Entries"))+"</th><th></th></tr></thead><tbody>")+r.rows.map(h=>'<tr><td>'+esc(h.name)+'</td><td>'+esc(h.date || I18n.t("Unknown"))+'</td><td>'+num(h.tracks)+'</td><td><button class="button secondary small" data-history-id="'+esc(h.id)+("\">"+esc(I18n.t("Browse tracks →"))+"</button></td></tr>")).join('')+'</tbody></table>':'';
  CollectionSort.bind('#history-list','history-list',['name','date','tracks'],r.rows,async()=>{historyOffset=0;await loadHistoryList();});
  $('#history-count').textContent=num(r.total)+(" "+I18n.t("sessions")+" \u00b7 ")+(r.total?num(historyOffset+1)+'–'+num(Math.min(historyOffset+30,r.total)):'0');
  $('#history-prev').disabled=!historyOffset;$('#history-next').disabled=historyOffset+30>=r.total;
  $$('[data-history-id]').forEach(b=>b.onclick=wrap(async()=>{historySelected=b.dataset.historyId;historyEntryOffset=0;$('#history-track-search').value='';await loadHistorySession();$('#history-session').scrollIntoView({behavior:'smooth',block:'start'});}));
}
const historyBrowse=()=>$('#history-track-browse');
const historyBrowseArgs=()=>TrackBrowseFacets.args(historyBrowse());
TrackBrowseFacets.attach(historyBrowse(),async()=>{historyEntryOffset=0;await loadHistorySession();});
async function loadHistorySession(){
  if(!historySelected)return;
  const revision=++historySessionRevision,identity=historySelected,snapshot=$('#history-snapshot').value;
  const params=new URLSearchParams({snapshot:$('#history-snapshot').value,offset:historyEntryOffset,q:$('#history-track-search').value,...historyBrowseArgs(),...CollectionSort.args('history-tracks')});
  const r=await api('/api/lab/history/'+encodeURIComponent(historySelected)+'?'+params);
  if(revision!==historySessionRevision || identity!==historySelected || snapshot!==$('#history-snapshot').value)return;
  $('#history-session').hidden=false;
  $('#history-session-title').textContent=r.session.name;
  $('#history-session-note').textContent=(r.session.date || I18n.t("Date unavailable"))+' · '+num(r.recorded_entries)+" "+I18n.t("recorded entries ·")+" "+num(r.missing_track_metadata)+" "+I18n.t("outside the active collection.")+" "+I18n.t(r.note)+(r.order_available?'':" "+I18n.t("Saved track order is unavailable."));
  TrackBrowseFacets.paint(historyBrowse(),r.browse_facets);
  const labels=['Saved order','Title / artist','Genre','BPM','Duration','Collection','Personal stars','Local access'];
  const text=value=>esc(I18n.t(value));
  const row=t=>{
    const present=!t.missing_from_active_collection;
    return '<tr><td>'+esc(t.position ?? I18n.t('Unknown'))+'</td><td>'+
      (present?TrackPlayback.button(snapshot,t.track_id):'')+'<strong>'+esc(t.title_is_placeholder?I18n.t(t.title):t.title)+'</strong><br>'+
      esc(t.artist || I18n.t('Artist unavailable'))+'</td><td>'+esc(t.genre || I18n.t('Unknown'))+
      '</td><td>'+esc(t.bpm ?? I18n.t('Unknown'))+'</td><td>'+esc(t.duration==null?I18n.t('Unknown'):
        Math.floor(t.duration/60)+':'+String(Math.round(t.duration)%60).padStart(2,'0'))+'</td><td>'+
      text(present?'In captured collection':'Absent from active collection')+'</td><td>'+
      (present?InlineRating.render(t.track_id,t.rating,snapshot):'—')+'</td><td>'+
      TrackBrowseFacets.badge(t.file_status)+'</td></tr>';
  };
  $('#history-tracks').innerHTML='<table><thead><tr>'+labels.map(label=>'<th>'+text(label)+'</th>').join('')+
    '</tr></thead><tbody>'+r.rows.map(row).join('')+'</tbody></table>';
  InlineRating.bind('#history-tracks',snapshot);
  TrackPlayback.bind('#history-tracks',snapshot);
  CollectionSort.bind('#history-tracks','history-tracks',['position',['title','artist'],'genre','bpm','duration',
    'missing_from_active_collection','rating','file_status'],r.rows,async()=>{historyEntryOffset=0;await loadHistorySession();});
  $('#history-track-count').textContent=num(r.total)+(" "+I18n.t("entries")+" \u00b7 ")+(r.total?num(historyEntryOffset+1)+'–'+num(Math.min(historyEntryOffset+50,r.total)):'0');
  $('#history-tracks-prev').disabled=!historyEntryOffset;$('#history-tracks-next').disabled=historyEntryOffset+50>=r.total;
  $('#history-download').href='/api/lab/history/'+encodeURIComponent(historySelected)+'/download?'+new URLSearchParams({snapshot:$('#history-snapshot').value,q:$('#history-track-search').value,...historyBrowseArgs(),...CollectionSort.args('history-tracks')});
}
function renderAddedYears(data){
  const max=Math.max(1,...data.years.map(y=>y.tracks));
  return data.years.map(y=>'<div class="hist-row"><span>'+esc(y.year)+'</span><div class="hist-bar"><i style="width:'+100*y.tracks/max+'%"></i></div><b>'+num(y.tracks)+'</b></div>').join('')+'<p class="subtle">'+num(data.unknown)+(" "+esc(I18n.t("tracks without a usable date added. Recorded library addition dates differ from release years and may reflect earlier migrations."))+"</p>");
}
$('#history-capture').onclick=wrap(async()=>{
  const r=await labPost('snapshots',{source:$('#history-source').value,label:$('#history-label').value || I18n.t("Play history snapshot")});const result=await poll(r.job);if(window.Journeys){await Journeys.load();await Journeys.selectContext('snapshot:'+result.id);}await loadHistory();$('#history-snapshot').value=result.id;await loadHistoryList();notify(I18n.t("History and collection metadata saved locally"));
});
$('#history-snapshot').onchange=wrap(async()=>{historyOffset=0;historySelected=null;$('#history-session').hidden=true;await loadHistoryList();});
for(const id of ['history-find','history-year'])$('#'+id)[id==='history-year'?'onchange':'onclick']=wrap(async()=>{historyOffset=0;await loadHistoryList();});
$('#history-prev').onclick=wrap(async()=>{historyOffset=Math.max(0,historyOffset-30);await loadHistoryList();});
$('#history-next').onclick=wrap(async()=>{historyOffset+=30;await loadHistoryList();});
$('#history-track-find').onclick=wrap(async()=>{historyEntryOffset=0;await loadHistorySession();});
$('#history-tracks-prev').onclick=wrap(async()=>{historyEntryOffset=Math.max(0,historyEntryOffset-50);await loadHistorySession();});
$('#history-tracks-next').onclick=wrap(async()=>{historyEntryOffset+=50;await loadHistorySession();});
