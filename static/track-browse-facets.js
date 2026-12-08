/* Track tables share scoped, read-only evidence filters; rating writes use InlineRating. */
window.TrackBrowseFacets=(()=>{
  const dims={
    access:['Local access',{accessible:'Accessible',unavailable:'Unavailable',unverified:'Unverified',unchecked:'Unchecked',online_only:'Online-only placeholder'}],
    audition:['Browser audition',{browser_candidate:'Browser audition candidate',not_verified:'Not verified'}],
    location:['Cloud location',{dropbox:'Dropbox',google_drive:'Google Drive',other:'No cloud match',unknown:'Not classified'}],
    stars:['Personal stars',{rated:'With personal stars','0':'Unrated','1':'1','2':'2','3':'3','4':'4','5':'5',unknown:'Unknown'}]
  };
  const attr=name=>'browse_'+name;
  const hosts=new WeakMap();
  const supportedFormats=(()=>{
    const audio=document.createElement('audio');
    const types={mp3:['audio/mpeg'],wav:['audio/wav','audio/wave'],wave:['audio/wav','audio/wave'],
      flac:['audio/flac','audio/x-flac'],ogg:['audio/ogg'],opus:['audio/ogg; codecs="opus"'],
      m4a:['audio/mp4; codecs="mp4a.40.2"'],aac:['audio/aac']};
    return Object.entries(types).filter(([,values])=>values.some(type=>audio.canPlayType(type))).map(([key])=>key).join(',');
  })();
  const title=key=>key==='Dropbox'||key==='Google Drive'?key:I18n.t(key);
  const valueLabel=(name,key,label)=>name==='stars'&&/^[1-5]$/.test(key)?I18n.number(Number(key))+' / 5':title(label);
  function attach(host,apply){
    if(!host || hosts.has(host))return;
    host.innerHTML='<form class="track-browse-facets"><fieldset><legend>'+I18n.html('Track browse filters')+'</legend><div class="track-browse-grid">'+
      Object.entries(dims).map(([name,[label,options]])=>'<div><label>'+I18n.html(label)+'<select name="'+attr(name)+'"><option value="">'+
        esc(I18n.t('All'))+'</option>'+Object.entries(options).map(([key,value])=>'<option value="'+esc(key)+'">'+
          esc(valueLabel(name,key,value))+'</option>').join('')+'</select></label><label class="track-browse-mode">'+
        I18n.html('Filter mode')+'<select name="'+attr(name)+'_mode" aria-label="'+esc(I18n.t(label)+' · '+I18n.t('Filter mode'))+'"><option value="keep">'+esc(I18n.t('Keep matching tracks'))+
        '</option><option value="exclude">'+esc(I18n.t('Filter out matching tracks'))+'</option></select></label></div>').join('')+
      '</div><p class="subtle">'+I18n.html('Local access is from the last File health scan, not a playback test.')+' '+I18n.html('Browser audition candidates match a supported audio type; decoding is not tested.')+' '+I18n.html(CloudAnalysis.note)+
      '</p><div class="lab-actions"><button class="button secondary small" type="submit">'+I18n.html('Apply filters')+'</button>'+
      '<button class="text-button" type="reset">'+I18n.html('Reset')+'</button></div></fieldset></form>';
    const form=host.querySelector('form');
    hosts.set(host,{form,applied:{},counts:null});
    const submit=wrap(async()=>{
      const state=hosts.get(host);
      state.applied=Object.fromEntries(new FormData(form));
      await apply();
    });
    form.onsubmit=event=>{event.preventDefault();void submit(event);};
    form.onreset=event=>{
      event.preventDefault();
      for(const select of form.querySelectorAll('select'))select.selectedIndex=0;
      void submit(event);
    };
    window.addEventListener('workbench-language',()=>paint(host,hosts.get(host).counts));
  }
  function args(host){
    const applied=hosts.get(host)?.applied||{};
    return {...applied,track_facets:'1',browse_formats:supportedFormats};
  }
  function paint(host,counts){
    const state=hosts.get(host);
    if(!state)return;
    host.hidden=!counts;
    state.counts=counts;
    if(!counts)return;
    for(const [name,[label,options]] of Object.entries(dims)){
      const select=state.form.elements.namedItem(attr(name));
      select.options[0].textContent=I18n.t('All');
      for(const option of Array.from(select.options).slice(1)){
        const key=option.value;
        option.textContent=valueLabel(name,key,options[key])+' · '+num(counts[name]?.[key]||0);
      }
      const mode=state.form.elements.namedItem(attr(name)+'_mode');
      mode.setAttribute('aria-label',I18n.t(label)+' · '+I18n.t('Filter mode'));
      const modes=mode.options;
      modes[0].textContent=I18n.t('Keep matching tracks');
      modes[1].textContent=I18n.t('Filter out matching tracks');
    }
  }
  function badge(status){
    const label={playable:'Accessible',missing:'Missing',inaccessible:'Inaccessible',unverified:'Unverified'};
    return '<span class="file-status file-status-'+(Object.hasOwn(label,status)?status:'unverified')+'">'+
      esc(I18n.t(label[status]||'Unchecked'))+'</span>';
  }
  return {attach,args,paint,badge};
})();
