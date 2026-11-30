/* One active local preview, shared across Workbench views. */
window.TrackAudition=(()=>{
  const dock=document.getElementById('audition-dock');
  const elements=Object.fromEntries(
    ['audio','title','artist','toggle','seek','volume','time','status','waveform','external','close']
      .map(name=>[name,document.getElementById('audition-'+name)])
  );
  const {title,artist,toggle,seek,volume,time,status,waveform,external,close}=elements;
  const root=document.documentElement;
  const previewPath='/api/playback/preview';
  const t=(key,params)=>I18n.t(key,params);
  let active=null;
  let statusKey='';

  function showStatus(key){
    statusKey=key;
    status.textContent=key?t(key):'';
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

  function render(){
    if(!active)return;
    title.textContent=active.title || t('Track audition');
    title.title=active.title || '';
    artist.textContent=active.artist;
    artist.title=active.artist;
    artist.hidden=!active.artist;
    const {audio,failed}=active;
    I18n.text(toggle,audio.paused?'Play':'Pause');
    toggle.disabled=!active.id||(failed&&audio.paused);
    seek.disabled=failed||!Number.isFinite(audio.duration)||audio.duration<=0;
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

  function failed(entry){
    if(active!==entry||entry.failed)return;
    entry.failed=true;
    entry.waveformRequest.abort();
    showStatus('Audio preview unavailable');
    render();
  }

  function play(entry){
    entry.audio.play().then(()=>{
      if(active===entry&&!entry.failed)showStatus('');
    }).catch(error=>{
      if(active!==entry||error.name==='AbortError')return;
      if(error.name==='NotAllowedError')showStatus('Press Play to start audio');
      else failed(entry);
    });
  }

  function usablePeaks(peaks){
    return Array.isArray(peaks)&&peaks.length<=4096
      &&peaks.every(value=>Number.isFinite(value)&&value>=0&&value<=1)?peaks:[];
  }

  async function updateWaveform(entry,data,url,metadata){
    const signal=entry.waveformRequest.signal;
    let peaks=[];
    try{
      const result=await api(url+'/waveform',{feedback:false,signal});
      peaks=usablePeaks(result.peaks);
    }catch{
      if(signal.aborted)return;
    }
    if(!peaks.length&&window.AuditionWaveform){
      await metadata;
      if(signal.aborted||active!==entry)return;
      try{
        peaks=usablePeaks(await window.AuditionWaveform.read(url,entry.audio.duration,data.size,signal));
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
    const entry={key,audio,trigger,openExternal,id:null,title:'',artist:'',peaks:[],failed:false,
      openingExternal:false,waveformRequest:new AbortController()};
    active=entry;
    for(const event of ['play','playing','pause','loadedmetadata','durationchange']){
      audio.addEventListener(event,()=>{if(active===entry)render();});
    }
    for(const event of ['timeupdate','seeked']){
      audio.addEventListener(event,()=>{if(active===entry)updateTime();});
    }
    audio.addEventListener('error',()=>failed(entry));
    audio.addEventListener('ended',()=>{if(active===entry)dismiss(true);});
    const metadata=new Promise(resolve=>{
      audio.addEventListener('loadedmetadata',resolve,{once:true});
      entry.waveformRequest.signal.addEventListener('abort',resolve,{once:true});
    });
    dock.hidden=false;
    root.dataset.auditionOpen='true';
    showStatus('Loading');
    render();
    try{
      const data=await api(previewPath,{method:'POST',feedback:false,body:JSON.stringify({...source,track_id:trackId})});
      if(active!==entry){revoke(data.id);return;}
      if(typeof data.id!=='string'||!data.id)throw new Error('Missing preview id');
      entry.id=data.id;
      entry.title=data.title || data.filename || '';
      entry.artist=data.artist || '';
      const url=previewPath+'/'+encodeURIComponent(entry.id);
      audio.src=url;
      render();
      play(entry);
      void updateWaveform(entry,data,url,metadata);
    }catch{
      failed(entry);
    }
  }

  toggle.addEventListener('click',()=>{
    if(!active?.id)return;
    if(!active.audio.paused)active.audio.pause();
    else if(!active.failed)play(active);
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
  window.addEventListener('workbench-language',()=>{showStatus(statusKey);render();});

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
