/* One active local preview, shared across Workbench views. */
window.TrackAudition=(()=>{
  const dock=document.getElementById('audition-dock');
  const elements=Object.fromEntries(
    ['audio','title','artist','toggle','seek','volume','time','status','waveform','cues','cue-summary','external','close']
      .map(name=>[name,document.getElementById('audition-'+name)])
  );
  const {title,artist,toggle,seek,volume,time,status,waveform,cues,external,close}=elements;
  const cueSummary=elements['cue-summary'];
  const root=document.documentElement;
  const previewPath='/api/playback/preview';
  const t=(key,params)=>I18n.t(key,params);
  const grantMessages=[
    'Playback is available only on the local computer',
    'This workspace is no longer loaded',
    'This track is not in the selected library',
    'In-app preview requires locally available audio outside synced folders',
    'This track is no longer available for local preview'
  ];
  // Codecs the server names with a grant. When this browser has no decoder,
  // say so at once instead of waiting for a decode failure.
  const undecodable={
    alac:'Apple Lossless (ALAC) cannot be played in this browser. Safari can play it, or open it in your default media player.',
    wma:'Windows Media Audio cannot be played in a browser. Open it in your default media player.'
  };
  let active=null;
  let statusKey='';

  function showStatus(key){
    statusKey=key;
    const message=key?t(key):'';
    if(status.textContent!==message)status.textContent=message;
  }

  function clock(seconds){
    const total=Math.max(0,Math.floor(Number.isFinite(seconds)?seconds:0));
    const hours=Math.floor(total/3600);
    const minutes=Math.floor(total/60)%60;
    const tail=String(total%60).padStart(2,'0');
    return hours?hours+':'+String(minutes).padStart(2,'0')+':'+tail:minutes+':'+tail;
  }

  function drawWaveform(){
    const peaks=active?.peaks;
    waveform.hidden=!peaks?.length;
    if(waveform.hidden)return;
    const bounds=waveform.getBoundingClientRect();
    const scale=Math.min(window.devicePixelRatio || 1,2);
    const width=Math.round(bounds.width*scale),height=Math.round(bounds.height*scale);
    if(!width||!height)return;
    if(waveform.width!==width||waveform.height!==height){
      waveform.width=width;
      waveform.height=height;
    }
    const context=waveform.getContext('2d');
    if(!context)return;
    const palette=getComputedStyle(dock);
    const played=active.audio.currentTime/active.audio.duration;
    const colors=[palette.getPropertyValue('--muted'),palette.getPropertyValue('--accent')];
    context.clearRect(0,0,width,height);
    const step=width/peaks.length;
    for(let i=0;i<peaks.length;i++){
      const bar=Math.max(scale,peaks[i]*height);
      context.fillStyle=colors[Number(i/peaks.length<played)];
      context.fillRect(i*step,(height-bar)/2,Math.max(scale,step-scale),bar);
    }
  }

  function updateTime(){
    const audio=active?.audio;
    const dur=Number.isFinite(audio?.duration)?audio.duration:0;
    const now=audio?.currentTime || 0;
    seek.max=String(dur||1);
    seek.value=String(now);
    time.textContent=clock(now)+' / '+clock(dur);
    seek.setAttribute('aria-valuetext',t('{elapsed} of {duration}',{elapsed:clock(now),duration:clock(dur)}));
    drawWaveform();
  }

  function renderCues(entry,duration,force=false){
    if(!force&&entry.cueDuration===duration)return;
    entry.cueDuration=duration;
    const visible=duration>0?entry.cues.filter(cue=>cue.seconds<=duration):[];
    const markers=visible.map(cue=>{
      const marker=document.createElement('span');
      marker.dataset.kind=cue.kind;
      marker.style.setProperty('--cue-position',(100*cue.seconds/duration)+'%');
      return marker;
    });
    cues.replaceChildren(...markers);
    const positions=visible.slice(0,12).map(cue=>clock(cue.seconds)).join(', ');
    cueSummary.textContent=positions?t('Cue points at {positions}',{positions}):'';
  }

  function render(forceCueLabels=false){
    if(!active)return;
    title.textContent=active.title || t('Track audition');
    title.title=active.title || '';
    artist.textContent=active.artist;
    artist.title=active.artist;
    artist.hidden=!active.artist;
    const {audio,failed,retryable}=active;
    toggle.dataset.transport=failed&&retryable?'retry':audio.paused?'play':'pause';
    const label={retry:'Retry audio preview',play:'Play',pause:'Pause'}[toggle.dataset.transport];
    toggle.dataset.i18nAria=label;
    toggle.dataset.i18nTitle=label;
    I18n.apply(toggle);
    toggle.disabled=failed?!retryable:!active.id;
    const duration=Number.isFinite(audio.duration)?audio.duration:0;
    seek.disabled=failed||duration<=0;
    renderCues(active,duration,forceCueLabels);
    external.setAttribute('aria-disabled',String(active.openingExternal));
    external.setAttribute('aria-busy',String(active.openingExternal));
    updateTime();
  }

  function revoke(id){
    if(id)void api(previewPath+'/'+encodeURIComponent(id)+'/close',{
      method:'POST',feedback:false,keepalive:true,body:'{}'
    }).catch(()=>{});
  }

  function dismiss(restoreFocus=false){
    const entry=active;
    if(!entry)return;
    const heldFocus=dock.contains(document.activeElement);
    active=null;
    entry.waveformRequest.abort();
    entry.probe?.abort();
    entry.audio.pause();
    entry.audio.removeAttribute('src');
    entry.audio.load();
    revoke(entry.id);
    dock.hidden=true;
    delete root.dataset.auditionOpen;
    root.style.removeProperty('--audition-dock-height');
    showStatus('');
    if(restoreFocus&&heldFocus){
      const target=entry.trigger?.getClientRects().length&&!entry.trigger.disabled
        ?entry.trigger:document.querySelector('.nav[aria-current="page"]');
      target?.focus({preventScroll:true});
    }
  }

  function fail(entry,key='Audio preview unavailable'){
    if(active!==entry||entry.failed)return false;
    entry.failed=true;
    entry.waveformRequest.abort();
    entry.audio.pause();
    showStatus(key);
    render();
    return true;
  }

  async function failMedia(entry,decodeFailed){
    if(!fail(entry)||!entry.url)return;
    // MediaError cannot distinguish a refused URL from an unsupported codec.
    // Read headers once after a failure, without requesting more audio bytes.
    const probe=entry.probe=new AbortController(),timeout=setTimeout(()=>probe.abort(),3000);
    try{
      const response=await fetch(entry.url,{method:'HEAD',cache:'no-store',credentials:'same-origin',signal:probe.signal});
      if(active!==entry||probe.signal.aborted)return;
      if([403,404,410].includes(response.status)){
        showStatus('This preview expired or the audio file changed. Retry the preview.');
      }else if(response.ok&&decodeFailed){
        entry.retryable=false;
        showStatus('This browser could not decode the audio. Open it in your default media player.');
        render();
      }
    }catch{
      // A failed probe leaves the retry and external playback options available.
    }finally{
      clearTimeout(timeout);
      entry.probe=null;
    }
  }

  function grantMessage(error){
    if(![400,404,409].includes(Activity.responseStatus(error)))return 'Audio preview unavailable';
    return grantMessages.find(key=>error.message===t(key))||'Audio preview unavailable';
  }

  function play(entry){
    if(!entry.hasPlayed||entry.audio.readyState<3)showStatus('Loading audio…');
    entry.audio.play().catch(error=>{
      if(active!==entry||entry.failed||error.name==='AbortError')return;
      if(error.name==='NotAllowedError')showStatus('Press Play to start audio');
      else void failMedia(entry,error.name==='NotSupportedError');
    });
  }

  function usablePeaks(peaks){
    return Array.isArray(peaks)&&peaks.length<=4096
      &&peaks.every(value=>Number.isFinite(value)&&value>=0&&value<=1)?peaks:[];
  }

  async function updateWaveform(entry){
    const {url,size}=entry,signal=entry.waveformRequest.signal;
    let peaks=[];
    try{
      const result=await api(url+'/waveform',{feedback:false,signal});
      peaks=usablePeaks(result.peaks);
    }catch{
      if(signal.aborted)return;
    }
    if(!peaks.length&&window.AuditionWaveform){
      if(signal.aborted||active!==entry)return;
      try{
        peaks=usablePeaks(await window.AuditionWaveform.read(url,entry.audio.duration,size,signal));
      }catch{
        return;
      }
    }
    if(signal.aborted||active!==entry)return;
    entry.peaks=peaks;
    drawWaveform();
  }

  async function start(source,trackId,trigger,openExternal){
    const key=JSON.stringify([source,trackId]);
    if(active?.key===key&&!active.failed){
      active.trigger=trigger;
      if(active.id&&active.audio.paused)play(active);
      return;
    }
    dismiss();
    // Give each selection its own media events so delayed events from a replaced
    // track cannot change the transport or hide the current dock.
    const audio=document.createElement('audio');
    audio.id='audition-audio';
    audio.hidden=true;
    audio.preload='metadata';
    audio.volume=Number(volume.value)/100;
    document.getElementById('audition-audio').replaceWith(audio);
    const entry={key,source,trackId,audio,trigger,openExternal,id:null,title:'',artist:'',peaks:[],failed:false,
      cues:[],retryable:true,hasPlayed:false,openingExternal:false,waveformRequest:new AbortController()};
    active=entry;
    for(const event of ['play','loadedmetadata','durationchange']){
      audio.addEventListener(event,()=>{if(active===entry)render();});
    }
    audio.addEventListener('playing',()=>{
      if(active!==entry||entry.failed)return;
      showStatus('');
      render();
      if(!entry.hasPlayed){
        entry.hasPlayed=true;
        void updateWaveform(entry);
      }
    });
    audio.addEventListener('pause',()=>{
      if(active!==entry||entry.failed)return;
      showStatus('');
      render();
    });
    const waiting=()=>{
      if(active===entry&&!entry.failed&&!audio.paused&&audio.readyState<3){
        showStatus(entry.hasPlayed?'Buffering audio…':'Loading audio…');
      }
    };
    audio.addEventListener('waiting',waiting);
    audio.addEventListener('stalled',waiting);
    for(const event of ['timeupdate','seeked']){
      audio.addEventListener(event,()=>{if(active===entry)updateTime();});
    }
    audio.addEventListener('error',()=>{if(audio.error?.code!==1)void failMedia(entry,[3,4].includes(audio.error?.code));});
    audio.addEventListener('ended',()=>{if(active===entry)dismiss(true);});
    dock.hidden=false;
    root.dataset.auditionOpen='true';
    showStatus('Loading audio…');
    render();
    try{
      const data=await api(previewPath,{method:'POST',feedback:false,body:JSON.stringify({...source,track_id:trackId})});
      if(active!==entry){revoke(data.id);return;}
      if(typeof data.id!=='string'||!data.id)throw new Error('Missing preview id');
      entry.id=data.id;
      entry.title=data.title || data.filename || '';
      entry.artist=data.artist || '';
      entry.size=data.size;
      if(Array.isArray(data.cues))entry.cues=data.cues.slice(0,128).filter(cue=>
        Number.isFinite(cue?.seconds)&&cue.seconds>=0&&['hot','memory','cue'].includes(cue.kind));
      entry.url=previewPath+'/'+encodeURIComponent(entry.id);
      const unsupported=Object.hasOwn(undecodable,data.codec)&&typeof data.media_type==='string'
        &&!audio.canPlayType(data.media_type)?undecodable[data.codec]:'';
      if(unsupported){
        entry.retryable=false;
        fail(entry,unsupported);
        return;
      }
      audio.src=entry.url;
      render();
      play(entry);
    }catch(error){
      fail(entry,grantMessage(error));
    }
  }

  toggle.addEventListener('click',()=>{
    const entry=active;
    if(!entry)return;
    if(entry.failed){
      if(entry.retryable)void start(entry.source,entry.trackId,entry.trigger,entry.openExternal);
    }else if(entry.id){
      if(entry.audio.paused)play(entry);
      else entry.audio.pause();
    }
  });
  seek.addEventListener('input',()=>{
    if(active&&!seek.disabled)active.audio.currentTime=Number(seek.value);
  });
  waveform.addEventListener('click',event=>{
    if(!active||seek.disabled)return;
    const box=waveform.getBoundingClientRect();
    const fraction=Math.max(0,Math.min(1,(event.clientX-box.left)/box.width));
    active.audio.currentTime=active.audio.duration*fraction;
  });
  volume.addEventListener('input',()=>{
    if(active)active.audio.volume=Number(volume.value)/100;
  });
  external.addEventListener('click',async()=>{
    const entry=active;
    if(!entry||entry.openingExternal)return;
    entry.openingExternal=true;
    render();
    try{
      if(await entry.openExternal()&&active===entry)dismiss(true);
    }catch(error){
      if(active===entry)notify(error,true,external);
    }finally{
      entry.openingExternal=false;
      if(active===entry)render();
    }
  });
  close.addEventListener('click',()=>dismiss(true));
  window.addEventListener('pagehide',()=>dismiss());
  window.addEventListener('workbench-language',()=>{showStatus(statusKey);render(true);});

  function revealFocus(){
    const focused=document.activeElement;
    if(dock.hidden||!focused?.closest('main')||dock.contains(focused)||!focused.matches(':focus-visible'))return;
    const target=focused.getBoundingClientRect(),bar=dock.getBoundingClientRect();
    if(target.bottom>bar.top&&target.top<bar.bottom&&target.right>bar.left&&target.left<bar.right){
      focused.scrollIntoView({block:'nearest'});
    }
  }
  new ResizeObserver(()=>{
    if(dock.hidden)return;
    root.style.setProperty('--audition-dock-height',Math.ceil(dock.getBoundingClientRect().height)+'px');
    drawWaveform();
    revealFocus();
  }).observe(dock);
  document.addEventListener('focusin',()=>{if(!dock.hidden)requestAnimationFrame(revealFocus);});
  return {start};
})();
