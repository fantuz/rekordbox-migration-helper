/* Explicit interface messages. Never translate arbitrary DOM text or library data. */
"use strict";
window.I18n=(() => {
  const data=window.WORKBENCH_LOCALES || {languages:{en:'English'},messages:{en:{}}};
  const storageKey='library-workbench.language.v1';
  const supported=code=>Object.hasOwn(data.languages,code);
  const normalize=code=>{
    const parts=String(code || '').trim().replaceAll('_','-').toLowerCase().split('-');
    // Retain Portuguese regions; bare pt and other Portuguese regions use pt-PT.
    const candidate=parts[0]==='pt'?(parts.slice(1).includes('br')?'pt-BR':'pt-PT'):parts[0];
    return supported(candidate)?candidate:null;
  };
  const browserLanguage=()=>[...(navigator.languages || []),navigator.language].map(normalize).find(supported) || 'en';
  const readPreference=()=>{try{return localStorage.getItem(storageKey);}catch{return null;}};
  let language=normalize(readPreference()) || browserLanguage();
  const missing=new Set(),rich=new WeakMap(),numberFormats=new Map();
  const escape=value=>String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const number=(value,options={})=>{const key=language+JSON.stringify(options);if(!numberFormats.has(key))numberFormats.set(key,new Intl.NumberFormat(language,options));return numberFormats.get(key).format(Number(value));};
  function message(key,params={}){
    key=String(key ?? '');
    const selected=data.messages[language] || {},english=data.messages.en || {};
    let text=Object.hasOwn(selected,key)?selected[key]:Object.hasOwn(english,key)?english[key]:undefined;
    if(text===undefined){missing.add(key);text=key;}
    if(text && typeof text==='object')text=text[new Intl.PluralRules(language).select(Number(params.count))] ?? text.other;
    return String(text ?? key);
  }
  const parameter=value=>typeof value==='number'?number(value):String(value ?? '');
  function t(key,params={}){return message(key,params).replace(/\{([a-zA-Z][a-zA-Z0-9_]*)\}/g,(token,name)=>Object.hasOwn(params,name)?parameter(params[name]):token);}
  // A server message with parameters names its catalogue key and the values to put in it.
  const has=key=>typeof key==='string' && Object.hasOwn(data.messages.en || {},key);
  const error=(value,key,params)=>typeof key==='string'&&Object.hasOwn(data.messages.en || {},key)?t(key,params && typeof params==='object'?params:{}):
    Object.hasOwn(data.messages.en || {},String(value))?t(String(value)):t('Technical detail: {detail}',{detail:String(value)});
  const fieldNames={file_status:'File status',name:'Name',date:'Recorded date',tracks:'Tracks',sequence:'Position',position:'Saved order',common_tracks:'Shared tracks',jaccard:'Overlap',same_saved_order:'Same order',saved_sessions:'Saved sessions',saved_entries:'Entries',bpm_delta:'BPM change',plays:'Play count',preparation:'Preparation',evidence_last_date:'Last evidence:',section:'Finding',detail:'Evidence',track_count:'Tracks',pair_count:'Pair comparisons',candidate_count:'results',physical_files:'Files',status:'Status',category:'Status',family:'Genre family',title:'Title',artist:'Artist',album:'Album',genre:'Genre',year:'Year',rating:'Personal stars',comment:'Comments',bpm:'BPM',duration:'Duration',format:'Format',label:'Record label',composer:'Composer',play_count:'Play count',date_added:'Date added',last_played:'Last played',analysed:'Analyzed',manual_cues:'Manual cues',auto_cues:'Auto cues',bitrate:'Bitrate',sample_rate:'Sample rate',bit_depth:'Bit depth',playlists:'Playlists',tonality:'Tonality',current_path:'Current path',original_path:'Original path',color:'Track colour',colour:'Track colour',added_year:'Addition year',playlist:'Playlist',color_name:'Track colour',color_hex:'RGB',color_status:'Colour status'};
  Object.assign(fieldNames,{id:'Library ID',track_id:'Library ID',size:'File size',size_bytes:'File size',
                           missing_from_active_collection:'Collection'});
  const field=key=>Object.hasOwn(fieldNames,key)?t(fieldNames[key]):String(key).replaceAll('_',' ');
  function date(value,options={}){
    if(!value)return t('Unknown');
    // Arabic formatters add direction marks between date components. Native
    // selects cannot isolate inline spans, so keep the formatted date atomic
    // using its digits and separators; source metadata is never normalized.
    const d=new Date(value);return Number.isNaN(d.getTime())?String(value):new Intl.DateTimeFormat(language,options).format(d).replace(/[\u200e\u200f]/g,'');
  }
  function apply(root=document){
    const nodes=[...(root.nodeType===1&&root.matches('[data-i18n],[data-i18n-placeholder],[data-i18n-title],[data-i18n-aria]')?[root]:[]),...(root.querySelectorAll?.('[data-i18n],[data-i18n-placeholder],[data-i18n-title],[data-i18n-aria]') || [])];
    for(const node of nodes){
      for(const [attribute,target] of [['placeholder','placeholder'],['title','title'],['aria','aria-label']]){
        const key=node.dataset['i18n'+attribute[0].toUpperCase()+attribute.slice(1)];if(key)node.setAttribute(target,t(key));
      }
      if(!node.dataset.i18n)continue;
      let params={};try{params=JSON.parse(node.dataset.i18nParams || '{}');}catch{}
      const key=node.dataset.i18n,signature=language+'\0'+key+'\0'+JSON.stringify(params);
      let state=rich.get(node);
      if(state?.signature===signature)continue;
      if(!state || state.key!==key){state={key,slots:[...node.children],signature:null};rich.set(node,state);}
      state.signature=signature;
      const parts=message(key,params).split(/(\{[a-zA-Z][a-zA-Z0-9_]*\})/g),children=[];
      for(const part of parts){
        const slot=part.match(/^\{slot(\d+)\}$/),field=part.match(/^\{([a-zA-Z][a-zA-Z0-9_]*)\}$/);
        if(slot && state.slots[Number(slot[1])] && key.includes(part))children.push(state.slots[Number(slot[1])]);
        else if(field&&Object.hasOwn(params,field[1])){
          const value=document.createElement('bdi');value.dir='auto';value.textContent=parameter(params[field[1]]);children.push(value);
        }else children.push(document.createTextNode(part));
      }
      node.replaceChildren(...children);
    }
  }
  function html(key,params={}){return '<span data-i18n="'+escape(key)+'" data-i18n-params="'+escape(JSON.stringify(params))+'">'+escape(t(key,params))+'</span>';}
  function text(node,key,params={}){node.dataset.i18n=key;node.dataset.i18nParams=JSON.stringify(params);rich.delete(node);apply(node);}
  function setLanguage(code){
    code=normalize(code) || 'en';
    language=code;try{localStorage.setItem(storageKey,code);}catch{}
    document.documentElement.lang=code;document.documentElement.dir=code==='ar'?'rtl':'ltr';
    for(const select of document.querySelectorAll('[data-language-select],#language'))select.value=code;
    apply();window.dispatchEvent(new CustomEvent('workbench-language',{detail:{language:code}}));
  }
  function start(){
    document.documentElement.lang=language;document.documentElement.dir=language==='ar'?'rtl':'ltr';
    for(const select of document.querySelectorAll('[data-language-select],#language')){select.value=language;select.addEventListener('change',()=>setLanguage(select.value));}
    apply();
    new MutationObserver(records=>{for(const record of records){if(record.type==='attributes')apply(record.target);else for(const node of record.addedNodes)if(node.nodeType===1)apply(node);}}).observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['data-i18n','data-i18n-params']});
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
  return {t,html,text,apply,setLanguage,number,date,error,has,field,escape,missing,get language(){return language;},get languages(){return data.languages;}};
})();
