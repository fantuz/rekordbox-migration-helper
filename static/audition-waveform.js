/* Optional level overview, measured in the page for files the server does not measure as WAV or AIFF.
   With FFmpeg, the page still goes first; FFmpeg measures the files that canRead rejects
   and those that read gives no levels for.
   A small file of any format the browser can decode is decoded whole. An MP3 above those
   limits is sampled: short byte ranges spread over the track's time are decoded one by one, so
   the download stays within a fixed number of bytes whatever the length of the track. */
window.AuditionWaveform=(()=>{
  const bars=180,maxBytes=12*1024*1024,maxSeconds=600;
  // MP3 sampling: at most windows*windowBytes (2.8 MiB), plus up to two headBytes reads for the
  // ID3v2 tag size and the first audio frame and one tailBytes read for trailing tags, 3 requests at a time.
  const windows=120,windowBytes=24*1024,inFlight=3,headBytes=4096,tailBytes=160;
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
    return {key:(bytes[at+1]&0x1e)<<8|(bytes[at+2]&0x0c),mpeg1:version===3,mono:bytes[at+3]>>6===3,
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

  const text=(bytes,at)=>String.fromCharCode(...bytes.subarray(at,at+4));
  const u32=(bytes,at)=>(bytes[at]<<24|bytes[at+1]<<16|bytes[at+2]<<8|bytes[at+3])>>>0;
  const u16=(bytes,at)=>bytes[at]<<8|bytes[at+1];
  const le32=(bytes,at)=>u32(Uint8Array.of(bytes[at+3],bytes[at+2],bytes[at+1],bytes[at]),0);

  // Where each time in the track lies in its audio bytes, as [time fraction, byte offset] points
  // from [0,0] to [1,audio end], read from the Xing, Info or VBRI header that encoders write in
  // the first frame. A variable bitrate spends few bytes on quiet passages, so a byte position is
  // not a time. Without a table the bytes are taken to be spread evenly over the time. Null when
  // the first frame has no header that gives the end of the audio.
  function timeTable(bytes,at,frame){
    const xing=at+4+(frame.mpeg1?(frame.mono?17:32):(frame.mono?9:17));
    if(['Xing','Info'].includes(text(bytes,xing))&&xing+8<=bytes.length){
      const flags=u32(bytes,xing+4);
      let field=xing+8+(flags&1?4:0);
      if(!(flags&2)||field+4>bytes.length)return null;
      const end=u32(bytes,field);
      field+=4;
      if(!(flags&4)||field+100>bytes.length)return [[0,0],[1,end]];
      let last=0;
      return Array.from({length:101},(_,index)=>
        [index/100,last=index<100?Math.max(last,bytes[field+index]/256*end):end]);
    }
    const vbri=at+36;
    if(text(bytes,vbri)==='VBRI'&&vbri+26<=bytes.length){
      const end=u32(bytes,vbri+10),frames=u32(bytes,vbri+14),entries=u16(bytes,vbri+18);
      const scale=u16(bytes,vbri+20),width=u16(bytes,vbri+22),perEntry=u16(bytes,vbri+24);
      if(!entries||!frames||width<1||width>4||vbri+26+entries*width>bytes.length)return [[0,0],[1,end]];
      const points=[[0,0]];
      let offset=0;
      for(let index=0;index<entries;index++){
        let value=0;
        for(let byte=0;byte<width;byte++)value=value*256+bytes[vbri+26+index*width+byte];
        offset+=value*scale;
        points.push([Math.min(1,(index+1)*perEntry/frames),Math.min(offset,end)]);
      }
      points.push([1,end]);
      return points;
    }
    return null;
  }

  // The bytes taken by an APEv2 tag and an ID3v1 tag at the end of the file, which hold no audio.
  function trailingTags(bytes){
    let end=bytes.length;
    if(end>=128&&String.fromCharCode(...bytes.subarray(end-128,end-125))==='TAG')end-=128;
    if(end>=32&&text(bytes,end-32)+text(bytes,end-28)==='APETAGEX'){
      end-=le32(bytes,end-20)+(bytes[end-9]&0x80?32:0);
    }
    return bytes.length-end;
  }

  // The value at `value` on a line through points, reading column `from` and returning column `to`.
  function along(points,value,from,to){
    let index=1;
    while(index<points.length-1&&points[index][from]<value)index++;
    const a=points[index-1],b=points[index],span=b[from]-a[from];
    return span>0?a[to]+(b[to]-a[to])*Math.min(1,Math.max(0,(value-a[from])/span)):a[to];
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
      const read=async(start,length)=>new Uint8Array(
        await range(path,start,Math.min(size,start+length)-1,size,signal)||[]);
      let head=await read(0,headBytes);
      if(head.length<10)return [];
      let audioStart=0;
      if(head[0]===0x49&&head[1]===0x44&&head[2]===0x33){
        audioStart=10+(head[6]<<21|head[7]<<14|head[8]<<7|head[9])+(head[5]&0x10?10:0);
        if(audioStart>=size)return [];
        head=await read(audioStart,headBytes);
      }
      // The first frame, after any padding, holds the table that maps time to bytes.
      const first=wholeFrames(head);
      let table=null;
      if(first){
        audioStart+=first[0];
        table=timeTable(head,first[0],frameHeader(head,first[0]));
      }
      let audioBytes=size-audioStart;
      if(table&&table.at(-1)[1]>0&&table.at(-1)[1]<=audioBytes){
        audioBytes=table.at(-1)[1];
      }else{
        audioBytes-=trailingTags(await read(Math.max(audioStart,size-tailBytes),tailBytes));
        table=[[0,0],[1,audioBytes]];
      }
      const length=Math.min(windowBytes,Math.floor(audioBytes/windows));
      if(length<2048)return [];
      const context=new OfflineAudioContext(1,1,8000);
      const points=new Array(windows).fill(null);
      let next=0;
      async function measure(index){
        // Windows are spread evenly over the time, each centred on the bytes of its time.
        const centre=along(table,(index+.5)/windows,0,1);
        const offset=Math.round(Math.min(audioBytes-length,Math.max(0,centre-length/2)));
        const data=await range(path,audioStart+offset,audioStart+offset+length-1,size,signal);
        if(!data||signal.aborted)return;
        const frames=wholeFrames(new Uint8Array(data));
        if(!frames)return;
        try{
          const audio=await context.decodeAudioData(data.slice(...frames));
          if(audio.length&&audio.numberOfChannels<=8){
            points[index]=[along(table,offset+(frames[0]+frames[1])/2,1,0),rms(audio)];
          }
        }catch{
          // A window that does not decode is left out; its neighbours fill the gap.
        }
      }
      const worker=async()=>{while(next<windows&&!signal.aborted)await measure(next++);};
      await Promise.all(Array.from({length:inFlight},worker));
      // Windows that overlap on a low bitrate can measure their frames slightly out of time order.
      const measured=points.filter(Boolean).sort((a,b)=>a[0]-b[0]);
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

  // Whether the page measures this file itself: a file of any type within the limits of a whole
  // decode, or an MP3 of any size and length. read gives no levels for any other file.
  function canRead(path,duration,size,mediaType=''){
    if(!/^[\/]api\/playback\/preview\/[a-f0-9]{48}$/.test(path) ||
      !Number.isFinite(duration) || duration<=0 ||
      !Number.isSafeInteger(size) || size<=0 ||
      typeof OfflineAudioContext!=='function')return false;
    return size<=maxBytes&&duration<=maxSeconds || mediaType==='audio/mpeg';
  }

  function read(path,duration,size,signal,mediaType=''){
    if(!canRead(path,duration,size,mediaType))return Promise.resolve([]);
    const whole=size<=maxBytes&&duration<=maxSeconds;

    // A track change aborts the download. If decoding has started, let it
    // finish before taking the latest request so quick clicks stay bounded.
    const task=pending.then(()=>{
      if(signal.aborted)return [];
      return whole?decodeWhole(path,size,signal):sampleMp3(path,size,signal);
    }).catch(()=>[]);
    pending=task;
    return task;
  }

  return {canRead,read};
})();
