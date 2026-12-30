/* Local copy enrichment, external handoff and field review. */
window.OneTaggerBridge=(()=>{
  const $=id=>document.getElementById('onetagger-'+id),t=(key,params)=>I18n.t(key,params);
  let snapshot='',selection='',offset=0,total=0,rows=[],scan=null,sequence=0,reviewSequence=0,busy=false,languageRefresh=false,reviewStale=false;
  let cli=null,cliPath='',savedSelections=[],writeback=null,contextKey=null,contextRefresh=false,pendingSnapshot='';
  let loadingTracks=false,loadingReview=false;
  const selected=new Set();
  const post=(path,body)=>api('/api/onetagger'+path,{method:'POST',body:JSON.stringify(body)});
  const outcome=value=>t(({written:'Written',failed:'Failed',skipped:'Skipped',unprocessed:'Unprocessed',interrupted:'interrupted'})[value]||'Unknown');
  function reportOutcome(report){
    if(report.outcome==='partial')return t('Partially written');
    if(report.outcome!=='deferred')return outcome(report.status);
    const attempt=report.attempts.findLast(a=>a.outcome==='deferred');
    return Number.isSafeInteger(attempt?.retry_after_seconds)
      ?t('Deferred · retry in {seconds} s',{seconds:attempt.retry_after_seconds}):t('Deferred');
  }
  function element(tag,text){
    const node=document.createElement(tag);
    if(text!==undefined)node.textContent=String(text);
    return node;
  }
  function trackCell(name,catalogIds){
    const cell=element('td'),title=element('strong',name||t('Untitled'));
    cell.dataset.sortValue=name||'';
    title.className='track-cell-title';title.dir='auto';cell.append(title);
    const catalog=catalogTrackIdentifier(catalogIds);
    if(catalog){
      const metadata=element('div');metadata.className='track-cell-meta';
      metadata.innerHTML=catalog;cell.append(metadata);
    }
    return cell;
  }
  function table(headers){
    const node=element('table'),head=element('thead'),row=element('tr'),body=element('tbody');
    node.dataset.sortScope='server';
    for(const header of headers){
      const cell=element('th');
      if(typeof header==='string')cell.textContent=t(header);else cell.append(header);
      row.append(cell);
    }
    head.append(row);node.append(head,body);return {node,body};
  }
  function trackRows(){
    if(!rows.length){$('tracks').replaceChildren();return;}
    const page=element('input');page.type='checkbox';page.id='onetagger-page';
    page.setAttribute('aria-label',t('Select this page'));
    const result=table([page,'Track','Artist']);
    for(const track of rows){
      const row=element('tr'),choice=element('td'),box=element('input');
      box.type='checkbox';box.dataset.onetaggerTrack=track.id;box.checked=selected.has(track.id);
      box.setAttribute('aria-label',t('Select track')+' · '+(track.title||track.id));
      box.onchange=()=>{
        if(box.checked && selected.size>=500){box.checked=false;return;}
        box.checked?selected.add(track.id):selected.delete(track.id);controls();
      };
      choice.append(box);
      row.append(choice,trackCell(track.title,track.catalog_ids),element('td',track.artist||'—'));result.body.append(row);
    }
    page.onchange=()=>{
      for(const box of result.body.querySelectorAll('input')){box.checked=page.checked;box.onchange();}
    };
    $('tracks').replaceChildren(result.node);
  }
  function copyUrl(row){
    const prefix='/api/onetagger/'+encodeURIComponent(selection)+'/copy/';
    return scan?.mode==='cli' && typeof row.download==='string' && row.download.startsWith(prefix) &&
      /^[0-9a-f]{32}\/\d+$/.test(row.download.slice(prefix.length))?row.download:'';
  }
  function copyLink(row){
    const url=copyUrl(row);if(!url)return null;
    const link=element('a',t('Download tagged copy'));
    link.className='button secondary small';link.href=url;
    link.setAttribute('aria-label',t('Download tagged copy')+' · '+(row.title||row.track_id));
    return link;
  }
  function reviewRows(){
    const result=table(['Stage','Track','Field','Current value','Proposed value']);
    function message(row,text){
      const node=element('tr'),value=element('td',text);value.colSpan=3;
      node.append(element('td','—'),trackCell(row.title,row.catalog_ids),value);result.body.append(node);
    }
    for(const row of scan.rows){
      const download=copyLink(row);
      if(row.report || download){
        const node=element('tr'),cell=element('td');cell.colSpan=5;
        if(row.report){
          const details=element('details'),summary=element('summary',t('OneTagger report')+' · '+reportOutcome(row.report));
          details.append(summary,element('pre',JSON.stringify(row.report,null,2)));cell.append(details);
        }
        if(download){const actions=element('div');actions.className='lab-actions';actions.append(download);cell.append(actions);}
        node.append(cell);result.body.append(node);
      }
      if(row.status==='reported'){message(row,t('No tag writes reported')+' · '+reportOutcome(row.report));continue;}
      if(row.status==='unreadable'){message(row,row.error);continue;}
      if(row.warnings?.length)message(row,t('Tag warnings')+': '+row.warnings.map(w=>w.field+': '+w.reason).join(' · '));
      if(!row.changes.length){message(row,t('No tag changes'));continue;}
      for(const change of row.changes){
        const node=element('tr'),choice=element('td'),box=element('input');
        box.type='checkbox';box.dataset.onetaggerField=change.field;box.dataset.track=row.track_id;
        box.setAttribute('aria-label',t('Stage')+' · '+change.field+' · '+(row.title||row.track_id));
        box.onchange=controls;choice.append(box);
        const current=String(change.working_value??'—')+(change.replaces_staged_edit?' · '+t('Staged'):'');
        node.append(choice,trackCell(row.title,row.catalog_ids),element('td',t(change.field)),element('td',current),element('td',change.value??'—'));
        result.body.append(node);
      }
    }
    $('review').replaceChildren(result.node);
  }
  function reportSummary(){
    const node=$('report-summary');node.replaceChildren();node.hidden=!scan;
    $('evidence').hidden=!scan;
    if(!scan)return;
    const summary=scan.summary||{};
    const local=scan.mode==='cli';
    if(reviewStale)node.append(element('p',t(local?'Library staging is outdated. Run OneTagger again before staging.':'Review is outdated; import or rescan again.')));
    if(scan.report){
      node.append(element('h4',t(local?'OneTagger CLI report':'Imported OneTagger report')),
        element('p','OneTagger '+scan.report.application_version+' · '+scan.report.application_commit+' · '+scan.report.run_id));
      if(scan.report.cancelled)node.append(element('p',t('Cancelled run; review completed writes individually.')));
      node.append(element('p',t('Provider scores are reported evidence; review the independently read tags.')));
      const details=element('details');details.append(element('summary',t('Report evidence')),element('pre',JSON.stringify(scan.report,null,2)));node.append(details);
    }
    if(local && scan.rows.some(row=>row.download))node.append(element('p',t('Tagged copies are temporary. Download the ones you want to keep.')));
    node.append(element('p',[[t(local?'Read from tagged copies':'Verified tags'),summary.verified],[t('Not written'),summary.not_written],
      [t('Unverified files'),summary.unreadable],[t('Proposed fields'),summary.changes]].map(([label,count])=>label+': '+num(count||0)).join(' · ')));
  }
  function renderWriteback(){
    const rows=(scan?.rows||[]).filter(row=>copyUrl(row)&&!row.written_to_source);
    $('writeback').hidden=!rows.length && !writeback;
    $('write-controls').hidden=!rows.length;
    $('write-confirm').checked=false;
    const target=$('write-rows');target.replaceChildren();
    if(rows.length){
      const result=table(['Select track','Original file']);
      for(const row of rows){
        const item=element('tr'),choice=element('td'),box=element('input');
        box.type='checkbox';box.dataset.onetaggerWriteTrack=row.track_id;
        box.setAttribute('aria-label',t('Select track')+' · '+(row.title||row.track_id));
        box.onchange=()=>{$('write-confirm').checked=false;controls();};
        choice.append(box);item.append(choice,trackCell(row.title,row.catalog_ids));result.body.append(item);
      }
      target.append(result.node);
    }
    const report=$('write-result');report.replaceChildren();
    if(!writeback)return;
    report.append(element('h4',t('File write result')));
    const state=({running:'Working',complete:'Complete',cancelled:'cancelled',error:'Error',interrupted:'interrupted'})[writeback.status];
    if(state)report.append(element('p',t(state)));
    if(writeback.status==='interrupted' && !writeback.rows?.some(row=>row.verification_failed))
      report.append(element('p',t('Workbench stopped before this file write finished. Files marked interrupted may have been replaced; their backups are kept.')));
    report.append(element('p',[t('Originals replaced')+' '+num(writeback.written||0),t('Write failures')+' '+num(writeback.failed||0)].join(' · ')));
    if(writeback.backup_directory){
      const info=element('p',t('Backups are kept by Workbench.')+' '),location=element('code',writeback.backup_directory);
      location.dir='ltr';info.append(location);report.append(info);
    }
    if(writeback.rows?.length){
      const detail=table(['Original file','Status']);
      for(const row of writeback.rows){
        const tr=element('tr'),status=element('td',outcome(row.status));
        if(row.verification_failed)status.append(element('p',t('The audio replacement could not be verified. The original backup was kept.')));
        else if(row.error)status.append(element('p',row.error));
        tr.append(trackCell(row.title,row.catalog_ids),status);detail.body.append(tr);
      }
      const wrap=element('div');wrap.className='native-table';wrap.append(detail.node);report.append(wrap);
    }
  }
  function setupCli(status){
    const providers=Array.isArray(status?.providers)?status.providers:[];
    const provider=$('provider').value;
    const path=typeof status?.path==='string'?status.path:'';
    if($('cli-path').value===cliPath || path!==cliPath)$('cli-path').value=path;
    cliPath=path;
    $('cli-browse').hidden=status?.can_browse!==true;
    cli=status?.available && providers.length?status:null;
    $('cli-setup').hidden=Boolean(cli);$('cli-controls').hidden=!cli;
    $('cli-setup-state').hidden=!status?.error;
    $('cli-setup-state').textContent=status?.error?t(status.error):'';
    $('provider').replaceChildren(...providers.map(option=>new Option(option.label,option.id)));
    if(providers.some(option=>option.id===provider))$('provider').value=provider;
    else $('consent').checked=false;
    $('cli-limits').textContent=cli?t('Each run supports up to {tracks} tracks and {size} of audio.',{tracks:cli.max_tracks,size:bytes(cli.max_bytes)}):'';
  }
  function resetConsent(){$('consent').checked=false;}
  function restoreFocus(target){
    if(document.activeElement===document.body && target?.isConnected && !target.disabled &&
        !$('bridge').closest('.view').hidden)target.focus({preventScroll:true});
  }
  function controls(){
    const browsing=busy || loadingTracks, reviewing=browsing || loadingReview;
    $('tracks-loading').hidden=!loadingTracks;
    $('tracks').setAttribute('aria-busy',String(loadingTracks));
    $('review-loading').hidden=!loadingReview;
    $('review').setAttribute('aria-busy',String(loadingReview));
    for(const id of ['snapshot','search','find','prepare'])$(id).disabled=browsing;
    for(const box of $('tracks').querySelectorAll('input'))box.disabled=browsing;
    for(const box of $('review').querySelectorAll('input'))box.disabled=reviewing || reviewStale;
    $('create').disabled=reviewing || !selected.size;$('selected').textContent=num(selected.size)+' / 500';
    $('prev').disabled=browsing || !offset;$('next').disabled=browsing || offset+50>=total;
    for(const id of ['rescan','report-file'])$(id).disabled=reviewing || !selection;
    $('reviewed').disabled=reviewing || !scan;
    $('stage').disabled=reviewing || !selection || reviewStale || !scan || !$('reviewed').checked || !$('review').querySelector('input:checked');
    $('selections').disabled=reviewing || !savedSelections.length;
    $('unlock').disabled=reviewing || !snapshot;
    $('cli-path').disabled=browsing;
    $('cli-browse').disabled=reviewing || $('cli-browse').hidden;
    $('cli-save').disabled=reviewing || $('cli-path').value.trim()===cliPath;
    const current=savedSelections.find(item=>item.id===selection);
    const oversized=cli && current && current.tracks>cli.max_tracks;
    const allowed=cli && current && !oversized && !reviewing;
    for(const id of ['provider','overwrite','consent'])$(id).disabled=!allowed;
    $('run').disabled=!allowed || !$('provider').value || !$('consent').checked;
    $('cli-status').textContent=cli && !current?t('Choose a saved selection to run OneTagger.'):
      oversized?t('This selection exceeds the {tracks}-track run limit.',{tracks:cli.max_tracks}):'';
    const writing=reviewing || writeback?.status==='running';
    for(const box of $('write-rows').querySelectorAll('input'))box.disabled=writing;
    $('write-confirm').disabled=writing || !$('write-rows').querySelector('input:checked');
    $('write-back').disabled=$('write-confirm').disabled || !$('write-confirm').checked;
  }
  function collectionKey(context){
    return JSON.stringify([context?.source,context?.scope_key,context?.snapshot]);
  }
  function showSourceState(context,selectionMissing){
    const note=$('source-state');
    note.hidden=Boolean(rows.length);
    note.textContent=snapshot?t('No tracks match these filters.'):t('Choose a source snapshot to see its tracks.');
    $('prepare').hidden=Boolean(snapshot || !context?.source || !context.tracks);
    if(selectionMissing)showMissingSelection();
    else{
      $('selection-state').hidden=Boolean(savedSelections.length);
      $('selection-state').textContent=t('Select tracks and create a OneTagger selection.');
    }
  }
  function showMissingSelection(){
    const note=$('selection-state');note.hidden=false;note.textContent=t('This OneTagger selection is no longer available.');
  }
  function selectionLinks(){
    for(const [link,suffix] of [['playlist','playlist'],['manifest','manifest'],['evidence','review?download=1']]){
      const node=$(link);
      if(selection)node.href='/api/onetagger/'+encodeURIComponent(selection)+'/'+suffix;
      else node.removeAttribute('href');
      node.hidden=!selection || (link==='evidence' && !scan);
    }
  }
  function forgetSelection(id){
    if(id!==selection)return;
    savedSelections=savedSelections.filter(item=>item.id!==id);
    for(const option of $('selections').options)if(option.value===id){option.remove();break;}
    selection='';$('selections').value='';resetConsent();clearReview();selectionLinks();
    showMissingSelection();
  }
  async function load(requestedSnapshot=''){
    const revision=++sequence,context=window.Journeys?.context(),key=collectionKey(context),focus=document.activeElement;
    const changed=contextKey!==null && contextKey!==key;
    const saved=window.BrowseState?.value('onetagger-snapshot');
    const remembered=$('snapshot').value || snapshot || (/^[0-9a-f]{32}$/.test(saved)?saved:'');
    const chosen=requestedSnapshot || (changed?'':remembered) || context?.snapshot || '';
    const search=$('search'),limit=search.maxLength;
    const q=Array.from(search.value.trim()).slice(0,limit).join('');
    if(search.value.trim()!==q)search.value=q;
    const exact=Boolean(requestedSnapshot);
    const params=new URLSearchParams({snapshot:chosen,scope:exact?'':(context?.scope_key || ''),q,
      offset:String(changed || (exact && requestedSnapshot!==snapshot)?0:offset)});
    loadingTracks=true;controls();$('source-state').hidden=true;
    let missing='';
    try{
      const data=await api('/api/onetagger?'+params,{feedback:false,timeoutMs:20000});
      if(revision!==sequence)return;
      const next=data.snapshot || '';
      if(changed || next!==snapshot){
        offset=0;selected.clear();selection='';resetConsent();clearReview();
      }
      contextKey=key;snapshot=next;rows=data.tracks;total=data.total;savedSelections=data.selections;
      $('snapshot').replaceChildren(new Option(t('Choose a saved collection snapshot'),''),...data.snapshots.map(s=>new Option(s.label+' · '+snapshotMoment(s.created),s.id)));
      $('snapshot').value=snapshot;
      window.CollectionNavigation?.refresh();
      trackRows();
      $('selections').replaceChildren(new Option(t('Choose a selection'),''),...data.selections.map(s=>new Option(snapshotMoment(s.created)+' · '+num(s.tracks),s.id)));
      missing=selection && !savedSelections.some(s=>s.id===selection)?selection:'';
      if(missing)forgetSelection(missing);
      $('selections').value=selection;
      setupCli(data.cli);
      selectionLinks();controls();
      await AudioPaths.load($('audio-paths'),snapshot?'snapshot:'+snapshot:'');
    }finally{
      if(revision===sequence){
        loadingTracks=false;controls();
        showSourceState(context,Boolean(missing));
        restoreFocus(focus);
      }
    }
  }
  function clearReview(){
    reviewSequence++;loadingReview=false;
    scan=null;writeback=null;reviewStale=false;$('review').replaceChildren();$('reviewed').checked=false;
    reportSummary();renderWriteback();controls();
  }
  async function review(){
    clearReview();
    const generation=++reviewSequence,id=selection,focus=document.activeElement;
    if(!id)return;
    loadingReview=true;controls();
    try{
      const data=await api('/api/onetagger/'+encodeURIComponent(id)+'/review',{feedback:false,timeoutMs:20000});
      if(generation!==reviewSequence || id!==selection)return;
      scan=data.scan;writeback=data.writeback||null;reviewStale=!!scan && data.edit_revision!==scan.edit_revision;
      reportSummary();if(scan)reviewRows();renderWriteback();selectionLinks();
      return true;
    }catch(error){
      if(generation!==reviewSequence || id!==selection)return;
      if(Activity.responseStatus(error)!==404)throw error;
      forgetSelection(id);restoreFocus(focus);
    }finally{
      if(generation===reviewSequence){loadingReview=false;controls();restoreFocus(focus);}
    }
  }
  async function action(work){
    if(busy || loadingTracks || loadingReview)return;
    const focus=document.activeElement,id=selection;
    busy=true;controls();
    try{await work();}
    catch(error){
      if(!id || id!==selection || Activity.responseStatus(error)!==404)throw error;
      const current=await api('/api/onetagger/'+encodeURIComponent(id)+'/review',{feedback:false,timeoutMs:20000})
        .catch(checkError=>{if(Activity.responseStatus(checkError)!==404)throw error;return null;});
      if(current)throw error;
      forgetSelection(id);
    }finally{
      busy=false;controls();restoreFocus(focus);
      if(languageRefresh || contextRefresh){
        const requestedSnapshot=pendingSnapshot;
        languageRefresh=contextRefresh=false;
        pendingSnapshot='';
        await load(requestedSnapshot);await review();
      }
    }
  }
  $('snapshot').onchange=wrap(async()=>{snapshot=$('snapshot').value;selected.clear();selection='';resetConsent();clearReview();offset=0;await load();});
  $('prepare').onclick=wrap(()=>LibraryPreparation.open(window.Journeys?.context()?.source,'onetagger'));
  $('find').onclick=wrap(async()=>{offset=0;await load();});
  $('search').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();$('find').click();}};
  $('prev').onclick=wrap(async()=>{offset=Math.max(0,offset-50);await load();});
  $('next').onclick=wrap(async()=>{offset+=50;await load();});
  $('selections').onchange=wrap(async()=>{selection=$('selections').value;resetConsent();clearReview();await load();await review();});
  $('create').onclick=wrap(()=>action(async()=>{
    const result=await post('/export',{snapshot,track_ids:[...selected]});selection=result.id;resetConsent();
    await load();await review();notify(t('Selection ready for OneTagger'));
  }));
  for(const id of ['provider','overwrite'])$(id).onchange=()=>{resetConsent();controls();};
  $('consent').onchange=controls;
  $('cli-path').oninput=controls;
  $('cli-browse').onclick=wrap(async event=>{
    const button=event.currentTarget;
    if(button.disabled)return;
    let selected=false;
    $('cli-browse-status').hidden=false;
    try{
      await action(async()=>{
        const {path}=await post('/cli/browse',{});
        if(path){
          $('cli-path').value=path;
          selected=true;
        }
      });
    }finally{
      $('cli-browse-status').hidden=true;
      if(!button.closest('.view').hidden)(selected?$('cli-path'):button).focus({preventScroll:true});
    }
  });
  $('cli-path-form').onsubmit=wrap(event=>{
    event.preventDefault();if($('cli-save').disabled)return;
    const path=$('cli-path').value.trim();
    return action(async()=>{
      const status=await post('/cli',{path});
      $('cli-path').value=cliPath;resetConsent();setupCli(status);
    });
  });
  $('run').onclick=wrap(()=>{
    if($('run').disabled)return;
    const id=selection,source=snapshot;
    const settings={provider:$('provider').value,overwrite:$('overwrite').checked,acknowledged:$('consent').checked};
    resetConsent();
    return action(async()=>{
      const result=await post('/'+encodeURIComponent(id)+'/enrich',settings);
      await poll(result.job);
      if(id===selection && source===snapshot && await review()){
        if(!$('bridge').closest('.view').hidden)$('report-summary').scrollIntoView({block:'nearest'});
        notify(t('OneTagger report ready for review'));
      }
    });
  });
  $('rescan').onclick=wrap(()=>action(async()=>{const result=await post('/'+encodeURIComponent(selection)+'/rescan',{});clearReview();await poll(result.job);await review();}));
  $('report-file').onchange=wrap(()=>action(async()=>{
    const file=$('report-file').files[0];if(!file)return;
    const id=selection,source=snapshot;
    try{
      if(file.size>8*1024*1024)throw new Error(t('Choose a results report smaller than 8 MiB'));
      const result=await api('/api/onetagger/'+encodeURIComponent(id)+'/import-results',{method:'POST',body:file});
      clearReview();
      await poll(result.job);
      if(id===selection && source===snapshot && await review())notify(t('OneTagger report ready for review'));
    }finally{$('report-file').value='';}
  }));
  $('unlock').onclick=wrap(()=>action(async()=>{
    await api('/api/lab/unlock',{method:'POST',body:JSON.stringify({snapshot,unlocked:true})});notify(t('Staging unlocked'));
  }));
  $('reviewed').onchange=controls;
  $('stage').onclick=wrap(()=>action(async()=>{
    const changes=[...$('review').querySelectorAll('input:checked')].map(b=>({track_id:b.dataset.track,field:b.dataset.onetaggerField}));
    await post('/'+encodeURIComponent(selection)+'/stage',{changes,reviewed:$('reviewed').checked,review_revision:scan.review_revision,edit_revision:scan.edit_revision});
    await review();notify(t('Metadata staged locally'));
  }));
  $('write-confirm').onchange=controls;
  $('write-back').onclick=wrap(()=>{
    if($('write-back').disabled)return;
    const id=selection,source=snapshot;
    const trackIds=[...$('write-rows').querySelectorAll('input:checked')].map(box=>box.dataset.onetaggerWriteTrack);
    const settings={track_ids:trackIds,review_revision:scan.review_revision,confirmed:$('write-confirm').checked};
    $('write-confirm').checked=false;
    return action(async()=>{
      const result=await post('/'+encodeURIComponent(id)+'/write',settings);
      try{await poll(result.job);}
      finally{
        if(id===selection && source===snapshot && await review() && !$('bridge').closest('.view').hidden)
          $('write-result').scrollIntoView({block:'nearest'});
      }
    });
  });
  window.addEventListener('workbench-language',()=>{if(!$('bridge').closest('.view').hidden){if(busy)languageRefresh=true;else void load().then(review).catch(error=>notify(error.message,true));}});
  window.addEventListener('workbench-context',event=>{
    if($('bridge').closest('.view').hidden || collectionKey(event.detail)===contextKey)return;
    if(busy){contextRefresh=true;pendingSnapshot='';}
    else void load().catch(error=>notify(error.message,true));
  });
  window.addEventListener('workbench-audio-paths',()=>{resetConsent();clearReview();});
  controls();
  return {load:async requestedSnapshot=>{
    if(busy){contextRefresh=true;pendingSnapshot=requestedSnapshot || '';return;}
    await load(requestedSnapshot);
  }};
})();

if(!document.getElementById('view-onetagger').hidden)OneTaggerBridge.load().catch(error=>notify(error.message,true));
