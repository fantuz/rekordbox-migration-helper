/* Keep tab preferences local. Bookmark only explicitly typed view filters. */
window.BrowseState=(()=>{
  const key='workbench-browse-v1',bookmarks=new Map();
  let data={},active='',restoring=false,seenHash=null;
  try{data=JSON.parse(sessionStorage.getItem(key)||'{}');if(!data||typeof data!=='object')data={};}catch{}
  const allowed=id=>id==='tonal-key-matching' || /^(?:dj|bubble|tonal)-(?:snapshot|search|family|genre|tone|colour|basis|from|to|usage|provider|preparation|bpm-min|bpm-max|min|max|rating-min|perspective|quality|stars|max-plays|days|random-mode|sample|seed|metric|dimension)$/.test(id) ||
    /^(?:history-(?:snapshot|year|search|track-search)|lab-(?:snapshot|report-select|report-section|report-search|track-search|pilot-(?:target|target-value|size|seed|speed|top))|intelligence-(?:source|before|after|playlist|history|lens|search|threshold)|musicbrainz-(?:library|snapshot)|onetagger-(?:snapshot|search)|(?:dropbox|google-drive)-(?:source|search|status)|cloud-setup-source|stats-provider|statistics-release-order|file-health-(?:source|status|provider|search))$/.test(id);
  function save(){try{sessionStorage.setItem(key,JSON.stringify(data));}catch{}}
  function value(id){return data[id];}
  function set(id,v){data[id]=v;save();}
  function remember(){for(const el of document.querySelectorAll('.view:not([hidden]) input[id],.view:not([hidden]) select[id]'))if(allowed(el.id))data[el.id]=el.value;save();}
  function restore(root=document){for(const el of root.querySelectorAll('input[id],select[id]'))if(allowed(el.id)&&typeof data[el.id]==='string'&&(el.tagName!=='SELECT'||[...el.options].some(o=>o.value===data[el.id])))el.value=data[el.id];}
  const choices=values=>value=>values.includes(value)?value:'';
  const provider=choices(['all','dropbox','google_drive','other','unknown']);
  function numeric(minimum=0,integer=false){
    return value=>{
      if(typeof value!=='string' || value.length>24 || !/^\d+(?:\.\d+)?(?:e[+-]?\d+)?$/i.test(value))return '';
      const number=Number(value);
      return number>=minimum && number<=Number.MAX_SAFE_INTEGER && (!integer || Number.isSafeInteger(number))?String(number):'';
    };
  }
  const viewElement=view=>document.getElementById('view-'+view);
  const isView=view=>typeof view==='string' && viewElement(view)?.classList.contains('view');
  function registerBookmark(view,fields,capture,apply){
    bookmarks.set(view,{fields,capture,apply});
  }
  function allowedFilters(bookmark,values){
    const safe={};
    for(const [name,parse] of Object.entries(bookmark.fields)){
      const value=parse(values[name]);
      if(typeof value==='string' && value)safe[name]=value;
    }
    return safe;
  }
  function writeHash(view,replace){
    const bookmark=bookmarks.get(view),filters=bookmark?.capture();
    const query=filters?new URLSearchParams(allowedFilters(bookmark,filters)).toString():'';
    const hash='#'+view+(query?'?'+query:'');
    if(location.hash!==hash)history[replace?'replaceState':'pushState']({view},'',hash);
    seenHash=location.hash;
  }
  function commit(view){
    if(active===view && !restoring && bookmarks.has(view))writeHash(view,true);
  }
  function open(view,filters={}){
    if(!isView(view))return;
    const bookmark=bookmarks.get(view);
    if(bookmark)bookmark.apply(allowedFilters(bookmark,filters));
    showView(view);
  }
  function enter(view){
    if(!isView(view))return;
    const sameView=active===view;
    if(active && active!==view)remember();active=view;
    restore(viewElement(view));
    if(!restoring){writeHash(view,sameView);set('view',view);}
  }
  function showLocation(options,fallback='start',startup=false){
    const fragment=location.hash.slice(1),delimiter=fragment.indexOf('?');
    const requested=delimiter===-1?fragment:fragment.slice(0,delimiter);
    const view=isView(requested)?requested:!fragment && isView(fallback)?fallback:'start';
    const bookmark=bookmarks.get(view);
    if(bookmark && delimiter!==-1){
      const raw=fragment.slice(delimiter+1);
      const filters=raw.length<=4096?Object.fromEntries(new URLSearchParams(raw)):{};
      bookmark.apply(allowedFilters(bookmark,filters));
    }
    // A view chosen while the Workbench was starting is already on screen when start-up ends. It is shown again,
    // so that it reads what start-up has loaded, but the window stays where the person has moved it.
    const keepPosition=startup && view===active;
    restoring=true;
    try{showView(view,{...options,keepPosition});}
    finally{restoring=false;}
    writeHash(view,true);
    set('view',view);
  }
  function start(options){restore();showLocation(options,data.view,true);}
  const restoreLocation=()=>{if(seenHash!==null && seenHash!==location.hash)showLocation();};
  addEventListener('popstate',restoreLocation);
  addEventListener('hashchange',restoreLocation);
  document.addEventListener('change',event=>{if(allowed(event.target.id))set(event.target.id,event.target.value);},true);
  addEventListener('pagehide',remember);
  return {value,set,remember,restore,enter,start,registerBookmark,choices,provider,numeric,commit,open};
})();
