/* Check audio against its saved beat grid. Nothing is downloaded until the consent dialog is confirmed. */
window.AudioGrid=(()=>{
  const card=$('#audio-grid'),list=$('#audio-grid-tracks'),run=$('#audio-grid-run');
  const consent=$('#audio-grid-consent'),accept=$('#audio-grid-consent-accept'),confirmButton=$('#audio-grid-consent-confirm');
  const removal=$('#audio-grid-remove-dialog');
  let workspace=null,model=null,rows=[],selected=new Set(),searchRevision=0;

  function kilobytes(value){return I18n.number(Math.max(1,Math.round(value/1000)));}

  function showStatus(key,params){
    const target=$('#audio-grid-status');
    if(!key){target.replaceChildren();return;}
    const message=document.createElement('span');
    I18n.text(message,key,params);
    target.replaceChildren(message);
  }

  function modelText(){
    if(!model)return '';
    if(model.state==='unavailable')return model.error;
    if(model.state==='ready')return I18n.t('Beat tracker model: downloaded and verified ({date}).',{date:new Date(model.downloaded_at).toLocaleDateString(I18n.language)});
    if(model.state==='damaged')return I18n.t('Beat tracker model: damaged or changed. It is not used until you download it again.')+' '+
      (model.reason_key?I18n.error(model.reason,model.reason_key,model.reason_params):model.reason||'');
    return I18n.t('Beat tracker model: not downloaded. The check needs it.');
  }

  function render(){
    $('#audio-grid-model').textContent=modelText();
    const ready=model?.state==='ready';
    const download=$('#audio-grid-download');
    download.hidden=ready;
    download.disabled=!model || !model.download_allowed;
    I18n.text(download,model?.state==='damaged'?'Download model again…':'Download model…');
    if(model && !model.download_allowed)$('#audio-grid-model').textContent+=' '+I18n.t('Downloading the beat tracker model is turned off on this computer.');
    $('#audio-grid-remove').hidden=!model || model.state==='missing';
    $('#audio-grid-ffmpeg').hidden=!model || model.ffmpeg!==false;
    $('#audio-grid-import').hidden=Boolean(workspace);
    $('#audio-grid-form').hidden=!workspace;
    $('#audio-grid-selected').textContent=selected.size?I18n.t('Selected tracks: {count}',{count:I18n.number(selected.size)}):'';
    $('#audio-grid-clear').disabled=!selected.size;
    $('#audio-grid-select-shown').disabled=!rows.length;
    run.disabled=!ready || !selected.size || selected.size>(model?.max_tracks||500);
  }

  async function refresh(){
    try{model=await api('/api/audio-grid/model',{feedback:false});}
    catch(error){
      // Say what failed and keep Download and Remove available, so the card never gets stuck.
      model={state:'unavailable',error:error?.message||String(error),download_allowed:true};
      render();
      throw error;
    }
    render();
  }

  function setWorkspace(id){
    if(workspace!==id){
      workspace=id;selected=new Set();rows=[];searchRevision++;
      list.replaceChildren();$('#audio-grid-query').value='';showStatus('');
    }
    render();
    // Shown in the card, not as an alert: the lab still opens when this check is unavailable.
    refresh().catch(()=>{});
  }

  function renderRows(hasMore){
    list.innerHTML=rows.map(row=>'<label class="audio-grid-track"><input type="checkbox" value="'+esc(row.id)+'"'+
      (selected.has(row.id)?' checked':'')+'><span><strong dir="auto">'+esc(row.title || I18n.t('Untitled track'))+'</strong> '+
      '<span class="subtle" dir="auto">'+esc(row.artist || '')+'</span> '+trackIdentifier(row.id)+'</span></label>').join('')+
      (hasMore?'<p class="subtle">'+I18n.html('Only the first {count} matching tracks are shown. Narrow the search.',{count:rows.length})+'</p>':'')+
      (!rows.length?'<p class="subtle">'+I18n.html('No tracks with a saved analysis file match this search.')+'</p>':'');
  }

  list.addEventListener('change',event=>{
    const box=event.target.closest('input[type=checkbox]');if(!box)return;
    if(box.checked)selected.add(box.value);else selected.delete(box.value);
    render();
  });

  $('#audio-grid-search').addEventListener('submit',wrap(async event=>{
    event.preventDefault();
    if(!workspace)return;
    const pending=++searchRevision;
    const data=await api('/api/audio-grid/tracks?'+new URLSearchParams({session_id:workspace,q:$('#audio-grid-query').value.trim()}));
    if(pending!==searchRevision)return;
    rows=data.tracks;renderRows(data.has_more);render();
  }));

  $('#audio-grid-select-shown').onclick=()=>{
    for(const row of rows)selected.add(row.id);
    $$('#audio-grid-tracks input[type=checkbox]').forEach(box=>box.checked=true);
    render();
  };
  $('#audio-grid-clear').onclick=()=>{
    selected.clear();
    $$('#audio-grid-tracks input[type=checkbox]').forEach(box=>box.checked=false);
    render();
  };

  function openConsent(){
    const files=model.files;
    $('#audio-grid-consent-what').textContent=I18n.t('Workbench downloads two model files, about {size} KB, and their licence file from {source} at revision {revision}.',
      {size:kilobytes(model.model_bytes),source:model.source.replace('https://',''),revision:model.revision.slice(0,7)});
    $('#audio-grid-consent-files').innerHTML=files.map(file=>'<li><code dir="ltr">'+esc(file.name)+'</code> · '+
      esc(I18n.t('{size} KB',{size:kilobytes(file.bytes)}))+'</li>').join('');
    $('#audio-grid-consent-licence').innerHTML=I18n.html('The files are licensed under {licence}: non-commercial use only, and adaptations you share must use the same licence. Library Workbench’s MIT licence does not cover them.',
      {licence:'CC BY-NC-SA 4.0'})+' <a href="'+esc(model.licence.url)+'" target="_blank" rel="noopener noreferrer">'+I18n.html('Read the licence ↗')+'</a>';
    $('#audio-grid-consent-folder').textContent=I18n.t('They are stored in {folder}. Remove model deletes them.',{folder:model.folder});
    accept.checked=false;confirmButton.disabled=true;
    consent.showModal();accept.focus();
  }

  $('#audio-grid-download').onclick=wrap(async()=>{await refresh();if(model.state!=='ready')openConsent();});
  accept.onchange=()=>{confirmButton.disabled=!accept.checked;};
  $('#audio-grid-consent-cancel').onclick=()=>consent.close();
  consent.addEventListener('close',()=>{if(!consent.returnValue)$('#audio-grid-download').focus();});
  $('#audio-grid-consent-form').addEventListener('submit',wrap(async event=>{
    event.preventDefault();
    if(!accept.checked)return;
    consent.returnValue='confirmed';consent.close();consent.returnValue='';
    const job=await api('/api/audio-grid/model/download',{method:'POST',body:JSON.stringify({consent:true,licence:model.licence.id,revision:model.revision})});
    try{await poll(job.job);}
    finally{await refresh();}
    notify(I18n.t('Beat tracker model downloaded and verified.'));
  }));

  $('#audio-grid-remove').onclick=()=>{removal.showModal();$('#audio-grid-remove-cancel').focus();};
  $('#audio-grid-remove-cancel').onclick=()=>removal.close();
  $('#audio-grid-remove-form').addEventListener('submit',wrap(async event=>{
    event.preventDefault();removal.close();
    model=await api('/api/audio-grid/model/remove',{method:'POST',body:JSON.stringify({confirm:true})});
    render();$('#audio-grid-download').focus();
  }));

  $('#audio-grid-ffmpeg-check').onclick=wrap(async()=>{
    await api('/api/playback/ffmpeg',{method:'POST',body:'{}'});
    await refresh();
  });

  run.onclick=wrap(async()=>{
    if(run.disabled)return;
    showStatus('');
    const job=await api('/api/audio-grid/check',{method:'POST',body:JSON.stringify({session_id:workspace,track_ids:[...selected],include_synced:$('#audio-grid-synced').checked})});
    const result=await poll(job.job);
    await labShowReport(result);
    if(result?.summary)showStatus('Tracks checked: {count}. The report is selected in Saved evidence reports.',{count:I18n.number(result.summary.tracks_checked)});
  });

  window.addEventListener('workbench-language',render);
  return {setWorkspace,refresh,card};
})();
