/* Optional level overview for small files the browser can decode. */
window.AuditionWaveform=(()=>{
  const bars=180,maxBytes=12*1024*1024,maxSeconds=600;
  let pending=Promise.resolve();

  function levels(audio){
    const channels=Array.from({length:audio.numberOfChannels},(_,channel)=>audio.getChannelData(channel));
    const result=[];
    for(let index=0;index<bars;index++){
      const start=Math.floor(audio.length*index/bars);
      const end=Math.floor(audio.length*(index+1)/bars);
      const step=Math.max(1,Math.floor((end-start)/128));
      let power=0,count=0;
      for(const channel of channels)for(let frame=start;frame<end;frame+=step){
        power+=channel[frame]*channel[frame];count++;
      }
      result.push(count?Math.sqrt(power/count):0);
    }
    const peak=Math.max(...result);
    return peak?result.map(level=>level/peak):result;
  }

  function read(path,duration,size,signal){
    if(!/^[\/]api\/playback\/preview\/[a-f0-9]{48}$/.test(path) ||
      !Number.isFinite(duration) || duration<=0 || duration>maxSeconds ||
      !Number.isSafeInteger(size) || size<=0 || size>maxBytes ||
      typeof OfflineAudioContext!=='function')return Promise.resolve([]);

    // A track change aborts the download. If decoding has started, let it
    // finish before taking the latest request so quick clicks stay bounded.
    const task=pending.then(async()=>{
      if(signal.aborted)return [];
      const response=await fetch(path,{signal,cache:'no-store',credentials:'same-origin'});
      if(!response.ok || Number(response.headers.get('Content-Length'))!==size)return [];
      const data=await response.arrayBuffer();
      if(signal.aborted || data.byteLength!==size)return [];
      const audio=await new OfflineAudioContext(1,1,8000).decodeAudioData(data);
      if(signal.aborted || audio.duration>maxSeconds||audio.numberOfChannels>8)return [];
      return levels(audio);
    }).catch(()=>[]);
    pending=task;
    return task;
  }

  return {read};
})();
