/* Optional level overview, measured in the page for files the server does not measure.
   A small file of any format the browser can decode is decoded whole. An MP3 above those
   limits is sampled: short byte ranges spread over the file are decoded one by one, so the
   download stays within a fixed number of bytes whatever the length of the track. */
window.AuditionWaveform=(()=>{
  const bars=180,maxBytes=12*1024*1024,maxSeconds=600;
  // MP3 sampling: at most windows*windowBytes (2.8 MiB) plus a 10-byte tag header, 3 requests at a time.
  const windows=120,windowBytes=24*1024,inFlight=3;
  const kbps={3:[0,32,40,48,56,64,80,96,112,128,160,192,224,256,320],
    other:[0,8,16,24,32,40,48,56,64,80,96,112,128,144,160]};
  let pending=Promise.resolve();

  function rms(audio,start=0,end=audio.length){
    const step=Math.max(1,Math.floor((end-start)/128));
    let power=0,count=0;
    for(let channel=0;channel<audio.numberOfChannels;channel++){
      const samples=audio.getChannelData(channel);
      for(let frame=start;frame<end;frame+=step){power+=samples[frame]*samples[frame];count++;}
    }
    return count?Math.sqrt(power/count):0;
  }

  function normalise(result){
    const peak=Math.max(...result);
    return peak?result.map(level=>level/peak):result;
  }

  function levels(audio){
    return normalise(Array.from({length:bars},(_,index)=>
      rms(audio,Math.floor(audio.length*index/bars),Math.floor(audio.length*(index+1)/bars))));
  }

  async function decodeWhole(path,size,signal){
    const response=await fetch(path,{signal,cache:'no-store',credentials:'same-origin'});
    if(!response.ok || Number(response.headers.get('Content-Length'))!==size)return [];
    const data=await response.arrayBuffer();
    if(signal.aborted || data.byteLength!==size)return [];
    const audio=await new OfflineAudioContext(1,1,8000).decodeAudioData(data);
    if(signal.aborted || audio.duration>maxSeconds||audio.numberOfChannels>8)return [];
    return levels(audio);
  }

  // An MPEG audio Layer III frame header, or null.
  function frameHeader(bytes,at){
    if(at+4>bytes.length||bytes[at]!==0xff||(bytes[at+1]&0xe0)!==0xe0)return null;
    const version=(bytes[at+1]>>3)&3,layer=(bytes[at+1]>>1)&3,rate=bytes[at+2]>>4,sampling=(bytes[at+2]>>2)&3;
    if(version===1||layer!==1||rate===0||rate===15||sampling===3)return null;
    const hz=[44100,48000,32000][sampling]/(version===3?1:version===2?2:4);
    const bitrate=(version===3?kbps[3]:kbps.other)[rate]*1000;
    return {key:(bytes[at+1]&0x1e)<<8|(bytes[at+2]&0x0c),
      length:Math.floor((version===3?144:72)*bitrate/hz)+((bytes[at+2]>>1)&1)};
  }

  // The whole frames in a window that starts anywhere in the file: the first header that
  // another header follows, then every complete frame after it.
  function wholeFrames(bytes){
    for(let start=0;start+8<bytes.length;start++){
      const first=frameHeader(bytes,start);
      const second=first&&frameHeader(bytes,start+first.length);
      if(!second||second.key!==first.key)continue;
      let end=start;
      for(let frame=first;frame&&frame.key===first.key&&end+frame.length<=bytes.length;
        frame=frameHeader(bytes,end))end+=frame.length;
      return [start,end];
    }
    return null;
  }

  async function range(path,start,end,size,signal){
    const response=await fetch(path,{signal,cache:'no-store',credentials:'same-origin',
      headers:{Range:`bytes=${start}-${end}`}});
    if(response.status===206&&response.headers.get('Content-Range')===`bytes ${start}-${end}/${size}`){
      const data=await response.arrayBuffer();
      if(data.byteLength===end-start+1)return data;
      throw new Error('Short range');
    }
    // Never read a whole file when a range was asked for.
    void response.body?.cancel().catch(()=>{});
    if(response.status===503)return null;
    throw new Error('Ranges are unavailable');
  }

  async function sampleMp3(path,size,outer){
    const control=new AbortController(),signal=control.signal;
    const stop=()=>control.abort();
    outer.addEventListener('abort',stop,{once:true});
    try{
      // Skip an ID3v2 tag, which can hold megabytes of artwork, using the size in its header.
      const head=new Uint8Array(await range(path,0,9,size,signal)||[]);
      if(head.length!==10)return [];
      let audioStart=0;
      if(head[0]===0x49&&head[1]===0x44&&head[2]===0x33){
        audioStart=10+(head[6]<<21|head[7]<<14|head[8]<<7|head[9])+(head[5]&0x10?10:0);
      }
      const audioBytes=size-audioStart;
      const length=Math.min(windowBytes,Math.floor(audioBytes/windows));
      if(length<2048)return [];
      const context=new OfflineAudioContext(1,1,8000);
      const points=new Array(windows).fill(null);
      let next=0;
      async function measure(index){
        const start=audioStart+Math.floor((audioBytes-length)*index/(windows-1));
        const data=await range(path,start,start+length-1,size,signal);
        if(!data||signal.aborted)return;
        const frames=wholeFrames(new Uint8Array(data));
        if(!frames)return;
        try{
          const audio=await context.decodeAudioData(data.slice(...frames));
          if(audio.length&&audio.numberOfChannels<=8){
            points[index]=[(start-audioStart+(frames[0]+frames[1])/2)/audioBytes,rms(audio)];
          }
        }catch{
          // A window that does not decode is left out; its neighbours fill the gap.
        }
      }
      const worker=async()=>{while(next<windows&&!signal.aborted)await measure(next++);};
      await Promise.all(Array.from({length:inFlight},worker));
      const measured=points.filter(Boolean);
      if(signal.aborted||measured.length<Math.min(8,windows/4))return [];
      // Each bar takes the level at its time, between the two nearest windows.
      let at=0;
      return normalise(Array.from({length:bars},(_,index)=>{
        const position=(index+.5)/bars;
        while(at<measured.length-1&&measured[at+1][0]<=position)at++;
        const [x0,y0]=measured[at],[x1,y1]=measured[Math.min(at+1,measured.length-1)];
        if(position<=x0||x1<=x0)return y0;
        if(position>=x1)return y1;
        return y0+(y1-y0)*(position-x0)/(x1-x0);
      }));
    }catch{
      control.abort();
      return [];
    }finally{
      outer.removeEventListener('abort',stop);
    }
  }

  function read(path,duration,size,signal,mediaType=''){
    if(!/^[\/]api\/playback\/preview\/[a-f0-9]{48}$/.test(path) ||
      !Number.isFinite(duration) || duration<=0 ||
      !Number.isSafeInteger(size) || size<=0 ||
      typeof OfflineAudioContext!=='function')return Promise.resolve([]);
    const whole=size<=maxBytes&&duration<=maxSeconds;
    if(!whole&&mediaType!=='audio/mpeg')return Promise.resolve([]);

    // A track change aborts the download. If decoding has started, let it
    // finish before taking the latest request so quick clicks stay bounded.
    const task=pending.then(()=>{
      if(signal.aborted)return [];
      return whole?decodeWhole(path,size,signal):sampleMp3(path,size,signal);
    }).catch(()=>[]);
    pending=task;
    return task;
  }

  return {read};
})();
