/* Group captured references and expose the existing evidence and staging tools. */
window.FileReferences=(()=>{
  const text=key=>esc(I18n.t(key));
  const filterLabels={
    all:'All references',changed:'Original path differs',missing_path:'No recorded current path',
    shared_path:'Shared current path',missing_analysis:'No recorded analysis path',
    cross_platform:'Different path platforms'
  };
  const groupLabels={
    none:'No grouping',folder:'Recorded folder',volume:'Recorded volume',
    format:'Format',cloud:'Cloud location',platform:'Path platform'
  };
  const groupValues={
    windows_drive:'Windows drive',network_share:'Network share',posix:'POSIX path',
    unrecognized:'Relative or unrecognized path',unknown:'Unknown',other:'No cloud match',
    dropbox:'Dropbox',google_drive:'Google Drive',multiple:'Multiple cloud hints'
  };
  const localLabels={unchecked:'Unchecked',unverified:'Unverified',playable:'Accessible',missing:'Missing',inaccessible:'Inaccessible'};
  const defaults={offset:0,provider:'all',mode:'all',group_by:'none',key:'',q:'',sort:'title',direction:'asc'};
  const state={...defaults};
  let previousScope='',reading=null,checking=null,restoredKey=false;

  const scope=()=>window.Journeys?.context()?.source || (session?'workspace':'');
  const identity=source=>source==='workspace'?'session:'+(session?.id||''):source;
  const readingStatus='<span class="subtle" data-reference-reading role="status" hidden></span>';
  const {choices}=BrowseState;
  BrowseState.registerBookmark('reference',{
    mode:choices(Object.keys(filterLabels)),
    group_by:choices(Object.keys(groupLabels)),
    provider:BrowseState.provider,
    key:value=>typeof value==='string' && /^key:(?:missing|unrecognized|(?:[0-9]|1[01]):(?:major|minor))$/.test(value)?value:'',
    sort:choices(['title','tonality','current_path','original_path','analysis_path','size']),
    direction:choices(['asc','desc'])
  },()=>{
    const {mode,group_by,provider,key,sort,direction}=state;
    return {mode,group_by:group_by===defaults.group_by?'':group_by,provider:provider===defaults.provider?'':provider,
      key,sort:sort===defaults.sort?'':sort,direction:direction===defaults.direction?'':direction};
  },filters=>{
    Object.assign(state,defaults,filters);
    restoredKey=Boolean(filters.key);
  });

  function setReading(panel,active){
    if(active)panel.setAttribute('aria-busy','true');
    else panel.removeAttribute('aria-busy');
    for(const controls of panel.querySelectorAll('#reference-filters,.reference-quick-filters,.native-table,.native-pagination'))
      controls.inert=active;
    const status=panel.querySelector('[data-reference-reading]');
    if(status){status.hidden=!active;status.textContent=active?I18n.t('Loading'):'';}
  }

  function syncCheckControls(panel,current){
    for(const button of panel.querySelectorAll('[data-reference-check]'))
      button.disabled=checking?.scope===current;
  }

  function readAction(action){
    return wrap(event=>{event.preventDefault();if(!reading)return action(event);});
  }
  function setup(host){
    if(host.querySelector('.reference-browser'))return;
    const form=document.createElement('div');
    form.className='workspace-collection';
    while(host.firstChild)form.append(host.firstChild);
    host.append(form);
    const panel=document.createElement('div');
    panel.className='native-collection reference-browser';
    panel.hidden=true;
    host.append(panel);
  }

  function options(labels,selected){
    return Object.entries(labels).map(([value,label])=>'<option value="'+value+'"'+
      (value===selected?' selected':'')+'>'+text(label)+'</option>').join('');
  }

  function keyOptions(counts){
    const available={...counts};
    if(state.key&&!Object.hasOwn(available,state.key))available[state.key]=0;
    const entries=Object.entries(available).map(([key,count])=>({key,count,label:DisplayPreferences.groupLabel(key)}));
    const unknown=key=>Number(key==='key:missing'||key==='key:unrecognized');
    entries.sort((a,b)=>unknown(a.key)-unknown(b.key)||a.label.localeCompare(b.label,I18n.language,{numeric:true}));
    entries.unshift({key:'',label:I18n.t('All keys / unknown'),count:entries.reduce((total,row)=>total+row.count,0)});
    return entries.map(({key,count,label})=>'<option value="'+esc(key)+'"'+(key===state.key?' selected':'')+'>'+
      esc(label)+' · '+num(count)+'</option>').join('');
  }

  function heading(field,label,cssClass=''){
    const order=field===state.sort?(state.direction==='asc'?'ascending':'descending'):'none';
    return '<th scope="col" class="'+cssClass+'" aria-sort="'+order+'"><button type="button" class="result-sort-button native-global-sort"'+
      ' data-native-sort="'+field+'" aria-label="'+text('Sort all results by')+' '+text(label)+'">'+text(label)+'</button></th>';
  }

  function quickFilters(counts){
    return '<div class="metadata-quick-filters reference-quick-filters" role="group" aria-label="'+text('Evidence')+'">'+
      Object.entries(filterLabels).map(([value,label])=>{
        const count=counts[value];
        return '<button type="button" class="metadata-flag-filter" data-reference-mode="'+value+'" aria-pressed="'+
          (value===state.mode)+'"'+(count===null?' disabled':'')+'>'+text(label)+' · '+(count===null?text('Not captured'):num(count))+'</button>';
      }).join('')+'</div>';
  }

  function trackRow(row,source,viewScope){
    const saved=source.startsWith('snapshot:')?source.slice(9):source;
    const play=source==='workspace'?TrackPlayback.button('',row.id,session?.id):TrackPlayback.button(saved,row.id);
    const flags=row.flags.map(flag=>'<span class="metadata-flag">'+text(filterLabels[flag])+'</span>').join('');
    const action=source==='workspace'?'<button type="button" class="text-button" data-reference-editor="'+esc(row.id)+'">'+
      text('Use in export reference form')+'</button>':'';
    const localCheck=source!=='workspace'&&play?'<div class="reference-file-actions">'+
      '<span data-reference-file-status class="file-status file-status-unchecked" role="status" aria-live="off" aria-label="'+
      text('Local access')+'">'+text('Unchecked')+'</span>'+
      '<button type="button" class="text-button" data-reference-check aria-label="'+text('Check local file')+
      ' · '+esc(row.title || I18n.t('Untitled'))+'">'+text('Check local file')+'</button></div>':'';
    const paths=['current_path','original_path','analysis_path'].map(field=>'<td><code dir="ltr">'+
      (row[field]?esc(row[field]):text('Unknown'))+'</code></td>').join('');
    const size=Number.isSafeInteger(row.size)&&row.size>=0?num(row.size):text('Unknown');
    const name=esc(row.title||I18n.t('Untitled'));
    const editorLabel=text('Metadata editor')+': '+name;
    const title=row.id && /^(session|snapshot|capture):.+$/u.test(viewScope)
      ?'<button type="button" class="track-cell-title insight-track-title text-button" dir="auto" aria-haspopup="dialog" data-reference-metadata="'+
        esc(row.id)+'" aria-label="'+editorLabel+'" title="'+editorLabel+'">'+name+'</button>'
      :'<strong class="track-cell-title" dir="auto">'+name+'</strong>';
    return '<tr data-reference-track="'+esc(row.id)+'"><td><div class="track-cell-line">'+play+title+'</div>'+
      '<div class="track-cell-meta">'+(row.artist?'<bdi>'+esc(row.artist)+'</bdi>':'')+catalogTrackIdentifier(row.catalog_ids)+'</div>'+
      (flags?'<div class="reference-row-flags">'+flags+'</div>':'')+localCheck+action+'</td><td class="reference-key">'+
      DisplayPreferences.keyBadge(row.tonality)+'</td>'+paths+'<td>'+size+
      '<details class="subtle reference-observed" data-reference-observed hidden><summary></summary><dl></dl></details></td></tr>';
  }

  function tableBodies(rows,source,viewScope){
    if(!rows.length)return '<tbody><tr><td colspan="6">'+text('No matching references')+'</td></tr></tbody>';
    if(state.group_by==='none')return '<tbody>'+rows.map(row=>trackRow(row,source,viewScope)).join('')+'</tbody>';
    const groups=new Map();
    for(const row of rows){
      const key=row.group.key;
      if(!groups.has(key))groups.set(key,[]);
      groups.get(key).push(row);
    }
    return [...groups.values()].map(group=>{
      const {label,translated,count}=group[0].group;
      const title=translated?text(groupValues[label]||'Unknown'):label?esc(label):text('Unknown');
      return '<tbody><tr class="reference-group-row"><th scope="rowgroup" colspan="6" data-reference-group>'+
        '<bdi>'+title+'</bdi> · '+I18n.t('{count} tracks',{count:Number(count||0)})+'</th></tr>'+
        group.map(row=>trackRow(row,source,viewScope)).join('')+'</tbody>';
    }).join('');
  }

  function pager(data){
    const first=data.rows.length?data.offset+1:0;
    const last=data.rows.length?data.offset+data.rows.length:0;
    return '<nav class="native-pagination" aria-label="'+text('Results pages')+'">'+
      '<button type="button" class="button secondary" data-native-prev="reference"'+(!data.offset?' disabled':'')+'>'+text('Previous')+'</button>'+
      '<span class="native-page-range" aria-live="polite" tabindex="-1">'+num(first)+'–'+num(last)+' '+text('of')+' '+num(data.total)+' '+text('results')+'</span>'+
      '<button type="button" class="button secondary" data-native-next="reference"'+(data.offset+data.page_size>=data.total?' disabled':'')+'>'+text('Next')+'</button></nav>';
  }

  function renderObserved(details,evidence){
    const available=Number.isSafeInteger(evidence?.logical_size)&&evidence.logical_size>=0;
    details.hidden=!available;
    if(!available)details.open=false;
    details.querySelector('summary').textContent=available?I18n.t('Observed file size')+' · '+bytes(evidence.logical_size):'';
    const facts=details.querySelector('dl');facts.replaceChildren();
    if(!details.open || !available)return;
    function field(label,value,path=false){
      const name=document.createElement('dt'),detail=document.createElement('dd');
      name.textContent=I18n.t(label);
      if(path){
        const code=document.createElement('code');code.dir='ltr';code.textContent=value;detail.append(code);
      }else detail.textContent=value;
      facts.append(name,detail);
    }
    if(evidence.observed_path)field(evidence.observed_location==='mapped'?'Mapped path and size':'Observed path',evidence.observed_path,true);
    if(Number.isFinite(evidence.modified_at))field('Last modified',snapshotMoment(new Date(evidence.modified_at*1000).toISOString()));
    if(Number.isFinite(evidence.checked_at))field('Last checked',snapshotMoment(new Date(evidence.checked_at*1000).toISOString()));
    const attributes=[['read_only','Read-only'],['hidden','Hidden file'],['online_only','Online-only placeholder']]
      .filter(([flag])=>evidence[flag]===true).map(([,label])=>I18n.t(label));
    if(attributes.length)field('File attributes',attributes.join(' · '));
  }

  function render(panel,data,source,viewScope){
    const workspace=source==='workspace';
    const title=workspace?'File references':'Captured file references';
    const action=workspace?'Open Media inventory':'File health';
    const pathColumns=[['current_path','Current path'],['original_path','Original path'],['analysis_path','Analysis path']];
    panel.innerHTML='<article class="wide-card"><div class="section-heading"><h2>'+text(title)+'</h2>'+readingStatus+
      '<button type="button" class="button secondary" data-reference-evidence>'+text(action)+'</button></div>'+
      '<form class="native-filter" id="reference-filters"><label>'+text('Quick search')+
      '<input type="search" name="query" value="'+esc(state.q)+'" placeholder="'+text('Title, path or library-id:123')+'"></label>'+
      '<label>'+text('Quick key filter')+'<select id="reference-key-filter" name="key">'+keyOptions(data.key_counts)+'</select></label>'+
      '<label>'+text('Evidence')+'<select name="mode">'+options(filterLabels,state.mode)+'</select></label>'+
      '<label>'+text('Group by')+'<select name="group_by">'+options(groupLabels,state.group_by)+'</select></label>'+
      CloudAnalysis.control('native-reference-provider',state.provider)+
      DisplayPreferences.controls({unknown:false,sidecars:true})+
      '<button type="submit" class="button">'+text('Apply')+'</button></form>'+
      quickFilters(data.counts)+
      '<p class="subtle cloud-analysis-note">'+[I18n.t(CloudAnalysis.note),DisplayPreferences.sidecarNote(data)].filter(Boolean).map(esc).join(' · ')+'</p>'+
      '<div class="native-table"><table data-sort-scope="server"><thead><tr>'+heading('title','Track')+
      heading('tonality','Saved tonality','reference-key')+pathColumns.map(args=>heading(...args)).join('')+
      heading('size','Recorded size (bytes)')+'</tr></thead>'+tableBodies(data.rows,source,viewScope)+'</table></div>'+
      pager(data)+'</article>';
    CloudAnalysis.paint(panel.querySelector('[data-cloud-analysis-provider]'),data.cloud.counts);
    DisplayPreferences.sync();
    const observations=new WeakMap();
    for(const details of panel.querySelectorAll('[data-reference-observed]')){
      details.addEventListener('toggle',()=>renderObserved(details,observations.get(details)));
    }
    panel.querySelector('.native-table').addEventListener('workbench-file-status',event=>{
      const row=event.target.closest('[data-reference-track]');
      if(!row)return;
      const details=row.querySelector('[data-reference-observed]');
      observations.set(details,event.detail?.evidence);
      renderObserved(details,event.detail?.evidence);
      const badge=row.querySelector('[data-reference-file-status]');
      if(!badge)return;
      const status=Object.hasOwn(localLabels,event.detail?.status)?event.detail.status:'unverified';
      const label=I18n.t(localLabels[status]);
      badge.className='file-status file-status-'+status;
      badge.textContent=label;
    });
    const current=identity(source);
    for(const button of panel.querySelectorAll('[data-reference-check]'))button.onclick=wrap(async()=>{
      const row=button.closest('[data-reference-track]');
      const play=row.querySelector('[data-play-track]');
      if(!play||reading||checking?.scope===current||identity(scope())!==current||button.disabled)return;
      const focused=document.activeElement===button;
      row.querySelector('[data-reference-file-status]').setAttribute('aria-live','polite');
      const check={scope:current};checking=check;
      syncCheckControls(panel,current);
      play.inert=true;
      button.setAttribute('aria-busy','true');
      button.textContent=I18n.t('Loading');
      try{await TrackPlayback.check(play);}
      finally{
        play.inert=false;
        button.removeAttribute('aria-busy');
        button.textContent=I18n.t('Check local file');
        if(checking===check){checking=null;syncCheckControls(panel,identity(scope()));}
        if(focused&&button.isConnected&&document.activeElement===document.body&&!panel.closest('.view').hidden&&!reading)
          button.focus({preventScroll:true});
      }
    });
    syncCheckControls(panel,current);
    const form=panel.querySelector('form');
    function capture(){
      state.q=form.elements.query.value.trim();
      state.key=form.elements.key.value;
      state.mode=form.elements.mode.value;
      state.group_by=form.elements.group_by.value;
      state.provider=form.elements.provider.value;
      state.offset=0;
    }
    form.onsubmit=readAction(async event=>{capture();await load(ResultNavigation.after(event));});
    form.elements.key.onchange=readAction(async event=>{capture();await load(ResultNavigation.after(event));});
    for(const button of panel.querySelectorAll('[data-reference-mode]')){
      button.onclick=readAction(async event=>{
        form.elements.mode.value=button.dataset.referenceMode;
        capture();
        await load(ResultNavigation.after(event));
      });
    }
    function focusAfterRead(origin,selector){
      if(panel.closest('.view').hidden || ![document.body,origin].includes(document.activeElement))return;
      const control=panel.querySelector(selector);
      (control?.disabled?panel.querySelector('.native-page-range'):control)?.focus({preventScroll:true});
    }
    for(const button of panel.querySelectorAll('[data-native-sort]')){
      button.onclick=readAction(async()=>{
        const field=button.dataset.nativeSort;
        state.direction=state.sort===field&&state.direction==='asc'?'desc':'asc';
        state.sort=field;
        state.offset=0;
        if(await load())focusAfterRead(button,'[data-native-sort="'+field+'"]');
      });
    }
    for(const [direction,step] of [['prev',-1],['next',1]]){
      const selector='[data-native-'+direction+'="reference"]',button=panel.querySelector(selector);
      button.onclick=readAction(async()=>{
        state.offset=Math.max(0,data.offset+step*data.page_size);
        if(await load())focusAfterRead(button,selector);
      });
    }
    panel.querySelector('[data-reference-evidence]').onclick=()=>{
      if(!workspace)FileHealth.forSource(source);
      showView(workspace?'inventory':'file-health');
    };
    for(const button of panel.querySelectorAll('[data-reference-metadata]')){
      button.onclick=readAction(()=>{
        if(!button.isConnected || viewScope!==identity(scope()))return;
        button.focus({preventScroll:true});
        return openTrackDetailsFromSource(viewScope,button.dataset.referenceMetadata);
      });
    }
    for(const button of panel.querySelectorAll('[data-reference-editor]')){
      button.onclick=()=>{
        const row=data.rows.find(row=>String(row.id)===button.dataset.referenceEditor);
        if(!row || identity(scope())!==previousScope)return;
        const track=$('#reference-track'),uri=$('#reference-uri');
        if(track.value!==String(row.id))uri.value=row.xml_location?.startsWith('file:')?row.xml_location:'';
        track.value=row.id;
        uri.focus();
      };
    }
  }

  async function load(reveal){
    const host=$('#view-reference');
    setup(host);
    const panel=host.querySelector('.reference-browser');
    const source=scope(),current=identity(source);
    host.querySelector('.workspace-collection').hidden=Boolean(source&&source!=='workspace');
    panel.hidden=!source;
    if(!source){
      reading?.controller.abort();reading=null;previousScope='';
      setReading(panel,false);
      return false;
    }
    if(current!==previousScope){
      state.offset=0;
      if(!restoredKey)state.key='';
      panel.innerHTML=readingStatus;
      previousScope=current;
    }
    restoredKey=false;
    const params=new URLSearchParams({source,...state,...DisplayPreferences.args()});
    const key=current+'?'+params.toString();
    if(reading?.key===key)return false;
    reading?.controller.abort();
    const controller=new AbortController(),request={controller,key};
    reading=request;
    setReading(panel,true);
    const timer=setTimeout(()=>controller.abort(),30000);
    try{
      const data=await api('/api/collection/references?'+params,{feedback:false,signal:controller.signal});
      if(reading===request&&current===identity(scope())&&!host.hidden){
        state.key=data.key;
        if(data.key_query)state.q='';
        render(panel,data,source,current);
        BrowseState.commit('reference');
        const results=panel.querySelector('.native-table');
        ResultNavigation.commit(results,current);
        reveal?.(results,{reset:true,label:'File references'});
        return true;
      }
    }catch(error){
      if(reading===request&&current===identity(scope())&&!host.hidden){
        if(error.name==='AbortError')throw new Error(I18n.t('The action could not be completed'));
        throw error;
      }
    }finally{
      clearTimeout(timer);
      if(reading===request){reading=null;setReading(panel,false);}
    }
    return false;
  }
  window.addEventListener('workbench-display-preferences',()=>{
    if(!$('#view-reference').hidden){state.offset=0;void load().catch(error=>notify(error.message,true));}
  });
  return {load};
})();
