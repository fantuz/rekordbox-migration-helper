/* User-requested sidecar preparation. Opening a view never scans audio. */
window.LibraryPreparation=(()=>{
  let current=null,revision=0,dialogSelection=null;
  const node=id=>document.getElementById('preparation-'+id);
  const input=source=>({source:source || window.Journeys?.context?.()?.source || '',workspace:session?.id || ''});
  async function status(selected=input()){
    if(!selected.source)return null;
    return api('/api/library-preparation?'+new URLSearchParams(selected),{feedback:false});
  }
  const scanStates={complete:'Audio files: scanned'};
  const tracks=data=>Number.isInteger(data?.tracks)?I18n.t('{count} tracks',{count:data.tracks}):null;
  // What the bubble empty state's primary action will do, with the library's name and size (#250).
  function explainCapture(data){
    const detail=document.getElementById('bubble-empty-detail');
    if(!detail)return;
    if(!data || data.snapshot){I18n.text(detail,'Use the loaded XML/ZIP library, or choose a saved analysis snapshot.');return;}
    const size=tracks(data);
    if(size)I18n.text(detail,'Use loaded library saves a metadata snapshot of {name} ({tracks}) inside Workbench, then draws the map. It reads audio files only if you choose to scan them, and changes nothing in rekordbox.',{name:data.label,tracks:size});
    else I18n.text(detail,'Use loaded library saves a metadata snapshot of {name} inside Workbench, then draws the map. It reads audio files only if you choose to scan them, and changes nothing in rekordbox.',{name:data.label});
  }
  // The dialog names both parts of preparation, instead of a bare "Not checked" (#250).
  function preparationState(data){
    const scan=data?.file_health;
    const audio=scanStates[scan?.state] || (scan?.done?'Audio files: partly scanned':'Audio files: not scanned');
    return I18n.t(data?.snapshot?'Snapshot for insight tools: saved':'Snapshot for insight tools: not saved yet')+' · '+I18n.t(audio);
  }
  function render(data){
    current=data;
    explainCapture(data);
    node('source').textContent=data?.label || I18n.t('Load a workspace or save a source snapshot.');
    node('metadata').textContent=I18n.t('Snapshot')+' · '+I18n.t(data?.snapshot?'Ready':'Not checked');
    const scan=data?.file_health;
    node('files').textContent=I18n.t('File health')+' · '+I18n.t(scan?.state==='complete'?'Complete':scan?.done?'partial':'Not checked');
    node('open').disabled=!data;
  }
  async function load(){
    const request=++revision,selected=input();
    try{const data=await status(selected);if(request===revision)render(data);}
    catch(error){if(request===revision){render(null);node('source').textContent=error.message;}}
  }
  async function open(source,view,afterPreparation){
    const selected=input(source),data=await status(selected);
    if(!data){notify(I18n.t('Load a workspace or save a source snapshot.'));return;}
    dialogSelection={...selected,scope:data.scope,view,afterPreparation};
    node('dialog-source').textContent=data.label;
    node('scan').checked=false;
    const size=tracks(data);
    if(size)I18n.text(node('scan-label'),'Also scan the local audio files of {tracks} now. Connect your music drive first; large libraries take longer.',{tracks:size});
    else I18n.text(node('scan-label'),'Also scan local audio files now. Connect your music drive first; large libraries take longer.');
    node('dialog-state').textContent=preparationState(data);
    if(!node('dialog').open)node('dialog').showModal();
  }
  async function loaded(source){
    try{await Journeys.load();await Journeys.selectContext(source,true);await load();await open(source);}
    catch(error){notify(error.message,true);await load();}
  }
  node('open').onclick=wrap(()=>open());
  node('later').onclick=()=>node('dialog').close();
  node('form').onsubmit=wrap(async event=>{
    event.preventDefault();if(busy || !dialogSelection)return;
    const selected={...dialogSelection},scan=node('scan').checked;
    node('dialog').close();node('open').disabled=true;
    try{
      const started=await api('/api/library-preparation',{method:'POST',body:JSON.stringify(selected)});
      const prepared=await poll(started.job);
      // Never move a newly selected collection back to a previous preparation.
      if((selected.source==='workspace' && session?.id!==selected.workspace) ||
          window.Journeys?.context?.()?.scope_key!==selected.scope)throw new Error(I18n.t('This workspace is no longer loaded'));
      await Journeys.load();await Journeys.selectContext('snapshot:'+prepared.id,true);
      if(scan){
        const job=await api('/api/file-health/scan',{method:'POST',body:JSON.stringify({source:'snapshot:'+prepared.id,force:true})});
        await poll(job.job);
      }
      await load();
      if(!scan && selected.afterPreparation)await selected.afterPreparation(prepared.id);
      else showView(scan?'file-health':selected.view || 'bubbles');
    }finally{await load();}
  });
  document.addEventListener('click',event=>{
    const button=event.target.closest('[data-open-preparation]');
    if(button)void wrap(()=>open())();
  });
  window.addEventListener('workbench-context',()=>void load());
  window.addEventListener('workbench-language',()=>void load());
  return {load,open,loaded};
})();
