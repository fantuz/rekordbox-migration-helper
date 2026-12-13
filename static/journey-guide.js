/* Optional saved checklists. Confirmations are user statements, not migration certification. */
window.GuidedJourneys=(()=>{
  const t=key=>I18n.t(key),text=key=>esc(t(key));
  let info=null,chosen='',planId='',revision=0;
  const post=(path,data)=>api('/api/journeys'+path,{method:'POST',body:JSON.stringify(data)});
  let checklist=null,checkRequest=null,checkError=false;
  const duplicateModes={
    path:'Same recorded path',metadata:'Same artist and title',isrc:'Same recorded ISRC',
    catalog_id:'Same confirmed catalog track ID',filename_id:'Same filename ID hint',
    relative_path:'Same relative path under different roots',usb_export:'rekordbox USB filename matches'
  };
  const gapLabels={missing_genre:'Missing genre',missing_year:'Missing year',missing_artist:'Missing artist'};
  const states={pending:'Not started',review:'Needs review',done:'Done'};
  const checkContext=()=>window.Journeys?.context() || info?.context || null;
  const checkKey=c=>c?JSON.stringify([c.source,c.scope_key]):'';
  function checkedMoment(value){
    return value?esc(snapshotMoment(typeof value==='number'?new Date(value*1000).toISOString():value)):text('Not checked');
  }
  function checkAction(action,label,value){
    return '<button class="button secondary small" type="button" data-integrity-action="'+esc(action)+'">'+text(label)+
      (value===undefined?'':' <b>'+esc(value===null?t('Not captured'):num(value))+'</b>')+'</button>';
  }
  function checkRow(id,label,status,when,content){
    return '<li data-integrity-step="'+id+'"><div class="integrity-row-title"><strong>'+text(label)+'</strong>'+
      '<span class="journey-status '+({pending:'not_checked',review:'review',done:'clear'})[status]+'">'+text(states[status])+'</span>'+
      '<span class="subtle integrity-checked">'+text('Last checked')+' · '+checkedMoment(when)+'</span></div>'+
      '<div class="integrity-row-actions">'+content+'</div></li>';
  }
  function paintChecklist(){
    const host=$('#journey-integrity-card');
    if(!host)return;
    host.querySelector('h3').textContent=t('Library integrity check');
    const current=checkContext(),key=checkKey(current);
    const result=checklist?.key===key?checklist.result:null;
    host.setAttribute('aria-busy',String(Boolean(checkRequest?.key===key)));
    const message=host.querySelector('[data-integrity-status]');
    message.textContent=checkError?t('Could not load the integrity checklist.'):
      checkRequest?.key===key?t('Loading integrity checklist'):!key?t('Load a workspace or save a source snapshot.'):'';
    const list=host.querySelector('ol');
    if(!result){list.replaceChildren();return;}
    const {context,checked_at,references,duplicates,metadata,files,backup,readiness}=result;
    const captured=context.captured || context.saved_at || result.prepared_at;
    const hasSnapshot=context.source!=='workspace' || Boolean(result.prepared_snapshot);
    const captureLabel=context.source==='workspace' && hasSnapshot?result.prepared_label:context.label;
    const filesReview=references.cross_platform || references.missing_path || files.unverified || files.missing || files.inaccessible || files.unchecked;
    const stale=duplicates.stale_path,unlinked=result.unlinked_analysis_folders;
    const profile=readiness?.summary.profile || 'Unknown';
    const filesystem=readiness?.summary.filesystem==='fat32'?'FAT32':'Not checked';
    const findings=readiness?.summary.tracks_with_findings ?? null;
    const unknowns=readiness?.summary.tracks_with_unknowns ?? null;
    const readinessText='<span>'+text('Player profile')+' · '+text(profile)+' · '+text('Destination filesystem')+' · '+text(filesystem)+'</span>';
    list.innerHTML=
      checkRow('backup','Backup exists',backup.confirmed_at?'done':backup.report?'review':'pending',
        backup.confirmed_at || backup.report?.created,
        checkAction('backup',result.prepared_snapshot?'Backup coverage':'Keep a separate backup')+
        '<span>'+text(backup.confirmed_at?'Confirmed by you':'Backup confirmation needed')+'</span>')+
      checkRow('snapshot','Snapshot captured',hasSnapshot?'done':'pending',captured,
        checkAction('snapshot',hasSnapshot?'Saved snapshot':'Save a snapshot for insight tools')+
        '<span>'+esc(captureLabel)+' · '+I18n.t('{count} tracks',{count:Number(context.tracks||0)})+'</span>')+
      checkRow('references','File references',filesReview?'review':'done',files.checked_at || checked_at,
        checkAction('reference:cross_platform','Different path platforms',references.cross_platform)+
        checkAction('reference:missing_path','No recorded current path',references.missing_path)+
        checkAction('file:unverified','Unverified',files.unverified)+
        '<span>'+text('Audio unchecked')+' <b>'+num(files.unchecked)+'</b></span>'+
        (files.missing?checkAction('file:missing','Missing',files.missing):'')+
        (files.inaccessible?checkAction('file:inaccessible','Inaccessible',files.inaccessible):''))+
      checkRow('duplicates','Duplicate review',Object.entries(duplicateModes).some(([basis])=>duplicates[basis])?'review':'done',
        checked_at,Object.entries(duplicateModes).map(([basis,label])=>checkAction('duplicate:'+basis,label,duplicates[basis])).join(''))+
      checkRow('stale','Stale records',stale || unlinked?'review':unlinked===null?'pending':'done',checked_at,
        checkAction('duplicate:stale_path','Recorded size conflict',stale)+checkAction('unlinked','Unlinked analysis folders',unlinked))+
      checkRow('metadata','Metadata gaps',Object.values(metadata).some(Boolean)?'review':'done',checked_at,
        Object.entries(gapLabels).map(([flag,label])=>checkAction('gap:'+flag,label,metadata[flag])).join(''))+
      checkRow('readiness','Export readiness',readiness?(findings || unknowns?'review':'done'):'pending',readiness?.created,
        checkAction('readiness','Check export readiness',readiness?findings:undefined)+readinessText);
    for(const button of list.querySelectorAll('[data-integrity-action]')){
      button.onclick=wrap(()=>integrityAction(result,button.dataset.integrityAction));
    }
  }
  async function usePrepared(result,view,callback){
    const snapshot=result.prepared_snapshot;
    if(!snapshot)return LibraryPreparation.open(result.context.source,view,callback);
    const source='snapshot:'+snapshot;
    if(Journeys.context()?.source!==source)await Journeys.selectContext(source);
    return callback(snapshot);
  }
  function openLabCheck(target,readiness){
    showView('lab');
    document.querySelector('[data-lab-tab="checks"]').click();
    if(readiness){
      $('#lab-readiness-profile').value=readiness.profile==='CDJ-2000NXS2'?'cdj-2000nxs2':'generic';
      $('#lab-readiness-filesystem').value=readiness.filesystem==='fat32'?'fat32':'not_checked';
    }
    const field=$(target);
    field.focus({preventScroll:true});
    field.scrollIntoView({block:'center'});
  }
  async function integrityAction(result,action){
    if(checkKey(result.context)!==checkKey(checkContext()))return;
    const [kind,filter]=action.split(':');
    const source=result.context.source;
    if(kind==='backup'){
      if(result.prepared_snapshot)return usePrepared(result,'lab',()=>openLabCheck('#lab-backup-path'));
      const help=document.createElement('button');help.dataset.helpDoc='inputs-and-restore';
      document.body.append(help);help.click();help.remove();return;
    }
    if(kind==='snapshot'){
      if(source.startsWith('capture:')){
        showView('analyzer');
        const report=await api('/api/analyzer/'+encodeURIComponent(source.slice(8)));
        if(!$('#view-analyzer').hidden && Journeys.context()?.source===source){
          renderAnalysis(report);
          $('#analyzer-result').scrollIntoView({block:'start'});
        }
        return;
      }
      return usePrepared(result,'lab',()=>{showView('lab');$('#lab-snapshot').focus();});
    }
    if(kind==='reference')return BrowseState.open('reference',{mode:filter,group_by:filter==='cross_platform'?'platform':'none'});
    if(kind==='file'){
      const open=selected=>{FileHealth.forSource(selected,{status:filter});showView('file-health');};
      if(source!=='workspace')return open(source);
      return usePrepared(result,'file-health',id=>open('snapshot:'+id));
    }
    if(kind==='duplicate' || kind==='unlinked'){
      const open=()=>kind==='unlinked'?NativeCollection.openUnlinkedAnalysis():BrowseState.open('review',{basis:filter});
      return source==='workspace'?usePrepared(result,'review',open):open();
    }
    if(kind==='gap')return usePrepared(result,'insights',id=>MetadataFlags.openGaps('snapshot:'+id,filter));
    if(kind==='readiness')return usePrepared(result,'lab',()=>openLabCheck('#lab-readiness-profile',result.readiness?.summary));
  }
  async function loadChecklist(){
    const selected=checkContext(),key=checkKey(selected);
    if(checkRequest?.key===key)return;
    checkRequest?.controller.abort();
    checkRequest=null;checkError=false;
    if(!key){checklist=null;paintChecklist();return;}
    const request={key,controller:new AbortController()};
    checkRequest=request;
    paintChecklist();
    try{
      const args=new URLSearchParams({source:selected.source,scope:selected.scope_key});
      const result=await api('/api/journeys/integrity-checklist?'+args,{feedback:false,signal:request.controller.signal});
      if(checkRequest===request && key===checkKey(checkContext()))checklist={key,result};
    }catch(error){
      if(checkRequest===request && error.name!=='AbortError'){checklist=null;checkError=true;}
    }finally{
      if(checkRequest===request){checkRequest=null;paintChecklist();}
    }
  }
  function render(){
    if(!info)return;
    const plan=info.plans.find(p=>p.id===planId),template=info.templates[plan?.kind || chosen];
    const saved=info.plans.filter(p=>info.templates[p.kind]);
    $('#guided-journeys').innerHTML='<h2>'+text('Library journeys')+'</h2><p class="callout">'+text('Guided steps are optional. Every tool remains available in the sidebar.')+'</p>'+
      '<article class="wide-card" id="journey-integrity-card" aria-labelledby="journey-integrity-title"><h3 id="journey-integrity-title">'+text('Library integrity check')+
      '</h3><p class="subtle" data-integrity-status role="status"></p><ol class="journey-steps"></ol></article>'+
      ['migration','library'].map(group=>'<h3>'+text(group==='migration'?'Migration assistant':'Library preparation')+'</h3><div class="guided-goals">'+Object.entries(info.templates).filter(([,v])=>v.group===group).map(([key,value])=>'<button class="journey-goal '+(key===(plan?.kind || chosen)?'selected':'')+'" data-guide="'+key+'"><strong>'+text(value.title)+'</strong><span>'+text(value.note)+'</span></button>').join('')+'</div>').join('')+
      (saved.length?'<label class="guided-resume">'+text('Resume a journey')+'<select id="guide-resume"><option value="">'+text('Choose a journey')+'</option>'+saved.map(p=>'<option value="'+esc(p.id)+'" '+(p.id===planId?'selected':'')+'>'+text(info.templates[p.kind].title)+' · '+esc(date(p.updated))+'</option>').join('')+'</select></label>':'')+
      (template?'<article class="wide-card guided-plan"><h3>'+text(template.title)+'</h3><p class="callout">'+text(template.note)+'</p>'+(plan?'<p>'+text('These confirmations record your progress; they do not certify a migration or backup.')+'</p><ol class="journey-steps">'+template.steps.map((step,i)=>{const status=plan.steps[step.id]?.status || 'pending';return '<li><div><strong>'+text(step.title)+'</strong><span>'+text(status==='confirmed'?'Confirmed by you':status==='skipped'?'Optional step skipped':'Pending')+'</span></div><button class="button secondary" data-guide-open="'+i+'">'+text(step.doc?'Documentation':'Open tool')+'</button><label><input type="checkbox" data-guide-step="'+step.id+'" '+(status==='confirmed'?'checked':'')+'>'+text('Confirm')+'</label>'+(step.optional?'<button class="text-button" data-guide-skip="'+step.id+'">'+text('Skip optional cleanup')+'</button>':'')+'</li>';}).join('')+'</ol><label>'+text('Notes')+'<textarea id="guide-notes" maxlength="4000">'+esc(plan.notes)+'</textarea></label><button class="button" id="guide-save">'+text('Save progress')+'</button>':'<button class="button" id="guide-start">'+text('Start journey')+'</button>')+'</article>':'');
    paintChecklist();
    $$('[data-guide]').forEach(button=>button.onclick=()=>{chosen=button.dataset.guide;planId='';render();$('.guided-plan').scrollIntoView({block:'nearest'});});
    if($('#guide-resume'))$('#guide-resume').onchange=()=>{planId=$('#guide-resume').value;chosen='';render();};
    if($('#guide-start'))$('#guide-start').onclick=wrap(async()=>{const result=await post('',{kind:chosen,source:info.selected});planId=result.id;await load();});
    if($('#guide-save'))$('#guide-save').onclick=wrap(async()=>{await saveNotes();await load();notify(t('Progress saved locally'));});
    $$('[data-guide-step]').forEach(input=>input.onchange=wrap(async()=>{const status=input.checked?'confirmed':'pending';await saveNotes();await post('/'+planId,{step:input.dataset.guideStep,status});await load();}));
    $$('[data-guide-skip]').forEach(button=>button.onclick=wrap(async()=>{await saveNotes();await post('/'+planId,{step:button.dataset.guideSkip,status:'skipped'});await load();}));
    $$('[data-guide-open]').forEach(button=>button.onclick=wrap(async()=>{
      await saveNotes();const step=template.steps[Number(button.dataset.guideOpen)];
      if(step.doc){const link=document.createElement('button');link.dataset.helpDoc=step.doc;document.body.append(link);link.click();link.remove();return;}
      showView(step.view);
      if(step.view==='lab'){await loadLab();if(step.tab)document.querySelector('[data-lab-tab="'+step.tab+'"]').click();}
      if(step.view==='intelligence')await Intelligence.load();
      if(step.target){const target=document.querySelector(step.target);if(target){target.open=true;target.scrollIntoView({block:'center'});}}
    }));
  }
  async function saveNotes(){if(planId && $('#guide-notes'))await post('/'+planId,{notes:$('#guide-notes').value});}
  async function load(){const version=++revision;const received=await api('/api/journeys');if(version!==revision)return;info=received;if(!info.plans.some(p=>p.id===planId))planId='';render();await loadChecklist();}
  window.addEventListener('workbench-context',event=>{
    if(info){info.context=event.detail;info.selected=event.detail?.source || '';}
    if(!$('#view-journeys').hidden)void loadChecklist();
  });
  window.addEventListener('workbench-language',()=>{if(!$('#view-journeys').hidden)paintChecklist();});
  return {load};
})();
