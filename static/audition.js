/* One active local preview, shared across Workbench views. */
window.TrackAudition=(()=>{
  const dock=document.getElementById('audition-dock');
  const elements=Object.fromEntries(
    ['audio','title','artist','toggle','seek','volume','time','status','waveform','waveform-note','waveform-measuring',
      'waveform-live','cues','cue-summary','external','close','fallback','cause','fallback-open','fallback-reveal',
      'fallback-retry','fallback-ffmpeg','fallback-check']
      .map(name=>[name,document.getElementById('audition-'+name)])
  );
  const {title,artist,toggle,seek,volume,time,status,waveform,cues,external,close}=elements;
  const cueSummary=elements['cue-summary'],waveformNote=elements['waveform-note'];
  const waveformMeasuring=elements['waveform-measuring'],waveformLive=elements['waveform-live'];
  const {fallback,cause:causeNote}=elements;
  const fallbackOpen=elements['fallback-open'],fallbackReveal=elements['fallback-reveal'];
  const fallbackRetry=elements['fallback-retry'],fallbackFfmpeg=elements['fallback-ffmpeg'],fallbackCheck=elements['fallback-check'];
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
  // say so at once instead of waiting for a decode failure, unless an FFmpeg
  // installed on this computer can decode the file for the player.
  const undecodable={
    alac:'Apple Lossless (ALAC) cannot be played in this browser. Safari can play it, or open it in your default media player.',
    wma:'Windows Media Audio cannot be played in a browser. Open it in your default media player.',
    aifc:'This AIFF-C encoding cannot be played in this browser. Safari may play it, or open it in your default media player.'
  };
  // How long a file the browser was given may take to report its length or an error, in milliseconds.
  // Browser checks set window.auditionLoadTimeout to wait less. A value setTimeout cannot hold would fire at once.
  const loadTimeout=()=>{
    const value=Number(window.auditionLoadTimeout);
    return Number.isFinite(value)&&value>0&&value<=2147483647?value:10000;
  };
  let active=null;
  let statusKey='';

  // Says politely, without moving focus, how the wait for a waveform ended.
  function announceWaveform(key){
    waveformLive.textContent=key?t(key):'';
  }

  function showStatus(key){
    statusKey=key;
    const message=key?t(key):'';
    if(status.textContent!==message)status.textContent=message;
  }

  // #280: why the browser could not play the file, from what the server read of it.
  function failureCause(entry){
    if(entry.recordedLength===0)return ['rekordbox could not read this file either. It may be damaged, incomplete or not audio.'];
    if(entry.content==='other'){
      const suffix=(String(entry.filename||'').match(/\.[^.]+$/u)||[''])[0];
      return ['This file holds {format} audio although its name ends in {suffix}. Rename or replace it.',{format:entry.contentFormat,suffix}];
    }
    if(entry.content==='unknown')return ['This file does not look like audio. It may be damaged or incomplete.'];
    return null;
  }

  function renderCause(){
    const reason=active?.fallback?failureCause(active):null;
    causeNote.hidden=!reason;
    causeNote.textContent=reason?t(...reason):'';
  }

  // After a failure every way to the file stays in reach: open it, show it in its folder, retry, or set up FFmpeg.
  function showFallback(entry){
    if(active!==entry)return;
    entry.fallback=true;
    renderCause();
    fallbackRetry.hidden=!entry.retryable;
    fallbackFfmpeg.hidden=entry.decoder;
    fallback.hidden=false;
    render();
    const focus=document.activeElement;
    if(!focus||focus===document.body||focus===entry.trigger||dock.contains(focus))fallbackOpen.focus({preventScroll:true});
    // The list remembers the failure, so its Play button opens the file next time (playback.js).
    document.dispatchEvent(new CustomEvent('workbench-audition-failed',{detail:{source:entry.source,trackId:entry.trackId}}));
  }

  function hideFallback(){
    fallback.hidden=true;
    causeNote.hidden=true;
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
    // Say so once it is known that a track has no waveform, so the time line is not read as one.
    waveformNote.hidden=!active?.waveformKnown||!waveform.hidden;
    // While the waveform is read or measured, the row says so in the same place, so an empty row is not
    // taken for a track without a waveform.
    waveformMeasuring.hidden=!active?.measuringWaveform||active.failed||!waveform.hidden;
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

  // The filled part of the seek track, for browsers without a pseudo-element for it.
  function fillSeek(){
    seek.style.setProperty('--audition-seek-progress',String(Number(seek.value)/Number(seek.max)||0));
  }

  function updateTime(){
    const audio=active?.audio;
    const dur=Number.isFinite(audio?.duration)?audio.duration:0;
    const now=audio?.currentTime || 0;
    seek.max=String(dur||1);
    seek.value=String(now);
    fillSeek();
    time.textContent=clock(now)+' / '+clock(dur);
    seek.setAttribute('aria-valuetext',t('{elapsed} of {duration}',{elapsed:clock(now),duration:clock(dur)}));
    drawWaveform();
  }

  // A cue's own colour gets a black or white outline and letter, whichever stands out from it,
  // so it shows on light and dark themes and over the waveform. Letters and shapes carry the meaning.
  function cueInk(color){
    const [r,g,b]=[1,3,5].map(at=>{
      const value=parseInt(color.slice(at,at+2),16)/255;
      return value<=.04045?value/12.92:((value+.055)/1.055)**2.4;
    });
    return .2126*r+.7152*g+.0722*b>.18?'#000':'#fff';
  }

  function cueLabel(cue,duration){
    const name=cue.kind==='hot'?cue.letter?t('Hot cue {letter}',{letter:cue.letter}):t('Hot cue')
      :t(cue.kind==='memory'?'Memory cue':'Cue point');
    const time=clock(cue.seconds);
    const description=cue.end===undefined?t('{cue} at {time}',{cue:name,time})
      :t('{cue} at {time}, loop to {end}',{cue:name,time,end:clock(Math.min(cue.end,duration))});
    return cue.name?t('{description}: {name}',{description,name:cue.name}):description;
  }

  function cueShape(){
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 12 10');
    svg.setAttribute('aria-hidden','true');
    const path=document.createElementNS(svg.namespaceURI,'path');
    path.setAttribute('d','M6 1 11 9H1Z');
    svg.append(path);
    return svg;
  }

  function cueButtons(){
    return [...cues.querySelectorAll('.audition-cue')];
  }

  // Places marks wanted at the given pixel positions at least `gap` apart, inside 0 to width, in the same
  // order and as close to their positions as possible: marks that would overlap form a run centred
  // on their positions, and a run that meets the next one or an edge joins it or moves inward.
  function spreadPositions(wanted,width,gap){
    const runs=[];
    for(const x of wanted){
      let run={count:1,sum:x};
      for(;;){
        run.start=Math.max(0,Math.min(run.sum/run.count-gap*(run.count-1)/2,width-gap*(run.count-1)));
        const previous=runs.at(-1);
        if(!previous||previous.start+gap*previous.count<=run.start+.001)break;
        runs.pop();
        run={count:previous.count+run.count,sum:previous.sum+run.sum};
      }
      runs.push(run);
    }
    return runs.flatMap(run=>Array.from({length:run.count},(_,index)=>run.start+index*gap));
  }

  // Cues closer together than a click target keep their own flag or triangle. The hot cue line stays at
  // the cue's time and the flag moves aside, joined to the line; a memory cue's triangle moves along the
  // bottom edge, joined to a tick at its time. Each row keeps 24 px between targets where it has room; the
  // rows are spread separately because hot cue targets fill the top 24 px of the layer and the others the bottom.
  function spreadCues(){
    const entry=active,width=cues.getBoundingClientRect().width,duration=entry?.cueDuration;
    if(!width||!duration||!entry.visibleCues)return;
    const buttons=cueButtons(),leads=cues.querySelectorAll('.audition-cue-lead');
    for(const hot of [true,false]){
      const row=buttons.filter(button=>(button.dataset.kind==='hot')===hot).map(button=>({button,
        x:width*Math.min(entry.visibleCues[Number(button.dataset.index)].seconds,duration)/duration}))
        .sort((a,b)=>a.x-b.x);
      const gap=row.length>1?Math.min(24,width/(row.length-1)):0;
      spreadPositions(row.map(mark=>mark.x),width,gap).forEach((x,index)=>{
        const {button}=row[index],shift=x-row[index].x,lead=leads[Number(button.dataset.index)];
        for(const node of [button,lead]){
          node.style.setProperty('--cue-shift',shift.toFixed(2)+'px');
          node.toggleAttribute('data-shifted',Math.abs(shift)>=.5);
        }
      });
    }
  }

  function renderCues(entry,duration,force=false){
    if(!force&&entry.cueDuration===duration)return;
    entry.cueDuration=duration;
    const visible=entry.visibleCues=duration>0?entry.cues.filter(cue=>cue.seconds<=duration):[];
    const focused=cueButtons().indexOf(document.activeElement);
    const at=value=>(100*Math.min(value,duration)/duration)+'%';
    const loops=visible.filter(cue=>cue.end!==undefined).map(cue=>{
      const span=document.createElement('span');
      span.className='audition-loop';
      span.style.setProperty('--cue-position',at(cue.seconds));
      span.style.setProperty('--cue-width',(100*(Math.min(cue.end,duration)-cue.seconds)/duration)+'%');
      if(cue.color)span.style.setProperty('--cue-color',cue.color);
      return span;
    });
    const colour=(node,cue)=>{
      if(!cue.color)return;
      node.style.setProperty('--cue-color',cue.color);
      node.style.setProperty('--cue-ink',cueInk(cue.color));
    };
    // Hot cue lines, and the bars that join a moved flag or triangle to its time, are drawn under every
    // flag, so a moved flag is never crossed by another cue's line or bar.
    const mark=(cue,index,className)=>{
      const node=document.createElement('span');
      node.className=className;
      node.dataset.index=String(index);
      node.dataset.kind=cue.kind;
      node.style.setProperty('--cue-position',at(cue.seconds));
      colour(node,cue);
      return node;
    };
    const lines=visible.flatMap((cue,index)=>cue.kind==='hot'?[mark(cue,index,'audition-cue-line')]:[]);
    const leads=visible.map((cue,index)=>mark(cue,index,'audition-cue-lead'));
    entry.cueFocus=Math.min(entry.cueFocus||0,Math.max(0,visible.length-1));
    const markers=visible.map((cue,index)=>{
      const marker=document.createElement('button');
      marker.type='button';
      marker.className='audition-cue';
      marker.dataset.kind=cue.kind;
      marker.dataset.index=String(index);
      // Positions use the left-to-right layer; the name and tooltip follow the page direction.
      marker.dir=root.dir==='rtl'?'rtl':'ltr';
      marker.tabIndex=index===entry.cueFocus?0:-1;
      marker.setAttribute('aria-keyshortcuts','[ ]');
      marker.style.setProperty('--cue-position',at(cue.seconds));
      colour(marker,cue);
      const label=cueLabel(cue,duration);
      marker.setAttribute('aria-label',label);
      marker.title=label;
      if(cue.kind==='hot'){
        const flag=document.createElement('span');
        flag.className='audition-cue-flag';
        flag.setAttribute('aria-hidden','true');
        flag.textContent=cue.letter||'';
        marker.append(flag);
      }else{
        marker.append(cueShape());
      }
      return marker;
    });
    cues.replaceChildren(...loops,...lines,...leads,...markers);
    cues.hidden=!markers.length;
    spreadCues();
    if(markers.length)seek.setAttribute('aria-keyshortcuts','[ ]');
    else seek.removeAttribute('aria-keyshortcuts');
    if(focused>=0)markers[Math.min(focused,markers.length-1)]?.focus({preventScroll:true});
    const positions=visible.slice(0,12).map(cue=>cue.kind==='hot'&&cue.letter
      ?t('{time} (hot cue {letter})',{time:clock(cue.seconds),letter:cue.letter}):clock(cue.seconds)).join(', ');
    cueSummary.textContent=positions
      ?t('Cue points at {positions}. Press [ or ] to jump to the previous or next cue.',{positions}):'';
  }

  function jumpToCue(index,{focus=false}={}){
    const entry=active,cue=entry?.visibleCues?.[index];
    if(!cue||seek.disabled)return;
    entry.audio.currentTime=cue.seconds;
    entry.cueFocus=index;
    const buttons=cueButtons();
    buttons.forEach((button,at)=>{button.tabIndex=at===index?0:-1;});
    if(focus)buttons[index]?.focus();
    updateTime();
  }

  // [ and ] move to the previous or next cue while focus is in the dock. On a layout where those keys
  // type a letter, such as Arabic, the same physical keys work. AltGr types brackets on many layouts.
  function cueStep(event){
    if(event.isComposing||event.keyCode===229||event.metaKey)return 0;
    if((event.ctrlKey||event.altKey)&&!event.getModifierState?.('AltGraph'))return 0;
    if(event.key==='[')return -1;
    if(event.key===']')return 1;
    if(/^[\x20-\x7e]$/.test(event.key)||!/^Bracket(Left|Right)$/.test(event.code))return 0;
    return event.code==='BracketLeft'?-1:1;
  }

  function render(forceCueLabels=false){
    if(!active)return;
    const name=active.title || t('Track audition');
    const canEdit=Boolean(active.id && active.detailsSource);
    const editorLabel=canEdit?t('Metadata editor')+': '+name:'';
    if(title.textContent!==name)title.textContent=name;
    title.disabled=!canEdit;
    if(editorLabel)title.setAttribute('aria-label',editorLabel);
    else title.removeAttribute('aria-label');
    title.title=editorLabel || active.title || '';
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
    waveform.parentElement.toggleAttribute('data-cues',active.cues.length>0);
    renderCues(active,duration,forceCueLabels);
    external.setAttribute('aria-disabled',String(active.openingExternal));
    fallbackOpen.setAttribute('aria-disabled',String(active.openingExternal));
    fallbackOpen.setAttribute('aria-busy',String(active.openingExternal));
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
    unwatch(entry);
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
    announceWaveform('');
    hideFallback();
    if(restoreFocus&&heldFocus){
      const target=entry.trigger?.getClientRects().length&&!entry.trigger.disabled
        ?entry.trigger:document.querySelector('.nav[aria-current="page"]');
      target?.focus({preventScroll:true});
    }
  }

  function fail(entry,key='Audio preview unavailable'){
    if(active!==entry||entry.failed)return false;
    entry.failed=true;
    unwatch(entry);
    entry.waveformRequest.abort();
    entry.audio.pause();
    showStatus(key);
    render();
    return true;
  }

  function unwatch(entry){
    clearTimeout(entry.watchdog);
    entry.watchdog=0;
  }

  // Some engines neither play a file they cannot decode nor report an error, and never settle play().
  // A file that gives neither its length nor an error in time is taken as one the browser cannot decode:
  // with FFmpeg the player tries FFmpeg's output, without it the bar says the browser could not decode it.
  // Each piece of the file that arrives starts the wait again, so a slow disk or network folder is not taken
  // for a failure. FFmpeg's output is not watched: every browser decodes it, and the server bounds its waits.
  function watch(entry){
    unwatch(entry);
    if(active!==entry||entry.failed||entry.decoded||entry.audio.readyState>=1)return;
    const stream=entry.stream;
    entry.watchdog=setTimeout(()=>{
      entry.watchdog=0;
      if(active===entry&&!entry.failed&&entry.audio.readyState<1)void failMedia(entry,true,stream,true);
    },loadTimeout());
  }

  // Play the file as WAV decoded by FFmpeg on this computer, through the same grant.
  function playDecoded(entry){
    unwatch(entry);
    entry.decoded=true;
    entry.stream=entry.url+'/decoded';
    entry.audio.src=entry.stream;
    render();
    play(entry);
  }

  // MediaError cannot distinguish a refused URL from an unsupported codec.
  // Read headers once after a failure, without requesting more audio bytes.
  async function headers(entry){
    const probe=entry.probe=new AbortController(),timeout=setTimeout(()=>probe.abort(),3000);
    try{
      const response=await fetch(entry.stream,{method:'HEAD',cache:'no-store',credentials:'same-origin',signal:probe.signal});
      return active===entry&&!probe.signal.aborted?response:null;
    }catch{
      return null;
    }finally{
      clearTimeout(timeout);
      if(entry.probe===probe)entry.probe=null;
    }
  }

  // ``waited``: the browser reported nothing in time. That is no proof that it cannot decode the file.
  async function failMedia(entry,decodeFailed,stream=entry.stream,waited=false){
    // A failure of a source the player has already replaced, or one already being examined, changes nothing.
    if(active!==entry||stream!==entry.stream||entry.examining===stream)return;
    let response=null;
    if(decodeFailed&&entry.decoder&&!entry.decoded&&!entry.failed){
      // The server still serves the file and the browser could not decode it: let FFmpeg decode it once
      // before reporting a failure. A refused stream is reported below as before.
      entry.examining=stream;
      response=await headers(entry);
      if(active!==entry||entry.failed||stream!==entry.stream)return;
      entry.examining='';
      if(response?.ok){
        playDecoded(entry);
        return;
      }
    }
    if(!fail(entry)||!entry.stream)return;
    response=response||await headers(entry);
    if(!response||active!==entry)return;
    if([403,404,410].includes(response.status)){
      showStatus('This preview expired or the audio file changed. Retry the preview.');
    }else if(entry.decoded?response.status===415:response.ok&&decodeFailed){
      // Every browser decodes FFmpeg's WAV: only a 415 says that FFmpeg cannot read the file either. Any other
      // failure of the decoded stream, such as a 503 while all FFmpeg processes are busy, stays retryable.
      // After a wait that ran out, Retry stays too: the file may only have been slow to arrive, such as from
      // a network folder that was still waking up.
      entry.retryable=waited;
      showStatus('This browser could not decode the audio. Open it in your default media player.');
      showFallback(entry);
    }
  }

  function grantMessage(error){
    if(![400,404,409].includes(Activity.responseStatus(error)))return 'Audio preview unavailable';
    return grantMessages.find(key=>error.message===t(key))||'Audio preview unavailable';
  }

  function play(entry){
    if(!entry.hasPlayed||entry.audio.readyState<3)showStatus('Loading audio…');
    const stream=entry.stream;
    watch(entry);
    entry.audio.play().catch(error=>{
      if(active!==entry||entry.failed||error.name==='AbortError')return;
      if(error.name==='NotAllowedError'){
        // Some browsers load nothing until Play is pressed: wait for it.
        if(stream===entry.stream)unwatch(entry);
        showStatus('Press Play to start audio');
      }else void failMedia(entry,error.name==='NotSupportedError',stream);
    });
  }

  function usablePeaks(peaks){
    return Array.isArray(peaks)&&peaks.length<=4096
      &&peaks.every(value=>Number.isFinite(value)&&value>=0&&value<=1)?peaks:[];
  }

  async function updateWaveform(entry){
    entry.measuringWaveform=true;
    drawWaveform();
    try{
      await measureWaveform(entry);
    }finally{
      entry.measuringWaveform=false;
      if(active===entry)drawWaveform();
    }
  }

  async function measureWaveform(entry){
    const {url,size,stream,mediaType}=entry,signal=entry.waveformRequest.signal;
    let peaks=[];
    try{
      const result=await api(stream+'/waveform',{feedback:false,signal});
      peaks=usablePeaks(result.peaks);
    }catch{
      if(signal.aborted)return;
    }
    // The page measures what it can itself first: a file within the limits of a whole decode, or an MP3
    // of any size, sampled from short byte ranges. It is quicker than FFmpeg and keeps FFmpeg free.
    // The browser cannot decode a file that FFmpeg decodes, so the page never measures that one.
    const pageReads=!entry.decoded&&Boolean(window.AuditionWaveform?.canRead?.(url,entry.audio.duration,size,mediaType));
    if(!peaks.length&&pageReads){
      if(signal.aborted||active!==entry)return;
      try{
        peaks=usablePeaks(await window.AuditionWaveform.read(url,entry.audio.duration,size,signal,mediaType));
      }catch{
        if(signal.aborted)return;
      }
    }
    // With FFmpeg on this computer, the server measures every other file FFmpeg reads, and any file the
    // page gave no levels for.
    if(!peaks.length&&entry.decoder&&!entry.decoded){
      if(signal.aborted||active!==entry)return;
      try{
        const result=await api(url+'/decoded/waveform',{feedback:false,signal});
        peaks=usablePeaks(result.peaks);
      }catch{
        if(signal.aborted)return;
      }
    }
    if(signal.aborted||active!==entry)return;
    entry.peaks=peaks;
    entry.waveformKnown=true;
    announceWaveform(peaks.length?'Waveform ready':'No waveform for this file');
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
    // Bind metadata to the preview's original identity, not the library currently on screen.
    const detailsSource=!trackId?'':source.workspace?'session:'+source.workspace:
      source.snapshot?.startsWith('capture:')?source.snapshot:source.snapshot?'snapshot:'+source.snapshot:'';
    const entry={key,source,trackId,detailsSource,audio,trigger,openExternal,id:null,title:'',artist:'',peaks:[],waveformKnown:false,
      measuringWaveform:false,failed:false,cues:[],retryable:true,hasPlayed:false,openingExternal:false,decoder:false,
      decoded:false,watchdog:0,waveformRequest:new AbortController()};
    active=entry;
    for(const event of ['play','loadedmetadata','durationchange']){
      audio.addEventListener(event,()=>{if(active===entry)render();});
    }
    audio.addEventListener('loadedmetadata',()=>unwatch(entry));
    // Arriving audio, or a new load, gives a file that is still loading the full wait again.
    for(const event of ['loadstart','progress']){
      audio.addEventListener(event,()=>{if(entry.watchdog)watch(entry);});
    }
    audio.addEventListener('playing',()=>{
      if(active!==entry||entry.failed)return;
      if(!entry.hasPlayed)document.dispatchEvent(new CustomEvent('workbench-audition-played',{detail:{source:entry.source,trackId:entry.trackId}}));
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
      entry.mediaType=typeof data.media_type==='string'?data.media_type:'';
      if(Array.isArray(data.cues))entry.cues=data.cues.slice(0,128).filter(cue=>
        Number.isFinite(cue?.seconds)&&cue.seconds>=0&&['hot','memory','cue'].includes(cue.kind)).map(cue=>({
        seconds:cue.seconds,kind:cue.kind,
        letter:cue.kind==='hot'&&/^[A-P]$/.test(cue.letter)?cue.letter:'',
        color:typeof cue.color==='string'&&/^#[0-9a-f]{6}$/i.test(cue.color)?cue.color:'',
        name:typeof cue.name==='string'?Array.from(cue.name).slice(0,40).join(''):'',
        end:Number.isFinite(cue.end)&&cue.end>cue.seconds?cue.end:undefined
      }));
      entry.url=entry.stream=previewPath+'/'+encodeURIComponent(entry.id);
      entry.decoder=data.decoder==='ffmpeg';
      entry.filename=typeof data.filename==='string'?data.filename:'';
      entry.content=typeof data.content==='string'?data.content:'';
      entry.contentFormat=typeof data.content_format==='string'?data.content_format:'';
      entry.recordedLength=Number.isFinite(data.recorded_length)?data.recorded_length:null;
      // A file type this browser says it cannot play goes to FFmpeg at once, whatever its format.
      const playable=typeof data.media_type!=='string'||Boolean(audio.canPlayType(data.media_type));
      if(!playable&&entry.decoder){
        playDecoded(entry);
        return;
      }
      const unsupported=!playable&&Object.hasOwn(undecodable,data.codec)?undecodable[data.codec]:'';
      if(unsupported){
        entry.retryable=false;
        fail(entry,unsupported);
        showFallback(entry);
        return;
      }
      audio.src=entry.url;
      render();
      play(entry);
    }catch(error){
      const message=grantMessage(error);
      fail(entry,message);
      // A file in a synced folder or not local to the page can still open in the default player.
      if(message==='In-app preview requires locally available audio outside synced folders'){
        entry.retryable=false;
        showFallback(entry);
      }
    }
  }

  title.addEventListener('click',event=>{
    const entry=active;
    if(!entry?.id || !entry.detailsSource)return;
    title.focus({preventScroll:true});
    void wrap(()=>openTrackDetailsFromSource(entry.detailsSource,entry.trackId))(event);
  });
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
    fillSeek();
    if(active&&!seek.disabled)active.audio.currentTime=Number(seek.value);
  });
  cues.addEventListener('click',event=>{
    const marker=event.target.closest?.('.audition-cue');
    if(marker)jumpToCue(Number(marker.dataset.index),{focus:true});
  });
  // One cue button is in the tab order; arrow keys, Home and End move between cues in time order.
  cues.addEventListener('keydown',event=>{
    const buttons=cueButtons(),at=buttons.indexOf(event.target);
    const step={ArrowRight:1,ArrowDown:1,ArrowLeft:-1,ArrowUp:-1}[event.key];
    const next=step?at+step:event.key==='Home'?0:event.key==='End'?buttons.length-1:-1;
    if(at<0||next<0||next>=buttons.length||event.altKey||event.ctrlKey||event.metaKey)return;
    event.preventDefault();
    if(active)active.cueFocus=next;
    buttons.forEach((button,index)=>{button.tabIndex=index===next?0:-1;});
    buttons[next].focus();
  });
  dock.addEventListener('keydown',event=>{
    const step=cueStep(event),entry=active;
    if(!step||!entry?.visibleCues?.length||seek.disabled)return;
    const target=event.target;
    if(target.isContentEditable||target.closest?.('textarea,select,input:not([type=range]):not([type=button]):not([type=checkbox])'))return;
    event.preventDefault();
    const now=entry.audio.currentTime,list=entry.visibleCues;
    // While playing, [ within a moment of a cue goes back past it, as on a deck.
    const index=step>0?list.findIndex(cue=>cue.seconds>now+.01)
      :list.findLastIndex(cue=>cue.seconds<now-(entry.audio.paused?.01:.75));
    if(index>=0)jumpToCue(index,{focus:cues.contains(target)});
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
  external.addEventListener('click',()=>void openFromBar(external));
  async function openFromBar(button){
    const entry=active;
    if(!entry||entry.openingExternal)return;
    entry.openingExternal=true;
    render();
    try{
      if(await entry.openExternal()&&active===entry)dismiss(true);
    }catch(error){
      if(active===entry)notify(error,true,button);
    }finally{
      entry.openingExternal=false;
      if(active===entry)render();
    }
  }
  fallbackOpen.addEventListener('click',()=>void openFromBar(fallbackOpen));
  fallbackReveal.addEventListener('click',async()=>{
    const entry=active;
    if(!entry)return;
    try{
      await api('/api/playback/reveal',{method:'POST',feedback:false,body:JSON.stringify({...entry.source,track_id:entry.trackId})});
      notify(t('Shown in your file manager'));
    }catch(error){
      if(active===entry)notify(error,true,fallbackReveal);
    }
  });
  fallbackRetry.addEventListener('click',()=>{
    const entry=active;
    if(entry?.failed&&entry.retryable)void start(entry.source,entry.trackId,entry.trigger,entry.openExternal);
  });
  fallbackCheck.addEventListener('click',async()=>{
    const entry=active;
    if(!entry)return;
    fallbackCheck.disabled=true;
    try{
      const {found}=await api('/api/playback/ffmpeg',{method:'POST',feedback:false,body:'{}'});
      if(active!==entry)return;
      if(found)void start(entry.source,entry.trackId,entry.trigger,entry.openExternal);
      else notify(t('FFmpeg was not found. Install it, then check again.'),true,fallbackCheck);
    }catch(error){
      if(active===entry)notify(error,true,fallbackCheck);
    }finally{
      fallbackCheck.disabled=false;
    }
  });
  close.addEventListener('click',()=>dismiss(true));
  window.addEventListener('pagehide',()=>dismiss());
  window.addEventListener('workbench-language',()=>{
    showStatus(statusKey);
    renderCause();
    announceWaveform('');
    render(true);
  });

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
  new ResizeObserver(spreadCues).observe(cues);
  document.addEventListener('focusin',()=>{if(!dock.hidden)requestAnimationFrame(revealFocus);});
  return {start};
})();
