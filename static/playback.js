/* One local playback action shared by every live-library track renderer. */
window.TrackPlayback=(()=>{
  const queue=new Set(),cache=new Map(),forceRefresh=new Set(),opening=new WeakSet();
  const requestedChecks=new Map(),cloudOpens=new Map();
  const CACHE_LIMIT=2000,FALLBACK_FRESHNESS_MS=10000;
  let timer=null,activeCheck=null,suspended=false,availabilityRevision=0;
  // Whether the server found FFmpeg, as its last availability answer said; null until one did.
  let ffmpeg=null;
  const unplayableTypes=new Map();
  // Media types to ask this browser about, for each file type it may be unable to play. A type is marked
  // only when the browser answers no for every one. Not listed: .m4a holds AAC or Apple Lossless, and
  // .aif, .aiff and .aifc may be compressed AIFF-C, which the file type cannot tell apart.
  const browserTypes={
    '.mp3':['audio/mpeg'],'.aac':['audio/aac'],'.wav':['audio/wav'],'.wave':['audio/wav'],'.flac':['audio/flac'],
    '.ogg':['audio/ogg','audio/ogg; codecs="vorbis"','audio/ogg; codecs="opus"','audio/ogg; codecs="flac"'],
    '.opus':['audio/ogg; codecs="opus"','audio/opus'],
    '.alac':['audio/mp4; codecs="alac"'],'.wma':['audio/x-ms-wma']
  };
  const HINT='This browser cannot play this file type. Open it in your default media player.';
  // #280: a track the player could not decode opens in the default media player on its next Play.
  const FAILED_HINT="Couldn't play in this browser. Opens in your default media player.";
  const failedInBrowser=new Set();
  const t=key=>I18n.t(key);
  const playIcon='<svg aria-hidden="true" width="12" height="12" viewBox="0 0 12 12">'+
    '<path data-play-icon="playable" fill="currentColor" d="M3 1v10l8-5z"/>'+
    '<path data-play-icon="unavailable" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" d="m3 3 6 6m0-6L3 9"/>'+
    '<path data-play-icon="unchecked" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" d="M3 6h6"/>'+
    '<path data-play-icon="cloud" fill="none" stroke="currentColor" stroke-width="1.2" d="M3.2 9.5a2 2 0 1 1 0-4A2.9 2.9 0 0 1 8.8 5a2.3 2.3 0 0 1 0 4.5z"/>'+
    '<path data-play-icon="external" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" d="M5 2.5H2.5v7h7V7M7 1.8h3.2V5M10 2 5.8 6.2"/>'+
    '</svg>';
  function button(snapshot,identity,workspace='',dropboxSource=''){
    if(!identity || (!snapshot && !workspace))return '';
    const remote=/^(?:snapshot|capture):[a-f0-9]{32}$/u.test(dropboxSource)?' data-dropbox-play-source="'+esc(dropboxSource)+'"':'';
    const label=esc(t('Audio availability unchecked'));
    return '<button type="button" class="track-play" data-play-state="unchecked" disabled aria-busy="true" data-play-track="'+
      esc(identity)+'" data-play-snapshot="'+esc(snapshot || '')+'" data-play-workspace="'+esc(workspace)+'"'+remote+
      ' title="'+label+'" aria-label="'+label+'">'+playIcon+'</button>';
  }
  function scope(b){return b.dataset.playWorkspace?{workspace:b.dataset.playWorkspace}:{snapshot:b.dataset.playSnapshot};}
  function sourceKey(source){return source.workspace?'session:'+source.workspace:
    source.snapshot.startsWith('capture:')?source.snapshot:'snapshot:'+source.snapshot;}
  function key(source,identity){return JSON.stringify([source,identity]);}
  function buttonKey(b){return key(scope(b),b.dataset.playTrack);}
  function writeCache(id,value){
    cache.delete(id);cache.set(id,value);
    if(cache.size>CACHE_LIMIT)cache.delete(cache.keys().next().value);
  }
  function remembered(b){
    const id=buttonKey(b),old=cache.get(id);
    if(!old||forceRefresh.has(id))return null;
    if(performance.now()>=old.expires){cache.delete(id);return null;}
    return old;
  }
  function restore(b){
    const old=remembered(b);if(!old)return false;
    writeCache(buttonKey(b),old);
    status(b,old.available,old.fileState,old.cloud,old.evidence,old.format);
    return true;
  }
  function unplayable(format){
    const types=browserTypes[format];
    if(!types)return false;
    if(!unplayableTypes.has(format)){
      const audio=document.createElement('audio');
      unplayableTypes.set(format,types.every(type=>!audio.canPlayType(type)));
    }
    return unplayableTypes.get(format);
  }
  // The words of the hint, once in the page and hidden, as the description of every marked button.
  function hintText(id='track-play-hint',message=HINT){
    let node=document.getElementById(id);
    if(!node){
      node=document.createElement('span');node.id=id;node.hidden=true;
      document.body.append(node);
    }
    const text=t(message);
    if(node.textContent!==text)node.textContent=text;
    return text;
  }
  // Mark Play for a file this browser cannot play when FFmpeg was not found either. The button keeps
  // its size, so no list moves; its icon, tooltip and screen reader description carry the hint.
  function mark(b){
    if(b.dataset.available==='true'&&b.dataset.cloudOpen!=='true'&&failedInBrowser.has(buttonKey(b))){
      b.dataset.playHint='failed';b.setAttribute('aria-describedby','track-play-failed-hint');
      return hintText('track-play-failed-hint',FAILED_HINT);
    }
    const show=ffmpeg===false&&b.dataset.available==='true'&&b.dataset.cloudOpen!=='true'&&unplayable(b.dataset.playFormat);
    if(show){
      b.dataset.playHint='media-player';b.setAttribute('aria-describedby','track-play-hint');
      return hintText();
    }
    if(b.hasAttribute('data-play-hint')){delete b.dataset.playHint;b.removeAttribute('aria-describedby');}
    return '';
  }
  function status(b,available,fileState='unverified',cloud,evidence,format=''){
    if(available)cloudOpens.delete(buttonKey(b));
    const remote=!available&&!cloud?.can_open&&fileState!=='inaccessible'&&Boolean(b.dataset.dropboxPlaySource);
    b.disabled=opening.has(b)||(!available&&!cloud?.can_open&&!remote);b.dataset.available=String(available);b.dataset.fileStatus=fileState;b.dataset.cloudOpen=String(Boolean(cloud?.can_open));b.dataset.dropboxDownloadReady=String(remote);b.setAttribute('aria-busy','false');
    const unavailable=fileState==='missing'||fileState==='inaccessible';
    b.dataset.playState=available?'playable':remote||cloud?.can_open?'cloud':unavailable?'unavailable':'unchecked';
    b.dataset.playFormat=available&&typeof format==='string'?format:'';
    playbackLabel(b);
    b.dispatchEvent(new CustomEvent('workbench-file-status',{bubbles:true,detail:{status:fileState,evidence}}));
  }
  function playbackLabel(b){
    const {available,fileStatus,cloudOpen,dropboxDownloadReady}=b.dataset;
    const label=t(available==='true'?(cloudOpen==='true'?'Play in default media player':'Audition track'):
      dropboxDownloadReady==='true'?'Download and play this track':cloudOpen==='true'?'Open cloud-managed audio':
      fileStatus==='missing'||fileStatus==='inaccessible'?
      'Audio file unavailable at the recorded library paths':'Unverified');
    const hint=mark(b);
    b.title=hint?label+'\n'+hint:label;
    b.setAttribute('aria-label',label);
  }
  const observer=new IntersectionObserver(entries=>{
    if(suspended)return;
    for(const entry of entries)if(entry.isIntersecting){observer.unobserve(entry.target);queue.add(entry.target);}
    schedule();
  });
  function schedule(){if(queue.size&&!timer&&!activeCheck&&!suspended)timer=setTimeout(flush,0);}
  function check(button){
    const pending=requestedChecks.get(button);
    if(pending)return pending.promise;
    let resolve,reject;
    const promise=new Promise((accept,decline)=>{resolve=accept;reject=decline;});
    requestedChecks.set(button,{promise,resolve,reject});
    const id=buttonKey(button);
    cache.delete(id);forceRefresh.add(id);availabilityRevision++;
    observer.unobserve(button);queue.add(button);schedule();
    return promise;
  }
  function finishCheck(button,result,error){
    const pending=requestedChecks.get(button);
    if(!pending)return;
    requestedChecks.delete(button);
    if(error&&button.isConnected)pending.reject(error);
    else pending.resolve(result);
  }
  async function flush(){
    timer=null;
    const controller=new AbortController(),requestRevision=availabilityRevision;
    activeCheck=controller;
    const groups=new Map();
    try{
      for(const b of queue){
        queue.delete(b);
        if(!b.isConnected){finishCheck(b);continue;}
        if(restore(b))continue;
        const source=scope(b),force=forceRefresh.has(buttonKey(b));
        const groupKey=JSON.stringify([source,force]);
        if(!groups.has(groupKey))groups.set(groupKey,{source,force,tracks:new Map()});
        const tracks=groups.get(groupKey).tracks,identity=b.dataset.playTrack;
        if(!tracks.has(identity))tracks.set(identity,[]);
        tracks.get(identity).push(b);
      }
      const prioritized=[...groups.values()].sort((a,b)=>Number(b.force)-Number(a.force));
      for(const {source,force,tracks} of prioritized){
        const ids=[...tracks.keys()];
        for(let offset=0;offset<ids.length;offset+=100){
          const batch=ids.slice(offset,offset+100),started=performance.now();
          const deadline=setTimeout(()=>controller.abort(),20000);
          let r;
          try{
            r=await api('/api/playback/availability',{feedback:false,signal:controller.signal,
              method:'POST',body:JSON.stringify({...source,track_ids:batch,...(force?{refresh:true}:{})})});
          }finally{clearTimeout(deadline);}
          // An explicit refresh may replace evidence while an earlier request
          // waits. Its older answer must neither refill nor clear the refresh.
          if(requestRevision!==availabilityRevision){
            for(const group of groups.values())for(const buttons of group.tracks.values())
              for(const b of buttons)if(b.isConnected)queue.add(b);
            return;
          }
          if(typeof r.ffmpeg==='boolean'&&r.ffmpeg!==ffmpeg){
            ffmpeg=r.ffmpeg;
            for(const b of document.querySelectorAll('[data-play-track]'))if(b.dataset.available)playbackLabel(b);
          }
          for(const identity of batch){
            const buttons=tracks.get(identity);
            if(!Object.hasOwn(r.tracks,identity)){
              const error=new Error(t('The action could not be completed'));
              if(force)for(const b of buttons)finishCheck(b,undefined,error);
              continue;
            }
            const available=r.tracks[identity],fileState=r.statuses?.[identity]||(available?'playable':'unverified');
            const cloud=r.cloud?.[identity],evidence=r.evidence?.[identity],format=r.formats?.[identity]||'',id=key(source,identity);
            const expires=started+(r.fresh_for_ms?.[identity]??FALLBACK_FRESHNESS_MS);
            if(expires>performance.now())writeCache(id,{source:sourceKey(source),identity,available,fileState,cloud,evidence,format,expires});
            forceRefresh.delete(id);
            const peers=force&&buttons.some(b=>requestedChecks.has(b))
              ?[...document.querySelectorAll('[data-play-track]')].filter(b=>buttonKey(b)===id):buttons;
            for(const b of peers)if(b.isConnected)status(b,available,fileState,cloud,evidence,format);
            if(force)for(const b of buttons)finishCheck(b,{status:fileState,cloud});
          }
        }
      }
    }catch(error){
      const failure=error.name==='AbortError'?new Error(t('The action could not be completed')):error;
      for(const {force,tracks} of groups.values())if(force)
        for(const buttons of tracks.values())for(const b of buttons)finishCheck(b,undefined,failure);
      // A later focus or page restore can retry passive availability checks.
    }
    finally{activeCheck=null;schedule();}
  }
  function scan(root){
    if(!(root instanceof Element))return;
    const buttons=root.matches('[data-play-track]')?[root]:[...root.querySelectorAll('[data-play-track]')];
    for(const b of buttons)if(!b.dataset.playObserved){
      b.dataset.playObserved='true';
      if(!restore(b))observer.observe(b);
    }
  }
  function forget(root){
    if(!(root instanceof Element))return;
    const buttons=root.matches('[data-play-track]')?[root]:[...root.querySelectorAll('[data-play-track]')];
    for(const b of buttons){observer.unobserve(b);queue.delete(b);finishCheck(b);delete b.dataset.playObserved;}
  }
  new MutationObserver(records=>{
    for(const r of records)for(const n of r.removedNodes)forget(n);
    for(const r of records)for(const n of r.addedNodes)scan(n);
  }).observe(document.body,{childList:true,subtree:true});
  function confirmCloudOpen(result){
    const dialog=document.getElementById('cloud-playback-dialog');
    if(dialog.open)return Promise.resolve(false);
    document.getElementById('cloud-playback-track').textContent=result.title;
    const provider=document.getElementById('cloud-playback-provider');
    provider.textContent=result.cloud_provider==='dropbox'?'Dropbox':result.cloud_provider==='google_drive'?'Google Drive':t('Cloud-managed audio');
    provider.className='cloud-provider cloud-provider-'+result.cloud_provider;
    return new Promise(resolve=>{
      let approved=false;
      document.getElementById('cloud-playback-confirm').onclick=()=>{approved=true;dialog.close();};
      document.getElementById('cloud-playback-cancel').onclick=()=>dialog.close();
      dialog.addEventListener('close',()=>resolve(approved),{once:true});
      dialog.showModal();document.getElementById('cloud-playback-cancel').focus();
    });
  }
  async function openExternal(source,identity){
    let result=await api('/api/playback/open',{method:'POST',body:JSON.stringify({...source,track_id:identity})});
    if(result.confirmation_required){
      if(!await confirmCloudOpen(result))return false;
      result=await CloudOperations.run(result.cloud_provider,'Play in default media player',()=>
        api('/api/playback/open',{method:'POST',feedback:false,body:JSON.stringify({...source,track_id:identity,confirm_cloud_open:true,confirmation_token:result.confirmation_token})}),result.title);
    }
    if(result.opened){
      if(result.cloud_open_confirmed===true){
        // The OS may finish hydrating only after it has launched the player.
        // Recheck this track now and once on return, not the entire library.
        const id=key(source,identity);
        cloudOpens.delete(id);
        const entry={source:sourceKey(source),track_id:identity,expires:performance.now()+300000};
        cloudOpens.set(id,entry);
        if(cloudOpens.size>32)cloudOpens.delete(cloudOpens.keys().next().value);
        recheck({force:true,source:entry.source,track_id:identity});
        // Some players leave the browser visible while the provider works.
        // Give that path one bounded follow-up, without polling all cloud rows.
        setTimeout(()=>{
          if(!document.hidden&&cloudOpens.get(id)===entry)
            recheck({force:true,source:entry.source,track_id:identity});
        },2500);
      }
      notify(t('Opened in your default media player'));
    }
    return Boolean(result.opened);
  }
  document.addEventListener('click',event=>{
    const b=event.target.closest('[data-play-track]');if(!b)return;
    event.preventDefault();event.stopImmediatePropagation();if(b.disabled)return;
    const source=scope(b),identity=b.dataset.playTrack;
    if(b.dataset.available==='true'&&b.dataset.cloudOpen!=='true'&&b.dataset.playHint!=='failed'){
      void TrackAudition.start(source,identity,b,()=>openExternal(source,identity));
      return;
    }
    opening.add(b);b.disabled=true;
    let failed=false;
    (async()=>{
      if(b.dataset.dropboxDownloadReady==='true'){
        await window.DropboxConnector.playTrack(b.dataset.dropboxPlaySource,identity);
        return;
      }
      await openExternal(source,identity);
    })()
      .catch(error=>{failed=true;notify(error.message,true);})
      .finally(()=>{
        opening.delete(b);
        if(failed){recheck({force:true,source:sourceKey(source),track_id:identity});return;}
        if(b.isConnected&&!restore(b)){queue.add(b);schedule();}
      });
  },true);
  function remember(event,failed){
    const id=key(event.detail.source,event.detail.trackId);
    if(failed)failedInBrowser.add(id);else if(!failedInBrowser.delete(id))return;
    if(failedInBrowser.size>256)failedInBrowser.delete(failedInBrowser.values().next().value);
    for(const b of document.querySelectorAll('[data-play-track]'))if(buttonKey(b)===id&&b.dataset.available)playbackLabel(b);
  }
  document.addEventListener('workbench-audition-failed',event=>remember(event,true));
  document.addEventListener('workbench-audition-played',event=>remember(event,false));
  // Prevent a sibling's keyboard handler from selecting a keeper when playing.
  document.addEventListener('keydown',event=>{if(event.target.matches('[data-play-track]'))event.stopPropagation();},true);
  function onReturn(){
    const now=performance.now();
    for(const [id,entry] of cloudOpens){
      cloudOpens.delete(id);
      if(now<entry.expires)recheck({force:true,source:entry.source,track_id:entry.track_id});
    }
    recheck();
  }
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)onReturn();});
  window.addEventListener('focus',onReturn);
  window.addEventListener('pagehide',()=>{
    suspended=true;clearTimeout(timer);timer=null;queue.clear();activeCheck?.abort();
    for(const b of requestedChecks.keys())finishCheck(b);
  });
  window.addEventListener('pageshow',()=>{
    if(suspended){suspended=false;recheck({force:true});}
  });
  window.addEventListener('workbench-language',()=>{for(const b of document.querySelectorAll('[data-play-track]'))if(b.dataset.available)playbackLabel(b);});
  function recheck(options={}){
    const source=options.source,identity=options.track_id,force=options.force===true;
    const invalidated=force||options.invalidate===true;
    const matches=(sourceKey,trackId)=>(!source||sourceKey===source)&&(!identity||trackId===identity);
    if(invalidated){
      availabilityRevision++;
      for(const [id,old] of cache)if(matches(old.source,old.identity))cache.delete(id);
      if(force&&source&&identity){
        const reference=source.startsWith('session:')?{workspace:source.slice(8)}:
          {snapshot:source.startsWith('snapshot:')?source.slice(9):source};
        forceRefresh.add(key(reference,identity));
      }
    }
    for(const b of document.querySelectorAll('[data-play-track]')){
      if(!matches(sourceKey(scope(b)),b.dataset.playTrack))continue;
      if(force)forceRefresh.add(buttonKey(b));
      if(remembered(b))continue;
      if(options.invalidate===true)status(b,false);
      observer.unobserve(b);observer.observe(b);
    }
    while(forceRefresh.size>CACHE_LIMIT)forceRefresh.delete(forceRefresh.values().next().value);
  }
  function bind(selector,snapshot){
    for(const title of document.querySelectorAll(selector+' [data-insight-open]')){
      if(!title.previousElementSibling?.matches('[data-play-track]'))title.insertAdjacentHTML('beforebegin',button(snapshot,title.dataset.insightOpen));
    }
  }
  scan(document.body);
  return {button,bind,check,recheck};
})();
