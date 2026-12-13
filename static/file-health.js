/* Explicit, local-only file-health explorer. Indexing requires an explicit scan.
 * The scan index supports collection-wide filters and sorting. Cloud presence
 * comes from saved provider evidence bound to the current page.
 */
window.FileHealth=(()=>{
  let source='',offset=0,sort='artist',direction='asc',revision=0,contextSource=null,requested=null;
  let recoveryPage=null,recoveryJob=null;
  let sourceScopes=new Map();
  const states=['playable','missing','inaccessible','unverified'];
  const label=key=>I18n.t(key),stateNames={playable:'Accessible',missing:'Missing',inaccessible:'Inaccessible',unverified:'Unverified'};
  const node=id=>document.getElementById('file-health-'+id);
  const chosen=()=>node('source')?.value||'';
  const statusBadge=value=>'<span class="file-status file-status-'+esc(value)+'">'+esc(label(stateNames[value]||'Unverified'))+'</span>';
  const providerNames={all:'All locations',dropbox:'Dropbox',google_drive:'Google Drive',other:'No cloud match',unknown:'Not classified'};
  function providerBadge(kind){return '<span class="cloud-provider cloud-provider-'+kind+'">'+esc(kind==='dropbox'?'Dropbox':'Google Drive')+'</span>';}
  const cloudNames={present:'Reachable',not_found:'Not found',unmapped:'Unmapped',ambiguous:'Ambiguous paths',unverified:'Unverified'};
  const cloudPresenceOrder=['present','not_found','ambiguous','unverified','unmapped'];
  const sizeNames={match:'Size matches',mismatch:'Size differs',unknown:'Size unknown'};
  function cloudSize(check){
    if(check.status!=='present'||check.provider!=='dropbox')return '';
    const comparison=Object.hasOwn(sizeNames,check.size_comparison)?check.size_comparison:'unknown';
    const value=size=>Number.isSafeInteger(size)&&size>=0?bytes(size):label('Unknown');
    return '<small class="dropbox-size-comparison dropbox-size-'+comparison+'" data-size-comparison="'+comparison+'">'+esc(label(sizeNames[comparison]))+'</small>'+
      '<small class="subtle">'+esc(label('Cloud size')+' · '+value(check.remote_size)+' · '+label('Library size')+' · '+value(check.expected_size))+'</small>';
  }
  const cloudCheckNames={checked:'Checked',not_checked:'Not checked',not_connected:'Not connected',not_attached:'Unmapped',unavailable:'Unverified'};
  const cloudMoment=value=>{const when=Number(value),moment=new Date(when*1000);return when>0&&Number.isFinite(moment.getTime())?snapshotMoment(moment.toISOString()):label('Not checked');};
  function openCloud(view){
    const selected=chosen(),components={'cloud-connect':window.CloudConnections,dropbox:window.DropboxConnector,'google-drive':window.GoogleDriveConnector};
    if(selected)components[view]?.forSource?.(selected,node('provider').value);
    showView(view);
  }
  function renderCloudChecks(data){
    const checks=Object.entries(data.cloud_checks||{}).filter(([kind])=>kind==='dropbox'||kind==='google_drive');
    node('cloud-state').replaceChildren();
    for(const [kind,check] of checks){
      const item=document.createElement('span');item.className='file-health-cloud-summary';
      item.textContent=(kind==='dropbox'?'Dropbox':'Google Drive')+' · '+label(check.state==='checked'&&check.complete===false?'partial':cloudCheckNames[check.state]||'Unverified')+(check.checked_at?' · '+cloudMoment(check.checked_at):'');
      node('cloud-state').append(item);
    }
    node('cloud-state').hidden=!checks.length;
  }
  function cloudPresence(track){
    const all=(track.cloud_evidence||[]).filter(check=>check.provider==='dropbox'||check.provider==='google_drive');
    const meaningful=all.filter(check=>check.status!=='unmapped'),checks=meaningful.length?meaningful:all;
    if(!checks.length)return '<span class="subtle">'+esc(label('Not checked'))+'</span>';
    return checks.map(check=>'<div class="file-health-cloud-evidence"><button type="button" class="text-button" data-file-cloud-view="'+(check.provider==='dropbox'?'dropbox':'google-drive')+'">'+providerBadge(check.provider)+'</button><span class="file-status file-health-cloud-'+(Object.hasOwn(cloudNames,check.status)?check.status:'unverified')+'">'+esc(label(cloudNames[check.status]||'Unverified'))+'</span>'+cloudSize(check)+'<small class="subtle">'+esc(label('Last checked'))+' · '+esc(cloudMoment(check.checked_at))+'</small></div>').join('');
  }
  function cloudPresenceRank(track){
    const statuses=(track.cloud_evidence||[]).map(check=>check.status);
    const rank=cloudPresenceOrder.findIndex(status=>statuses.includes(status));
    return rank===-1?'':rank;
  }
  const unresolved=track=>track.status!=='playable'||['online_only','not_local'].includes(track.cloud_state);
  const seenSize=value=>Number.isSafeInteger(value)&&value>=0?bytes(value):label('Unknown');
  const recoverySizes={match:'Size matches',different:'Size differs',unknown:'Size unknown'};
  const whereObserved={mapped:'Mapped path',current:'Current path',alternate:'Alternate path',placeholder:'Online-only placeholder'};
  function recoveryOutcome(row){
    if(row.cloud_state==='online_only')return ['Online-only placeholder','Only a cloud placeholder was found at this path.'];
    if(row.status==='playable')return ['Accessible',row.observed_location==='mapped'?'Accessible through a saved folder mapping.':'Accessible at a recorded path.'];
    if(row.status==='inaccessible')return ['Inaccessible','The checked file could not be accessed.'];
    if(row.cloud_state==='not_local')return ['Not available locally','The recorded cloud path was not available on this computer.'];
    if(row.status==='missing')return ['Missing','No file was found at the checked exact paths.'];
    return ['Unverified','The recorded or mapped location could not be verified.'];
  }
  function recoveryPath(name,value){
    return value?'<div><small class="subtle">'+esc(label(name))+'</small><code dir="auto">'+esc(value)+'</code></div>':'';
  }
  function recoveryReferences(row){
    const references=(row.references||[]).map(ref=>
      '<li>'+recoveryPath('Recorded path',ref.recorded)+recoveryPath('Recorded folder',ref.recorded_root)+
      recoveryPath('Folder on this computer',ref.local_root)+recoveryPath('Relative path',ref.relative_path)+
      recoveryPath('Expected path',ref.expected_path)+'</li>').join('');
    return references?'<details><summary>'+esc(label('Checked paths'))+'</summary><ul>'+references+'</ul></details>':'';
  }
  function renderRecovery(rows,page){
    const headings=['Track','File status','Local file evidence','Cloud presence','Last checked'];
    const rendered=rows.map(row=>{
      const [state,reason]=recoveryOutcome(row);
      const cloud=row.cloud_state==='online_only'||row.cloud_state==='not_local';
      const badge=cloud?'<span class="file-status file-status-cloud">'+esc(label(state))+'</span>':statusBadge(row.status);
      const observed=whereObserved[row.observed_location]||'Observed path';
      const size=label('Library size')+' · '+seenSize(row.recorded_size)+' · '+
        label('Observed file size')+' · '+seenSize(row.logical_size);
      const shown=page.tracks.get(String(row.track_id));
      return '<tr data-recovery-track="'+esc(row.track_id)+'"><td><strong dir="auto">'+esc(row.title||shown?.title||label('Untitled'))+
        '</strong><div class="subtle" dir="auto">'+esc(row.artist||shown?.artist||'')+'</div></td><td>'+badge+
        '<p class="subtle">'+esc(label(reason))+'</p></td><td>'+recoveryPath(observed,row.observed_path)+
        '<small class="subtle">'+esc(size)+' · '+esc(label(recoverySizes[row.size_evidence]||'Size unknown'))+'</small>'+
        recoveryReferences(row)+'</td><td>'+cloudPresence(shown||{})+'</td><td>'+esc(cloudMoment(row.checked_at))+'</td></tr>';
    }).join('');
    node('recovery-results').innerHTML=rendered?'<div class="native-table"><table><thead><tr>'+
      headings.map(name=>'<th scope="col">'+esc(label(name))+'</th>').join('')+'</tr></thead><tbody>'+rendered+'</tbody></table></div>':'';
    for(const button of node('recovery-results').querySelectorAll('[data-file-cloud-view]'))
      button.onclick=()=>openCloud(button.dataset.fileCloudView);
  }
  const matchingWorkspace=page=>{
    const scope=sourceScopes.get(page?.source),context=window.Journeys?.context?.();
    return Boolean(session?.id&&(scope || (context?.source===page?.source?context.scope_key:''))==='session:'+session.id);
  };
  function recoveryControls(){
    const page=recoveryPage,active=recoveryJob?.page===page&&Boolean(page);
    const complete=Array.isArray(page?.result);
    node('recovery').hidden=!page;
    node('recovery-find').disabled=!page?.tracks.size||Boolean(recoveryJob);
    node('recovery-refresh').hidden=!complete;
    node('recovery-refresh').disabled=Boolean(recoveryJob);
    node('recovery-progress').hidden=!active;
    node('recovery-cancel').hidden=!active||!recoveryJob?.id;
    if(!active)node('recovery-cancel').disabled=true;
    node('recovery-advanced').hidden=!page?.result?.some(unresolved)||!matchingWorkspace(page);
    node('recovery-results').setAttribute('aria-busy',String(active));
  }
  function setRecoveryPage(data){
    recoveryPage=data?{
      source:data.source,revision,
      tracks:new Map(data.rows.filter(unresolved).slice(0,50).map(row=>[String(row.track_id),row]))
    }:null;
    node('recovery-results').replaceChildren();
    node('recovery-state').textContent=recoveryPage?(recoveryPage.tracks.size?
      label('Unresolved tracks on this page')+' · '+num(recoveryPage.tracks.size):label('No unresolved tracks on this page.')):'';
    recoveryControls();
  }
  async function findMissingFiles(refresh=false){
    const page=recoveryPage;
    if(recoveryJob||!page?.tracks.size||page.source!==chosen()||page.revision!==revision)return;
    const job=recoveryJob={page,id:null};
    const current=()=>recoveryPage===page&&revision===page.revision&&page.source===chosen()&&
      !node('recovery').closest('.view').hidden;
    const progress=node('recovery-progress'),cancel=node('recovery-cancel');
    progress.value=0;
    node('recovery-state').textContent=label('Checking exact local paths');
    recoveryControls();
    try{
      const started=await api('/api/file-health/recovery',{method:'POST',feedback:false,
        body:JSON.stringify({source:page.source,track_ids:[...page.tracks.keys()],refresh})});
      if(started.source!==page.source)throw new Error(label('The collection changed. Start the check again.'));
      job.id=started.job;
      if(current()){cancel.disabled=false;recoveryControls();}
      const result=await poll(job.id,null,Symbol(),{scoped:true,cancelButton:cancel,onProgress:state=>{
        if(!current())return;
        progress.value=state.progress||0;
        // A waiting job's message names the job ahead of it, so it is shown as the server wrote it.
        node('recovery-state').textContent=state.queued?state.message:label(state.message||'Checking exact local paths');
      }});
      if(!current())return;
      if(result.source!==page.source||!Array.isArray(result.rows))
        throw new Error(label('The collection changed. Start the check again.'));
      page.result=result.rows.filter(row=>page.tracks.has(String(row.track_id)));
      renderRecovery(page.result,page);
      node('recovery-state').textContent=label('Checked')+' · '+I18n.t('{count} tracks',{count:page.result.length});
    }catch(error){
      if(current())node('recovery-state').textContent=error.message;
    }finally{
      recoveryJob=null;
      recoveryControls();
    }
  }
  function renderProviders(data){
    node('providers').innerHTML=Object.entries(providerNames).map(([value,name])=>'<button type="button" class="cloud-provider cloud-provider-'+value+'" data-file-provider="'+value+'" aria-pressed="'+(node('provider').value===value)+'">'+esc(['dropbox','google_drive'].includes(value)?name:label(name))+' · '+num(data.provider_counts?.[value]||0)+'</button>').join('');
    for(const button of node('providers').querySelectorAll('[data-file-provider]'))button.onclick=event=>{node('provider').value=button.dataset.fileProvider;window.BrowseState?.set('file-health-provider',button.dataset.fileProvider);offset=0;void loadResults(ResultNavigation.after(event));};
    node('legacy').hidden=!data.provider_counts?.unknown;
  }
  function renderCounts(data){
    const buttons=[['all',data.checked,label('Checked')],['not_playable',data.unavailable_count ?? data.counts.missing+data.counts.inaccessible,label('Unavailable')],...states.map(s=>[s,data.counts[s],label(stateNames[s])]),['cloud_only',data.cloud_counts?.online_only||0,label('Online-only placeholder')],['cloud_not_local',data.cloud_counts?.not_local||0,label('Not available locally')]];
    node('counts').innerHTML=buttons.map(([value,count,name])=>'<button type="button" data-file-status="'+esc(value)+'" aria-pressed="'+(node('status').value===value)+'">'+esc(name)+' · '+num(count)+'</button>').join('')+
      '<span>'+esc(label('Unchecked'))+' · '+num(data.unchecked)+'</span>';
    for(const b of node('counts').querySelectorAll('[data-file-status]'))b.onclick=event=>{node('status').value=b.dataset.fileStatus;offset=0;void loadResults(ResultNavigation.after(event));};
  }
  function renderRows(data){
    const columns=[['artist','Artist'],['title','Track'],['cloud_location','Cloud location'],['playability','Local access'],['','Cloud presence'],['status','File status'],['checked','Last checked'],[null,'Personal stars']];
    const heads=columns.map(([id,name])=>id?'<th scope="col" data-file-health-sort="'+id+'" aria-sort="'+(sort===id?(direction==='asc'?'ascending':'descending'):'none')+'"><button type="button" class="result-sort-button" data-file-health-sort="'+id+'" title="'+esc(label('Sort all scanned results'))+'" aria-label="'+esc(label('Sort all scanned results'))+' · '+esc(label(name))+'">'+esc(label(name))+'</button></th>':(id===null?'<th scope="col">':'<th scope="col" data-result-sort="page" data-sort-type="number">')+esc(label(name))+'</th>').join('');
    const rows=data.rows.map(t=>{
      // Keep the verified remote hint when a formerly resident file is evicted.
      // Fresh playback attributes choose local/placeholder/download behavior.
      const remote=(t.cloud_evidence||[]).some(check=>check.provider==='dropbox'&&check.status==='present'&&check.downloadable===true);
      const playback=TrackPlayback.button(source.startsWith('snapshot:')?source.slice(9):source,t.track_id,'',remote?source:'');
      const when=t.checked_at?snapshotMoment(new Date(t.checked_at*1000).toISOString()):label('Unknown');
      const playable=t.status==='playable'?label('Yes'):['missing','inaccessible'].includes(t.status)?label('No'):label('Unknown');
      const providers=(t.providers&1?providerBadge('dropbox'):'')+(t.providers&2?providerBadge('google_drive'):'');
      const evidence=t.provider_evidence?.some(value=>value.endsWith(':detected_root'))?label('Cloud folder detected'):label('Path-name hint');
      const location=providers?'<div class="cloud-provider-list">'+providers+'</div><small class="subtle">'+esc(evidence)+'</small>':esc(label(t.provider_checked?'No cloud match':'Not classified'));
      const cloudState=t.cloud_state==='online_only'?'Online-only placeholder':t.cloud_state==='not_local'?'Not available locally':'';
      const state=cloudState?'<span class="file-status file-status-cloud">'+esc(label(cloudState))+'</span>':statusBadge(t.status);
      const name='<button type="button" class="text-button track-cell-title" dir="auto" data-file-health-open="'+esc(t.track_id)+'">'+esc(t.title||label('Untitled'))+'</button>';
      const metadata=(t.filename?'<bdi class="file-health-filename">'+esc(t.filename)+'</bdi>':'')+(t.logical_size!==null&&t.logical_size!==undefined?'<span>'+esc(bytes(t.logical_size))+'</span>':'');
      return '<tr data-file-track="'+esc(t.track_id)+'"><td>'+esc(t.artist||'—')+'</td><td><div class="track-cell-line">'+playback+
        name+'</div><div class="track-cell-meta">'+catalogTrackIdentifier(t.catalog_ids)+metadata+'</div></td><td>'+location+'</td><td data-local-access="'+esc(t.status)+'">'+esc(playable)+'</td><td data-cloud-presence="" data-sort-value="'+esc(cloudPresenceRank(t))+'">'+cloudPresence(t)+'</td><td>'+state+'</td><td>'+esc(when)+'</td><td>'+InlineRating.render(t.track_id,null,data.source)+'</td></tr>';
    }).join('');
    node('results').innerHTML='<div class="native-table"><table data-sort-scope="server"><thead><tr>'+heads+'</tr></thead><tbody>'+rows+'</tbody></table></div>';
    InlineRating.bind(node('results'),data.source);
    for(const button of node('results').querySelectorAll('[data-file-health-sort] button'))
      button.onclick=()=>{const next=button.dataset.fileHealthSort;direction=next===sort&&direction==='asc'?'desc':'asc';sort=next;offset=0;void loadResults();};
    for(const button of node('results').querySelectorAll('[data-file-health-open]'))
      button.onclick=wrap(()=>openTrackDetailsFromSource(data.source,button.dataset.fileHealthOpen));
    for(const button of node('results').querySelectorAll('[data-file-cloud-view]'))button.onclick=()=>openCloud(button.dataset.fileCloudView);
    node('prev').disabled=!offset;
    node('next').disabled=offset+50>=data.total;
    node('page').textContent=num(data.total)+' '+label('results')+' · '+(data.total?num(offset+1)+'–'+num(Math.min(offset+50,data.total)):'0');
  }
  async function loadResults(reveal){
    const request=++revision,selected=chosen();
    source=selected;
    setRecoveryPage(null);
    await AudioPaths.load(node('audio-paths'),selected);
    if(request!==revision || selected!==chosen())return;
    node('scan').disabled=!selected;
    if(!selected){node('results').replaceChildren();node('counts').replaceChildren();node('providers').replaceChildren();node('cloud-state').replaceChildren();node('cloud-state').hidden=true;node('legacy').hidden=true;node('state').textContent=label('Choose a saved collection snapshot');return;}
    const args=new URLSearchParams({source:selected,status:node('status').value,provider:node('provider').value,q:node('search').value,sort,direction,offset:String(offset),hide_metadata_sidecars:DisplayPreferences.args().hide_metadata_sidecars});
    node('state').textContent=label('Loading');
    try{
      const r=await api('/api/file-health?'+args,{feedback:false});
      if(request!==revision || selected!==chosen())return;
      renderCounts(r);renderProviders(r);renderCloudChecks(r);renderRows(r);setRecoveryPage(r);
      const time=r.scan_time?snapshotMoment(new Date(r.scan_time*1000).toISOString()):label('Not checked');
      node('state').textContent=label('Scan local files')+': '+label(r.scan_state)+' · '+label('Last checked')+': '+time+(r.sidecars?.enabled?' · '+DisplayPreferences.sidecarNote(r):'');
      ResultNavigation.commit(node('results'),selected);
      reveal?.(node('results'),{label:'File health'});
    }catch(e){if(request===revision)node('state').textContent=e.message;}
  }
  async function load(){
    const request=++revision;
    setRecoveryPage(null);
    const info=await api('/api/journeys',{feedback:false});
    if(request!==revision)return;
    const options=info.sources.filter(s=>/^(?:snapshot|capture):[0-9a-f]{32}$/u.test(s.id));
    sourceScopes=new Map(options.map(s=>[s.id,s.scope_key]));
    const old=node('source').value || window.BrowseState?.value('file-health-source');
    const current=window.Journeys?.context?.()?.source;
    node('source').innerHTML='<option value="">'+esc(label('Choose a saved collection snapshot'))+'</option>'+options.map(s=>'<option value="'+esc(s.id)+'">'+esc(s.label)+' · '+esc(snapshotMoment(s.created))+'</option>').join('');
    // Keep an explicit per-tool selection on return from cloud verification;
    // a later change to Collection context still deliberately changes scope.
    const changedContext=contextSource!==null&&contextSource!==current;
    const handoff=requested;requested=null;
    const wanted=handoff?(options.some(s=>s.id===handoff.source)?handoff.source:''):[changedContext?current:null,old,current].find(v=>options.some(s=>s.id===v)) || options[0]?.id || '';
    contextSource=current;
    node('source').value=wanted;
    if(wanted&&handoff?.status){
      node('status').value=handoff.status;
      node('provider').value='all';
      node('search').value='';
    }
    if(source!==wanted)offset=0;await loadResults();
    if(handoff?.audioFolders&&wanted===chosen()&&!node('results').closest('.view').hidden){const panel=node('audio-paths').querySelector('.audio-path-panel');if(panel){panel.open=true;panel.querySelector('summary').focus({preventScroll:true});panel.scrollIntoView({block:'nearest'});}}
  }
  node('source').onchange=wrap(async()=>{offset=0;await loadResults();});
  const apply=wrap(event=>{offset=0;return loadResults(ResultNavigation.after(event));});
  node('status').onchange=apply;
  node('provider').onchange=apply;
  node('find').onclick=apply;
  node('search').onkeydown=event=>{if(event.key==='Enter'){event.preventDefault();void apply(event);}};
  node('recovery-find').onclick=()=>findMissingFiles();
  node('recovery-refresh').onclick=()=>findMissingFiles(true);
  node('recovery-advanced').onclick=()=>{
    if(recoveryPage?.source!==chosen()||!matchingWorkspace(recoveryPage))return;
    showView('inventory',{chosen:true});
    $('#media-advanced').focus({preventScroll:true});
    $('#inventory-settings').scrollIntoView({block:'nearest'});
  };
  node('prev').onclick=wrap(async()=>{offset=Math.max(0,offset-50);await loadResults();});
  node('next').onclick=wrap(async()=>{offset+=50;await loadResults();});
  node('scan').onclick=wrap(async event=>{
    const selected=chosen();if(!selected)return;
    const reveal=ResultNavigation.after(event);
    let complete=false;
    node('scan').disabled=true;
    try{
      const job=await api('/api/file-health/scan',{method:'POST',body:JSON.stringify({source:selected,force:true})});
      await poll(job.job);
      TrackPlayback.recheck({invalidate:true,source:selected});
      complete=true;
    }finally{
      if(chosen())await loadResults(complete&&selected===chosen()?reveal:undefined);
      node('scan').disabled=!node('source').value;
    }
  });
  const display=document.createElement('div');display.innerHTML=DisplayPreferences.controls({keys:false,unknown:false,sidecars:true});node('find').before(display);DisplayPreferences.sync();
  window.addEventListener('workbench-language',()=>{if(!node('results').closest('.view').hidden)void loadResults();});
  window.addEventListener('workbench-display-preferences',()=>{if(!node('results').closest('.view').hidden){offset=0;void loadResults();}});
  window.addEventListener('workbench-catalog-ids-saved',()=>{if(!node('results').closest('.view').hidden)void loadResults();});
  window.addEventListener('workbench-audio-paths',()=>{if(!node('results').closest('.view').hidden)void loadResults();});
  window.addEventListener('workbench-cloud-evidence',event=>{if(event.detail?.source===chosen()&&!node('results').closest('.view').hidden)void loadResults();});
  for(const button of document.querySelectorAll('#view-file-health [data-view]'))
    if(['cloud-connect','dropbox','google-drive'].includes(button.dataset.view))button.onclick=()=>openCloud(button.dataset.view);
  function forSource(value,{audioFolders=false,status}={}){
    if(!/^(?:snapshot|capture):[0-9a-f]{32}$/u.test(value||''))return false;
    if(status!==undefined && ![...node('status').options].some(option=>option.value===status))return false;
    requested={source:value,audioFolders,status};revision++;offset=0;return true;
  }
  return {load,forSource};
})();
