/* Explicit local folder aliases; captured metadata and exported paths stay intact. */
window.AudioPaths=(()=>{
  const panels=new WeakMap(),t=key=>I18n.t(key);
  function row(value={}){
    const element=document.createElement('div');element.className='audio-path-row';
    element.innerHTML='<label>'+esc(t('Recorded folder'))+'<input data-audio-recorded placeholder="D:/Music" value="'+esc(value.recorded_root||'')+'"></label>'+
      '<label>'+esc(t('Folder on this computer'))+'<input data-audio-local placeholder="/media/music/Music" value="'+esc(value.local_root||'')+'"></label>'+
      '<button type="button" class="text-button" data-audio-remove>'+esc(t('Remove'))+'</button>';
    element.querySelector('[data-audio-remove]').onclick=()=>element.remove();
    return element;
  }
  function values(host){return [...host.querySelectorAll('.audio-path-row')].map(r=>({
    recorded_root:r.querySelector('[data-audio-recorded]').value.trim(),
    local_root:r.querySelector('[data-audio-local]').value.trim()
  })).filter(r=>r.recorded_root||r.local_root);}
  function showExamples(host,rows){
    host.querySelector('[data-audio-examples]').innerHTML='<table><thead><tr>'+
      ['Recorded path','Local path','File status'].map(k=>'<th>'+esc(t(k))+'</th>').join('')+'</tr></thead><tbody>'+
      rows.map(r=>'<tr><td><code>'+esc(r.recorded)+'</code></td><td><code>'+esc(r.local||t('Unverified'))+'</code></td><td>'+esc(t(({playable:'Accessible',missing:'Missing',inaccessible:'Inaccessible',unverified:'Unverified'})[r.status]))+'</td></tr>').join('')+'</tbody></table>';
  }
  function reading(host,busy){
    host.setAttribute('aria-busy',String(Boolean(busy)));
    const status=host.querySelector('[data-audio-reading]');
    status.hidden=!busy;status.textContent=busy?t(busy):'';
    for(const control of host.querySelectorAll('button,input'))control.disabled=Boolean(busy);
  }
  async function load(host,source,force=false){
    if(!host)return;
    const previous=panels.get(host);
    if(!source){previous?.controller.abort();host.hidden=true;panels.delete(host);return;}
    host.hidden=false;
    if(!force && previous?.source===source)return previous.ready;
    previous?.controller.abort();
    const controller=new AbortController(),state={source,revision:null,controller,ready:null};panels.set(host,state);
    host.innerHTML='<details class="audio-path-panel"><summary>'+esc(t('Audio folders'))+'</summary><p>'+esc(t('Map recorded Windows folders to this computer to use playback, File health and MusicBrainz. Original and exported paths stay unchanged.'))+'</p><p class="subtle" data-audio-reading role="status" hidden></p><div data-audio-rows></div>'+
      '<p data-audio-mounts class="subtle"></p><p data-audio-roots class="subtle"></p><div class="lab-actions"><button type="button" class="button secondary" data-audio-add>'+esc(t('Add folder'))+'</button><button type="button" class="button secondary" data-audio-preview>'+esc(t('Check example paths'))+'</button><button type="button" class="button" data-audio-save>'+esc(t('Save audio folders'))+'</button></div><p data-audio-note role="status"></p><div class="native-table" data-audio-examples></div></details>';
    const note=host.querySelector('[data-audio-note]'),container=host.querySelector('[data-audio-rows]');
    reading(host,'Loading');
    state.ready=(async()=>{
      const deadline=setTimeout(()=>controller.abort(),20000);
      try{
        const info=await api('/api/audio-paths?'+new URLSearchParams({source}),{feedback:false,signal:controller.signal});
        if(panels.get(host)!==state)return;
        state.revision=info.revision;
        for(const mapping of info.mappings)container.append(row(mapping));
        if(!info.mappings.length)container.append(row({recorded_root:info.recorded_roots[0]||''}));
        host.querySelector('[data-audio-mounts]').textContent=t('Mounted folders')+': '+(info.mounted_roots.map(r=>r.path).join(' · ')||t('None detected'));
        host.querySelector('[data-audio-roots]').textContent=t('Allowed audio locations')+': '+(info.allowed_roots||[]).join(' · ');
        // #256: one disk recorded under several drive letters; one local folder can serve every letter.
        for(const group of info.drive_aliases||[]){
          const hint=document.createElement('div');hint.className='callout audio-alias';hint.setAttribute('role','note');
          hint.innerHTML='<p>'+esc(I18n.t('These drive letters look like one disk: {roots}. They share the folders {folders}.',
            {roots:group.roots.join(', '),folders:group.shared.slice(0,4).join(', ')}))+'</p>';
          const use=document.createElement('button');use.type='button';use.className='button secondary small';
          use.textContent=t('Map every letter to the same folder');
          use.onclick=()=>{
            const rows=[...container.querySelectorAll('.audio-path-row')];
            const known=rows.find(r=>group.roots.includes(r.querySelector('[data-audio-recorded]').value.trim())&&r.querySelector('[data-audio-local]').value.trim());
            const local=known?known.querySelector('[data-audio-local]').value.trim():'';
            for(const root of group.roots){
              const existing=rows.find(r=>r.querySelector('[data-audio-recorded]').value.trim()===root);
              if(existing){if(local&&!existing.querySelector('[data-audio-local]').value.trim())existing.querySelector('[data-audio-local]').value=local;}
              else container.append(row({recorded_root:root,local_root:local}));
            }
            container.querySelector('.audio-path-row:last-child [data-audio-local]')?.focus();
          };
          hint.append(use);container.before(hint);
        }
        host.querySelector('[data-audio-add]').onclick=()=>container.append(row());
        const act=save=>wrap(async event=>{
          const button=event.currentTarget,focused=button===document.activeElement;
          if(button.disabled || panels.get(host)!==state)return;
          reading(host,'Working');
          note.textContent='';
          try{
            const result=await api('/api/audio-paths'+(save?'':'/preview'),{method:'POST',
              ...(!save && {timeoutMs:30000}),
              body:JSON.stringify({source,mappings:values(host),revision:state.revision})});
            if(save)TrackPlayback.recheck({invalidate:true});
            if(panels.get(host)!==state)return;
            showExamples(host,result.examples);
            if(save){state.revision=result.revision;note.textContent=t('Audio folders saved. Re-scan File health and preview MusicBrainz again.');window.dispatchEvent(new CustomEvent('workbench-audio-paths',{detail:{source,scope:result.scope}}));}
            else note.textContent=t('Review the examples before saving. No library or audio files are changed.');
          }finally{
            if(panels.get(host)===state){
              reading(host,false);
              if(focused && document.activeElement===document.body && host.closest('.view')?.hidden===false)
                button.focus({preventScroll:true});
            }
          }
        });
        host.querySelector('[data-audio-preview]').onclick=act(false);
        host.querySelector('[data-audio-save]').onclick=act(true);
        reading(host,false);
      }catch(error){
        if(panels.get(host)!==state)return;
        reading(host,false);
        for(const control of host.querySelectorAll('button,input'))control.disabled=true;
        note.textContent=controller.signal.aborted?t('The action could not be completed'):error.message;
        const retry=document.createElement('button');
        retry.type='button';retry.className='button secondary small';retry.textContent=t('Refresh');
        retry.onclick=()=>{void load(host,source,true);};
        note.after(retry);
        panels.delete(host);
      }finally{clearTimeout(deadline);}
    })();
    await state.ready;
  }
  return {load};
})();
