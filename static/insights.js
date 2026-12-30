/* Immutable snapshot insights. Charts, sampling and exports stay on this computer. */
const insightBrowse=prefix=>document.getElementById(prefix+'-track-browse');
const insightBrowseArgs=prefix=>TrackBrowseFacets.args(insightBrowse(prefix));
const insightState={dj:{options:null,offset:0,revision:0,result:null},bubble:{options:null,offset:0,groupOffset:0,path:[],dimension:'family',revision:0,result:null},tonal:{options:null,offset:0,revision:0,result:null}};
const insightModes={get missing_mix(){return I18n.t("Missing BPM or key");},get played_unprepared(){return I18n.t("Played but unprepared");},get favourites_prepare(){return I18n.t("Favourites needing cues");},get long_tracks(){return I18n.t("Long tracks / mixes");},get most(){return I18n.t("Most played");},get least(){return I18n.t("Least played · positive counts");},get zero(){return I18n.t("No recorded plays");},get ready(){return I18n.t("Prepared, no recorded plays");},get gems(){return I18n.t("Highly rated, underplayed");},get rediscover(){return I18n.t("Rediscover past rotation");},get recent(){return I18n.t("Recently added");},get last_used(){return I18n.t("Recently used");},get preparation(){return I18n.t("Preparation opportunities");},get random(){return I18n.t("Random discovery");},get all(){return I18n.t("All matching tracks");}};
const insightDims={get family(){return I18n.t("Genre family");},get genre(){return I18n.t("Saved genre tag");},get year(){return I18n.t("Release year");},get added(){return I18n.t("Addition year");},get initial(){return I18n.t("Artist initial");},get artist(){return I18n.t("Artist");},get bpm(){return I18n.t("BPM band");},get rating(){return I18n.t("Personal stars");},get usage(){return I18n.t("Recorded usage");},get preparation(){return I18n.t("Cue preparation");},get format(){return I18n.t("Format");},get tone(){return I18n.t("Saved tonality");},get colour(){return I18n.t("Saved track colour");},get tracks(){return I18n.t("Tracks");}};
const insightUnknown=value=>value===null || value===undefined;
const insightValue=value=>insightUnknown(value)?I18n.t("Unknown"):num(value);
const insightDuration=value=>{if(insightUnknown(value))return I18n.t("Unknown");const seconds=Math.round(value);return Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');};
const insightOptions=(values)=>Object.entries(values).map(([key,label])=>'<option value="'+esc(key)+'">'+esc(label)+'</option>').join('');
let insightLastSnapshot='';
function keySourceSummary(counts){
  if(!counts)return '';
  return '<span>'+esc(I18n.t('Saved key formats'))+':</span>'+[['alphabetical','Alphabetical'],['numerical','Numerical'],['unknown','Unknown'],['unrecognized','Unrecognized key']].map(([field,label])=>'<span>'+esc(I18n.t(label))+' · '+num(counts[field]||0)+'</span>').join('');
}

function insightFilterMarkup(prefix){
  // Only fixed interface keys enter these markers; saved genre/track data stays raw.
  const option=(value,key)=>'<option value="'+esc(value)+'"'+(/[A-Za-z]/.test(key)?' data-i18n="'+esc(key)+'"':'')+'>'+esc(/[A-Za-z]/.test(key)?I18n.t(key):key)+'</option>';
  const select=items=>'<select id="@@ID@@">'+items.map(([value,key])=>option(value,key)).join('')+'</select>';
  const placeholder=key=>' placeholder="'+esc(I18n.t(key))+'" data-i18n-placeholder="'+esc(key)+'"';
  const input=(attributes='',hint='')=>'<input id="@@ID@@"'+(hint?placeholder(hint):'')+attributes+'>';
  const field=(name,key,control,cls='')=>'<label class="'+cls+'">'+I18n.html(key)+control.replaceAll('@@ID@@',prefix+'-'+name)+'</label>';
  const number=(attributes='')=>input(' type="number" min="0"'+attributes,'Any');
  const modes=[['most','Most played'],['least','Least played · positive counts'],['zero','No recorded plays'],['ready','Prepared, no recorded plays'],['gems','Highly rated, underplayed'],['rediscover','Rediscover past rotation'],['recent','Recently added'],['last_used','Recently used'],['preparation','Preparation opportunities'],['random','Random discovery'],['all','All matching tracks'],['missing_mix','Missing BPM or key'],['played_unprepared','Played but unprepared'],['favourites_prepare','Favourites needing cues'],['long_tracks','Long tracks / mixes']];
  const tone=field('tone','Saved tonality',select([['','All keys / unknown']]));
  const tempo=field('bpm-min','Minimum BPM',number(' step="any"'))+field('bpm-max','Maximum BPM',number(' step="any"'));
  const actions='<div class="insight-filter-actions"><button type="submit" class="button">'+I18n.html('Apply filters')+'</button><button type="button" class="text-button" id="'+prefix+'-filter-reset">'+I18n.html('Reset')+'</button></div>';
  const common=(prefix==='dj'?field('perspective','Perspective',select(modes))+field('quality','Metadata flags',select(MetadataFlags.options(true))):'')+
    field('basis','Usage evidence',select([['saved','Saved play count'],['history','Captured history entries'],['sessions','Distinct captured sessions']]))+
    field('family','Genre family',select([['','All families']]))+
    field('genre','Saved genre tag',select([['','All saved tags']]))+
    (prefix==='tonal'?'':tone)+
    field('colour','Saved track colour',select([['','All colours / unknown']]))+
    field('usage','Recorded usage',select([['','Any / unknown'],['zero','Known zero'],['low','Low · 1–3'],['played','Positive count'],['unknown','Unknown count']]))+
    field('search','Title, artist, album or genre',input(' autocomplete="off"','Search captured tags'),'insight-filter-wide')+
    CloudAnalysis.control(prefix+'-provider')+
    field('preparation','Preparation',select([['','Any preparation'],['manual','Manual cues'],['mixed','Mixed manual / auto cues'],['auto','Only automatic cues'],['none','No cues'],['unknown','Cue status unknown'],['analysed','Saved as analyzed']]));
  const extra=field('min','Minimum minutes',number(' step="0.1"'))+field('max','Maximum minutes',number(' step="0.1"'))+
    field('rating-min','Minimum personal stars',select([['','Any / unknown'],['1','1+'],['2','2+'],['3','3+'],['4','4+'],['5','5']]))+
    field('from','History sessions from',input(' type="date" disabled'))+field('to','History sessions through',input(' type="date" disabled'))+
    (prefix==='dj'?field('stars','Underplayed: minimum stars',input(' type="number" min="0" max="5" value="3"'))+
      field('max-plays','Underplayed: maximum plays',input(' type="number" min="0" value="3"'))+
      field('days','Rediscover: days since recorded use',input(' type="number" min="1" max="36500" value="180"'))+
      field('random-mode','Random selection',select([['balanced','Balance genre families'],['uniform','Uniform across entries']]))+
      field('sample','Random sample size',input(' type="number" min="1" max="100" value="20"'))+
      field('seed','Repeatable random seed',input(' value="next-set-1" maxlength="100"')):'');
  const form='<form id="'+prefix+'-filter-form">',details='<details id="'+prefix+'-more-criteria">';
  const footnote='</div><p class="subtle">'+I18n.html(CloudAnalysis.note)+' '+I18n.html('Session dates apply only to captured-history evidence. Least played excludes zero and unknown counts. Prepared means a saved analyzed flag and at least one manual cue. Captured metadata is used; staged edits remain separate.')+'</p></details></form>';
  if(prefix==='tonal'){
    const matching=field('key-matching','Key matching',select([['exact','Exact key'],['nearby','Nearby keys']]).replace('<select','<select disabled aria-describedby="tonal-matching-help"'));
    return form+'<div class="tonal-quick-controls">'+tone+matching+tempo+'</div>'+
      '<p class="tonal-matching-help subtle" id="tonal-matching-help">'+I18n.html('Choose a key to include its relative key and adjacent Camelot keys.')+'</p>'+actions+
      details+'<summary>'+I18n.html('More filters · genre, colour, usage and preparation')+'</summary><div class="insight-extra-grid">'+common+extra+footnote;
  }
  return form+common+actions+details+'<summary>'+I18n.html('More criteria · BPM, length, stars and session dates')+'</summary><div class="insight-extra-grid">'+tempo+extra+footnote;
}
for(const prefix of ['dj','bubble','tonal']){
  TrackBrowseFacets.attach(insightBrowse(prefix),async()=>{
    const state=insightState[prefix];state.offset=0;
    if(prefix==='bubble')await loadBubbleData({part:'tracks',page:0});
    else if(prefix==='tonal')await reloadAppliedTonalData();
    else await loadDJData();
  });
  $('#'+prefix+'-filters').innerHTML=insightFilterMarkup(prefix);
  if(prefix==='bubble')compactBubbleFilters();
  $('#'+prefix+'-filter-form').onsubmit=wrap(async event=>{event.preventDefault();await applyInsightFilters(prefix,true,ResultNavigation.after(event));});
  $('#'+prefix+'-filter-reset').onclick=wrap(async event=>{$('#'+prefix+'-filter-form').reset();insightBasisControls(prefix);if(prefix==='tonal')updateTonalMatching();window.BrowseState?.remember();await applyInsightFilters(prefix,true,ResultNavigation.after(event));});
  $('#'+prefix+'-basis').onchange=()=>insightBasisControls(prefix);
  $('#'+prefix+'-family').onchange=()=>{$('#'+prefix+'-genre').value='';};
  $('#'+prefix+'-snapshot').onchange=wrap(async()=>{
    insightLastSnapshot=$('#'+prefix+'-snapshot').value;
    const read=()=>insightSnapshotOptions(prefix);
    const ready=prefix==='bubble'?await prepareBubbleSource(read):await read();
    if(ready!==false)await applyInsightFilters(prefix);
  });
}
$('#tonal-tone').onchange=updateTonalMatching;

function updateTonalMatching(){
  const mode=$('#tonal-key-matching'),value=$('#tonal-tone').value;
  mode.disabled=!value || !Object.hasOwn(window.WORKBENCH_KEY_NOTATION.keys,JSON.parse(value));
  if(mode.disabled && mode.value!=='exact'){
    mode.value='exact';
    window.BrowseState?.set(mode.id,mode.value);
  }
}

function tonalMissingOptions(recorded){
  const captured=new Set(recorded.map(key=>key.key));
  const available=Object.entries(window.WORKBENCH_KEY_NOTATION.keys).filter(([identity])=>!captured.has(identity));
  if(!available.length)return '';
  const order=new Intl.Collator(I18n.language,{numeric:true,sensitivity:'base'});
  available.sort(([left],[right])=>order.compare(DisplayPreferences.groupLabel(left),DisplayPreferences.groupLabel(right)));
  return '<optgroup label="'+esc(I18n.t('Keys with no saved tracks'))+'">'+available.map(([identity])=>
    '<option value="'+esc(JSON.stringify(identity))+'">'+esc(DisplayPreferences.groupLabel(identity))+' · '+num(0)+'</option>'
  ).join('')+'</optgroup>';
}
function bubbleFilterValues(){return [...$('#bubble-filter-form').querySelectorAll('input,select')].map(node=>({id:node.id,value:node.value,disabled:node.disabled}));}
function bubbleFilterSummary(values){
  const current=JSON.stringify(bubbleFilterValues()),applied=JSON.stringify(values || []),items=[];
  for(const row of values || []){
    if(row.disabled||!row.value||row.id==='bubble-basis'&&row.value==='saved')continue;
    const control=document.getElementById(row.id),label=control.closest('label').querySelector(':scope > span');
    const selected=control.tagName==='SELECT'?(control.value===row.value?control.selectedOptions[0]:
      control.querySelector('option[value="'+CSS.escape(row.value)+'"]'))?.textContent:row.value;
    items.push(label.textContent.trim()+': '+(selected || row.value));
  }
  const summary=$('#bubble-filter-summary');summary.textContent=items.length?items.slice(0,2).join(' · ')+(items.length>2?' · +'+num(items.length-2):''):I18n.t('All captured tracks');
  summary.title=items.join(' · ');
  $('#bubble-filter-feedback').textContent=current!==applied?I18n.t('Changes not applied'):I18n.t('Filters applied');
  $('#bubble-filter-panel').dataset.dirty=String(current!==applied);
}
function compactBubbleFilters(){
  const form=$('#bubble-filter-form'),extra=$('#bubble-more-criteria'),panel=form.closest('details'),actions=form.querySelector('.insight-filter-actions');
  panel.id='bubble-filter-panel';form.classList.add('bubble-filter-grid');
  form.append(...extra.querySelector('.insight-extra-grid').children,actions,extra.querySelector('p'));extra.remove();
  const pairs=[];
  for(const [minimum,maximum] of [['bpm-min','bpm-max'],['min','max']]){
    const first=$('#bubble-'+minimum).closest('label'),last=$('#bubble-'+maximum).closest('label'),pair=document.createElement('div');
    pair.className='bubble-filter-pair';first.before(pair);pair.append(first,last);pairs.push(pair);
  }
  pairs[1].before($('#bubble-rating-min').closest('label'));
  const summary=panel.querySelector('summary');summary.removeAttribute('data-i18n');
  summary.innerHTML=I18n.html('Collection filters')+'<span id="bubble-filter-summary"></span>';
  const feedback=document.createElement('p');feedback.id='bubble-filter-feedback';feedback.className='chart-exclusion-note';feedback.setAttribute('role','status');form.append(feedback);
  form.addEventListener('input',()=>bubbleFilterSummary(insightState.bubble.appliedFilters));
  form.addEventListener('change',()=>bubbleFilterSummary(insightState.bubble.appliedFilters));
  const preferences=document.createElement('div');preferences.className='bubble-display-preferences';preferences.innerHTML=DisplayPreferences.controls({sidecars:true});$('.bubble-toolbar').append(preferences);DisplayPreferences.sync();
  const sources=document.createElement('p');sources.id='bubble-key-sources';sources.className='key-source-summary';$('#bubble-map-note').after(sources);
  bubbleFilterSummary([]);
}
for(const [view,keysOnly] of [['tonality',false],['insights',true]]){
  const host=document.createElement('div');host.innerHTML=DisplayPreferences.controls({unknown:!keysOnly,sidecars:true});
  $('#view-'+view+' .section-heading').append(host);DisplayPreferences.sync();if(view==='tonality'){const sources=document.createElement('p');sources.id='tonal-key-sources';sources.className='key-source-summary';$('#tonal-keys').before(sources);}
}
function insightBasisControls(prefix){const saved=$('#'+prefix+'-basis').value==='saved';for(const name of ['from','to'])$('#'+prefix+'-'+name).disabled=saved;}
async function insightSource(prefix){
  const state=insightState[prefix],revision=state.sourceRevision=(state.sourceRevision || 0)+1;
  const info=await api('/api/lab',{feedback:prefix!=='bubble'});
  if(revision!==state.sourceRevision)return false;
  const select=$('#'+prefix+'-snapshot'),shared=window.Journeys?.context(),old=select.value || window.BrowseState?.value(select.id) || shared?.snapshot || insightLastSnapshot;
  labSelect('#'+prefix+'-snapshot',info.snapshots,r=>r.label+' · '+snapshotMoment(r.created),I18n.t("Choose a saved collection snapshot"));
  const scoped=info.snapshots.filter(s=>!shared || s.scope_key===shared.scope_key);
  const wanted=shared?.snapshot || (scoped.some(s=>s.id===old)?old:scoped[0]?.id);
  if(wanted)select.value=wanted;
  if(shared)select.value=info.snapshots.some(s=>s.id===wanted)?wanted:'';else if(!select.value && info.snapshots.length)select.value=info.snapshots[0].id;
  $$('[data-insight-capture="'+prefix+'"]').forEach(button=>button.disabled=!shared && !info.workspace);
  return insightSnapshotOptions(prefix);
}
async function insightSnapshotOptions(prefix,{restore=true}={}){
  const state=insightState[prefix],identity=$('#'+prefix+'-snapshot').value;
  const revision=state.optionsRevision=(state.optionsRevision || 0)+1;
  if(!identity){state.options=null;$('#'+prefix+'-snapshot-note').textContent=I18n.t("Save a collection snapshot in Library lab or capture a loaded XML + ZIP workspace. Saved snapshots remain available after temporary inputs are removed.");return;}
  if(restore)window.BrowseState?.restore($('#'+prefix+'-filter-form'));
  const options=await api('/api/insights/options?'+new URLSearchParams({snapshot:identity,...DisplayPreferences.args()}),{feedback:prefix!=='bubble'});
  if($('#'+prefix+'-snapshot').value!==identity || revision!==state.optionsRevision)return false;
  state.options=options;insightLastSnapshot=identity;
  CloudAnalysis.paint($('#'+prefix+'-provider'),options.cloud_counts);
  const family=$('#'+prefix+'-family'),oldFamily=family.value,genre=$('#'+prefix+'-genre'),oldGenre=genre.value;
  family.innerHTML=("<option value=\"\">"+esc(I18n.t("All families"))+"</option>")+options.families.map(g=>'<option value="'+esc(g.key)+'">'+esc(I18n.t(g.key))+' · '+num(g.tracks)+'</option>').join('');
  if(options.families.some(g=>g.key===oldFamily))family.value=oldFamily;
  genre.innerHTML=("<option value=\"\">"+esc(I18n.t("All saved tags"))+"</option>")+options.genres.map(g=>'<option value="'+esc(JSON.stringify(g))+'">'+esc(g || I18n.t("(blank tag)"))+'</option>').join('');
  if(options.genres.some(g=>JSON.stringify(g)===oldGenre))genre.value=oldGenre;
  const tone=$('#'+prefix+'-tone'),oldTone=tone.value,colour=$('#'+prefix+'-colour'),oldColour=colour.value;
  tone.innerHTML=("<option value=\"\">"+esc(I18n.t("All keys / unknown"))+"</option>")+options.tonality_options.map(key=>'<option value="'+esc(JSON.stringify(key.key))+'">'+esc(key.known?key.label:I18n.t(key.label))+' · '+num(key.tracks)+'</option>').join('');
  if(prefix==='tonal')tone.insertAdjacentHTML('beforeend',tonalMissingOptions(options.tonality_options));
  if(oldTone){let selected;try{selected=JSON.parse(oldTone);}catch{}const identity=JSON.stringify(DisplayPreferences.group(selected));if([...tone.options].some(option=>option.value===identity))tone.value=identity;}
  colour.innerHTML=("<option value=\"\">"+esc(I18n.t("All colours / unknown"))+"</option>")+options.colours.map(c=>'<option value="'+esc(JSON.stringify(c.key))+'">'+esc(c.status==='unknown'?I18n.t('Colour not captured'):c.status==='unassigned'?I18n.t('No assigned colour'):c.label)+' · '+num(c.tracks)+'</option>').join('');
  if(options.colours.some(c=>JSON.stringify(c.key)===oldColour))colour.value=oldColour;
  if(restore)window.BrowseState?.restore($('#'+prefix+'-filter-form'));
  if(prefix==='tonal')updateTonalMatching();
  for(const basis of ['history',"sessions"])$('#'+prefix+'-basis option[value="'+basis+'"]').disabled=!options.history_available;
  if(!options.history_available)$('#'+prefix+'-basis').value='saved';insightBasisControls(prefix);
  $('#'+prefix+'-snapshot-note').textContent=num(options.entries)+" "+I18n.t("captured entries ·")+" "+(options.snapshot.captured?I18n.t("Snapshot")+" "+date(options.snapshot.captured):I18n.t("Capture date unavailable"))+' · '+(options.reference_date?I18n.t("Rediscovery reference")+" "+options.reference_date:I18n.t("Rediscovery date unavailable"))+' · '+(options.history_available?num(options.history_sessions)+" "+I18n.t("saved sessions"):I18n.t("Native session history unavailable"))+'. '+I18n.t('Source files stay unchanged')+'.';
  if(prefix==='bubble'){
    $('#bubble-genre-rules').innerHTML='<dl>'+options.genre_rules.families.map(r=>'<dt>'+esc(I18n.t(r.family))+'</dt><dd>'+esc(r.aliases.join(', '))+'</dd>').join('')+'</dl><p class="subtle">'+esc(options.genre_rules.fallback)+'</p>';
  }
}
async function loadDJInsights(metadataGap){
  if(await insightSource('dj')===false)return;
  if(metadataGap){
    if($('#view-insights').hidden)return;
    $('#dj-filter-form').reset();
    $('#dj-perspective').value='all';
    $('#dj-quality').value=metadataGap;
    insightBasisControls('dj');
    insightState.dj.offset=0;
    BrowseState.remember();
  }
  await loadDJData();
}
async function prepareBubbleSource(read){
  const state=insightState.bubble,revision=++state.revision;
  // A new source selection supersedes an earlier collection list or options read.
  state.sourceRevision=(state.sourceRevision || 0)+1;
  state.optionsRevision=(state.optionsRevision || 0)+1;
  state.sourceLoading=true;
  const current=()=>revision===state.revision&&!$('#view-bubbles').hidden;
  $('#bubble-empty').hidden=true;
  $('#bubble-evidence').textContent=I18n.t('Loading');
  $('#library-bubbles').dataset.state='loading';
  bubbleLoading(true,true);
  try{
    return await read()!==false && current();
  }catch(error){
    if(!current())return false;
    state.options=null;state.appliedSnapshot=null;
    clearBubbleResults('error',I18n.t('The action could not be completed'));
    throw error;
  }finally{
    if(current()){
      state.sourceLoading=false;
      bubbleLoading();
    }
  }
}
async function loadBubbleExplorer(){
  if($('#view-bubbles').hidden)return;
  document.addEventListener('mousemove',inspectBubblePointer,{passive:true});
  if(await prepareBubbleSource(()=>insightSource('bubble')))await loadBubbleData();
}
function suspendBubbleExplorer(){
  const state=insightState.bubble;
  state.revision++;state.sourceRevision=(state.sourceRevision || 0)+1;state.optionsRevision=(state.optionsRevision || 0)+1;
  state.sourceLoading=false;
  document.removeEventListener('mousemove',inspectBubblePointer);
  bubbleLoading();
}
async function loadTonalityInsights(anchor){
  const focused=document.activeElement;
  if(anchor)insightState.tonal.revision++;
  if(await insightSource('tonal')===false)return;
  if(anchor){
    if($('#view-tonality').hidden || $('#tonal-snapshot').value!==anchor.snapshot)return;
    $('#tonal-filter-form').reset();
    $('#tonal-more-criteria').open=false;
    $('#tonal-tone').value=JSON.stringify(anchor.key);
    $('#tonal-key-matching').value='nearby';
    updateTonalMatching();insightBasisControls('tonal');

    const bpm=Number(anchor.bpm),radius=4,maxBpm=10000;
    const tempoKnown=Number.isFinite(bpm) && bpm>0 && bpm<=maxBpm;
    if(tempoKnown){
      $('#tonal-bpm-min').value=Number(Math.max(0,bpm-radius).toFixed(3));
      $('#tonal-bpm-max').value=Number(Math.min(maxBpm,bpm+radius).toFixed(3));
    }
    window.BrowseState?.set('tonal-snapshot',anchor.snapshot);
    window.BrowseState?.remember();
    if(document.activeElement===focused)$(tempoKnown?'#tonal-bpm-min':'#tonal-tone').focus({preventScroll:true});
    await applyInsightFilters('tonal');
    return;
  }
  await loadTonalData();
}
$$('[data-insight-capture]').forEach(button=>button.onclick=wrap(async()=>{
  if(busy)return;await LibraryPreparation.open(undefined,{dj:'insights',bubble:'bubbles',tonal:'tonality'}[button.dataset.insightCapture]);
}));
function insightArgs(prefix,values=null){
  const fields=values?new Map(values.map(row=>[row.id,row.value])):null;
  const get=name=>fields?.has(prefix+'-'+name)?fields.get(prefix+'-'+name):$('#'+prefix+'-'+name).value;
  const args={snapshot:$('#'+prefix+'-snapshot').value,basis:get('basis'),provider:get('provider'),...DisplayPreferences.args()};
  for(const [name,key] of [['search','q'],['family','family'],['usage','usage_filter'],['preparation','preparation'],['bpm-min','bpm_min'],['bpm-max','bpm_max'],['min','min'],['max','max'],['rating-min','rating_min']]){
    const value=get(name);if(value!=='')args[key]=value;
  }
  if(get('genre')!=='')args.genre=JSON.parse(get('genre'));
  for(const name of ['tone','colour'])if(get(name)!=='')args[name]=JSON.parse(get(name));
  if(prefix==='tonal' && get('key-matching')==='nearby' && Object.hasOwn(window.WORKBENCH_KEY_NOTATION.keys,args.tone)){
    args.nearby_key=args.tone;
    delete args.tone;
  }
  if(args.basis!=='saved')for(const name of ['from','to'])if(get(name))args[name]=get(name);
  if(prefix==='dj')for(const [name,key] of [['perspective','perspective'],['quality','quality'],['stars','stars'],['max-plays','max_plays'],['days','days'],['random-mode','random_mode'],['sample','sample'],['seed','seed']])args[key]=$('#dj-'+name).value;
  else {if(prefix==='bubble')args.path=JSON.stringify(insightState.bubble.path);args.perspective='all';}
  return {...args,...CollectionSort.args(prefix+'-tracks')};
}
async function applyInsightFilters(prefix,collapse=false,reveal){
  const state=insightState[prefix];
  if(prefix==='bubble'&&state.sourceLoading)return;
  state.offset=0;
  if(prefix==='bubble'){
    const form=$('#bubble-filter-form'),submit=form.querySelector('[type=submit]'),values=JSON.stringify(bubbleFilterValues());
    state.path=[];state.groupOffset=0;$('#bubble-track-detail').hidden=true;
    form.setAttribute('aria-busy','true');submit.disabled=true;$('#bubble-filter-feedback').textContent=I18n.t('Applying filters…');
    try{
      const applied=await loadBubbleData({apply:true});
      if(collapse&&applied&&JSON.stringify(bubbleFilterValues())===values){
        $('#bubble-filter-panel').open=false;
        $('#bubble-filter-panel>summary').focus({preventScroll:true});
        reveal?.($('#library-bubbles').closest('figure'),{focus:false});
      }
    }
    finally{form.removeAttribute('aria-busy');submit.disabled=false;}
  }
  else if(prefix==='tonal')await loadTonalData(reveal);
  else await loadDJData(reveal);
}
function insightEvidence(context){
  return I18n.t(context.basis_label)+(context.selected_sessions!==null?' · '+num(context.selected_sessions)+" "+I18n.t("sessions")+(context.from?' '+I18n.t('from')+' '+context.from:'')+(context.to?' '+I18n.t('through')+' '+context.to:''):" "+I18n.t("· Lifetime scope of the saved counter; reset history may be incomplete"))+
    (context.history_unresolved_entries && context.basis!=='saved'?' · '+num(context.history_unresolved_entries)+" "+I18n.t("history entries outside the captured collection are excluded"):'')+
    (context.history_undated_entries && context.basis!=='saved'?' · '+num(context.history_undated_entries)+" "+I18n.t("undated entries are excluded when a session-date filter is active"):'')+
    (context.sidecars?.enabled?' · '+DisplayPreferences.sidecarNote(context):'');
}
function insightCards(stats,bubble=false){
  const cards=bubble?[
    [I18n.t("Tracks in branch"),num(stats.entries),I18n.t("Individual library entries")],[I18n.t("Recorded usage"),num(stats.recorded_plays),num(stats.known_usage)+" "+I18n.t("known counters")],
    [I18n.t("Full track duration"),I18n.number(Math.round(stats.full_track_seconds/360)/10,{style:'unit',unit:'hour',unitDisplay:'short'}),I18n.t("Sum of lengths, not time played")],[I18n.t("Unknown usage"),num(stats.unknown_usage),I18n.t("Kept separate from zero")]]:[
    [I18n.t("Tracks in this view"),num(stats.entries),I18n.t("Within the selected perspective")],[I18n.t("Recorded usage"),num(stats.recorded_plays),num(stats.known_usage)+" "+I18n.t("known counters")],
    [I18n.t("No recorded plays"),num(stats.zero_usage),I18n.t("In the selected evidence")],[I18n.t("Unknown usage"),num(stats.unknown_usage),I18n.t("Kept separate from zero")],[I18n.t("With personal stars"),num(stats.rated),I18n.t("Saved ratings above zero")]];
  return cards.map(([title,value,note])=>'<div><span>'+esc(title)+'</span><strong>'+esc(value)+'</strong><small>'+esc(note)+'</small></div>').join('');
}
function insightTempoLine(stats){
  const decimal=v=>insightUnknown(v)?I18n.t("Unknown"):Number(v).toLocaleString(I18n.language,{maximumFractionDigits:1});
  return [[I18n.t("Mean BPM"),decimal(stats.bpm_mean)],[I18n.t("Median BPM"),decimal(stats.bpm_median)],[I18n.t("BPM range"),insightUnknown(stats.bpm_min)?I18n.t("Unknown"):decimal(stats.bpm_min)+'–'+decimal(stats.bpm_max)],[I18n.t("Average length"),insightDuration(stats.duration_mean)],[I18n.t("Median length"),insightDuration(stats.duration_median)]].filter(([,value])=>!DisplayPreferences.get().hide_unknown||value!==I18n.t("Unknown")).map(([label,value])=>'<div><span>'+esc(label)+'</span><b>'+esc(value)+'</b></div>').join('')+'<small>'+num(stats.bpm_known)+" "+I18n.t("known BPM ·")+" "+num(stats.bpm_unknown)+(" "+esc(I18n.t("unknown. Each entry has equal weight; full track length is not time played."))+"</small>");
}
function insightTrackTable(rows,basis,separateKey,snapshot){
  if(!rows.length)return '<p class="subtle">'+esc(I18n.t('No entries match this perspective and these filters. Unknown usage, dates and preparation are not silently treated as known zero.'))+'</p>';
  const labels=['Track / artist','Saved genre',basis,'Personal stars','Preparation','BPM / length',...(separateKey?['Tonality']:[]),'Recorded dates','Local access'];
  const headers=labels.map(label=>'<th>'+esc(I18n.t(label))+'</th>').join('');
  const preparation={manual:'Manual cues',mixed:'Manual + auto',auto:'Only auto',none:'No cues',unknown:'Unknown'};
  const rendered=rows.map(track=>{
    const showReason=track.reason && !['All matching tracks','Most played','Least played · positive counts'].includes(track.reason);
    const key=DisplayPreferences.keyBadge(track.tonality);
    const analysis=track.analysed===true?'Analyzed':track.analysed===false?'Not marked analyzed':'Analysis unknown';
    return `<tr>
      <td><div class="track-cell-line">${TrackPlayback.button(snapshot,track.id)}<button class="insight-track-title text-button" data-insight-open="${esc(track.id)}">${esc(track.title || I18n.t('Untitled track'))}</button></div>${MetadataFlags.badges(track)}
        <span class="insight-track-artist"><bdi>${esc(track.artist || I18n.t('Artist unavailable'))}</bdi>${catalogTrackIdentifier(track.catalog_ids)}</span>
        ${showReason?`<small class="insight-reason">${esc(I18n.t(track.reason))}</small>`:''}</td>
      <td>${esc(track.genre || I18n.t('(blank tag)'))}<span class="insight-track-note">${esc(I18n.t(track.family))}</span></td>
      <td><span class="insight-play-value">${esc(insightValue(track.plays))}</span></td><td>${InlineRating.render(track.id,track.rating)}</td>
      <td>${esc(I18n.t(preparation[track.preparation]))}<span class="insight-track-note">${esc(insightValue(track.manual_cues))} ${esc(I18n.t('Manual cues'))} · ${esc(I18n.t(analysis))}</span></td>
      <td><div class="insight-track-mix">
        <div><span class="insight-track-tempo">${esc(insightValue(track.bpm))}${insightUnknown(track.bpm)?'':' BPM'}</span>
          <span class="insight-track-note">${esc(insightDuration(track.duration))}</span></div>
        ${separateKey?'':key}
      </div></td>
      ${separateKey?`<td>${key}</td>`:''}
      <td>${esc(I18n.t('Last evidence:'))} ${esc(track.evidence_last_date || I18n.t('Unknown'))}
        ${track.evidence_date_after_snapshot?`<span class="insight-track-note">${esc(I18n.t('Date is after snapshot · review'))}</span>`:''}
        <span class="insight-track-note">${esc(I18n.t('Added:'))} ${esc(track.date_added || I18n.t('Unknown'))}</span></td><td>${TrackBrowseFacets.badge(track.file_status)}</td>
    </tr>`;
  }).join('');
  return '<table><thead><tr>'+headers+'</tr></thead><tbody>'+rendered+'</tbody></table>';
}
function renderInsightTracks(prefix,result,snapshot,reload){
  const key=prefix+'-tracks',selector='#'+key,separateKey=prefix==='tonal';
  const tempoFields=separateKey?[['bpm','duration'],'tonality']:[['bpm','duration','tonality']];
  const fields=[['title','artist','id'],['genre','family'],'plays','rating',['preparation','manual_cues','analysed'],...tempoFields,['evidence_last_date','date_added'],'file_status'];
  TrackBrowseFacets.paint(insightBrowse(prefix),result.context.browse_facets);
  $(selector).innerHTML=insightTrackTable(result.rows,result.context.basis_label,separateKey,snapshot);
  bindTrackDetails(selector,snapshot);
  CollectionSort.bind(selector,key,fields,result.rows,async()=>{insightState[prefix].offset=0;await reload();});
}
async function loadDJData(reveal){
  const state=insightState.dj,revision=++state.revision;if(!state.options){state.result=null;TrackBrowseFacets.paint(insightBrowse('dj'),null);$('#dj-tracks').innerHTML=("<p>"+esc(I18n.t("Save or choose a collection snapshot to begin."))+"</p>");for(const id of ['dj-quality-quick','dj-summary','dj-balance','dj-tempo-stats','dj-result-note','dj-count'])$('#'+id).innerHTML='';$('#dj-result-title').textContent=I18n.t("Choose a collection snapshot");$('#dj-evidence').textContent='';$('#dj-csv').hidden=true;$('#dj-save-report').disabled=true;$('#dj-prev').disabled=true;$('#dj-next').disabled=true;return;}
  const args={...insightArgs('dj'),...insightBrowseArgs('dj'),offset:state.offset};$('#dj-tracks').classList.add('insight-loading');
  try{
    const r=await api('/api/insights/tracks?'+new URLSearchParams(args));if(revision!==state.revision)return;state.result=r;
    $('#dj-quality-quick').innerHTML=MetadataFlags.controls(r.quality_counts,r.quality,true);
    $('#dj-quality-quick').querySelectorAll('[data-metadata-flag]').forEach(button=>button.onclick=wrap(async()=>{
      $('#dj-quality').value=button.dataset.metadataFlag;BrowseState.set('dj-quality',button.dataset.metadataFlag);await applyInsightFilters('dj');
    }));
    MetadataFlags.showEnrichment($('#dj-quality-quick'),args.snapshot,r.quality);
    $('#dj-result-title').textContent=insightModes[r.perspective] || r.title;$('#dj-evidence').textContent=insightEvidence(r.context);
    CloudAnalysis.paint($('#dj-provider'),r.context.provider_counts);
    $('#dj-summary').innerHTML=insightCards(r.result_stats);$('#dj-tempo-stats').innerHTML=insightTempoLine(r.result_stats);
    renderInsightTracks('dj',r,args.snapshot,loadDJData);
    $('#dj-result-note').textContent=num(r.scope_stats.entries)+" "+I18n.t("entries in the filtered collection ·")+" "+num(r.eligible)+" "+I18n.t("eligible for this perspective")+(r.seed?' · '+num(r.total)+" "+I18n.t("sampled using seed “")+r.seed+'”':'')+(r.scope_stats.top_ten_play_share!==null?" "+I18n.t("· Top ten entries account for")+" "+num(r.scope_stats.top_ten_play_share)+I18n.t("% of recorded usage in that filtered collection."):'.')+(r.perspective==='rediscover' && !r.rediscovery_date_available?" "+I18n.t("A reliable snapshot reference date is unavailable."):'');
    $('#dj-count').textContent=num(r.total)+(" "+I18n.t("entries")+" \u00b7 ")+(r.total?num(state.offset+1)+'–'+num(Math.min(state.offset+50,r.total)):'0');$('#dj-prev').disabled=!state.offset;$('#dj-next').disabled=state.offset+50>=r.total;
    $('#dj-csv').hidden=false;$('#dj-csv').href='/api/insights/tracks.csv?'+new URLSearchParams({...insightArgs('dj'),...insightBrowseArgs('dj')});$('#dj-save-report').disabled=false;
    $$('[data-dj-preset]').forEach(b=>b.classList.toggle('selected',b.dataset.djPreset===r.perspective));renderGenreBalance();
    ResultNavigation.commit($('#dj-tracks'),args.snapshot);
    reveal?.($('#dj-tracks'),{label:'DJ insights'});
  }finally{if(revision===state.revision)$('#dj-tracks').classList.remove('insight-loading');}
}
function renderGenreBalance(){
  const r=insightState.dj.result;if(!r)return;const groups=r.genre_balance.slice(),order=$('#dj-balance-order').value;
  if(order==='gap')groups.sort((a,b)=>(b.exploration_gap ?? -Infinity)-(a.exploration_gap ?? -Infinity) || b.entries-a.entries);
  if(order==='collection')groups.sort((a,b)=>b.entries-a.entries);
  $('#dj-balance').innerHTML=groups.slice(0,10).map(g=>'<button class="balance-row" data-balance-family="'+esc(g.family)+'"><span>'+esc(I18n.t(g.family))+'<b>'+num(g.entries)+'</b></span><div class="balance-rails"><i class="balance-library" style="width:'+Math.min(100,g.library_share || 0)+'%"></i><i class="balance-plays" style="width:'+Math.min(100,g.play_share || 0)+'%"></i></div><small>'+num(g.recorded_plays)+(" "+I18n.t("Recorded usage")+" \u00b7 ")+num(g.known_usage)+(" "+I18n.t("known counters")+" / ")+num(g.entries)+" "+I18n.t("entries")+(order==='gap'?(g.exploration_gap===null?" "+I18n.t("· insufficient play data"):" "+I18n.t("· gap")+" "+g.exploration_gap.toFixed(1)+" "+I18n.t("percentage points")):'')+'</small></button>').join('') || ("<p class=\"subtle\">"+esc(I18n.t("No groups in this scope."))+"</p>");
  $$('[data-balance-family]').forEach(b=>b.onclick=wrap(async()=>{$('#dj-family').value=b.dataset.balanceFamily;$('#dj-genre').value='';await applyInsightFilters('dj');}));
}
$$('[data-dj-preset]').forEach(b=>b.onclick=wrap(async event=>{
  $('#dj-perspective').value=b.dataset.djPreset;BrowseState.set('dj-perspective',b.dataset.djPreset);
  if(b.dataset.djPreset==='random')$('#dj-seed').value=Array.from(crypto.getRandomValues(new Uint32Array(2))).map(v=>v.toString(16)).join('-');
  await applyInsightFilters('dj',false,ResultNavigation.after(event));
}));
$('#dj-perspective').onchange=wrap(()=>applyInsightFilters('dj'));
$('#dj-quality').onchange=wrap(()=>applyInsightFilters('dj'));
$('#dj-prev').onclick=wrap(async()=>{insightState.dj.offset=Math.max(0,insightState.dj.offset-50);await loadDJData();});
$('#dj-next').onclick=wrap(async()=>{insightState.dj.offset+=50;await loadDJData();});
$('#dj-balance-order').onchange=renderGenreBalance;
$('#dj-save-report').onclick=wrap(async()=>{
  const args={...insightArgs('dj'),...insightBrowseArgs('dj')},r=await api('/api/insights/report',{method:'POST',body:JSON.stringify({snapshot:args.snapshot,filters:args})});
  $('#dj-saved-report').innerHTML=I18n.t("Saved locally with")+" "+num(r.rows)+(" "+esc(I18n.t("ranked rows."))+" "+"<a class=\"text-button\" href=\"")+esc(r.download)+("\">"+esc(I18n.t("Download JSON ↓"))+"</a>");notify(I18n.t("Insight report retained with your Library lab reports"));
});

function bubbleDimensionOptions(){
  const state=insightState.bubble,used=new Set(state.path.map(p=>p.dimension));
  if(used.has(state.dimension))state.dimension=Object.keys(insightDims).find(k=>!used.has(k)) || "tracks";
  $('#bubble-dimension').innerHTML=Object.entries(insightDims).map(([key,label])=>'<option value="'+key+'"'+(used.has(key)?' disabled':'')+'>'+esc(label)+'</option>').join('');$('#bubble-dimension').value=state.dimension;
}
function bubbleSourceAvailability(available){
  for(const id of ['bubble-dimension','bubble-metric','bubble-color','bubble-colour-cloud','bubble-reset'])$('#'+id).disabled=!available;
  if($('#bubble-empty'))$('#bubble-empty').hidden=available;
}
function bubblePlaceholder(message,state){
  invalidateBubbleLabels();
  const svg=$('#library-bubbles');svg.replaceChildren();svg.setAttribute('viewBox','0 0 940 680');svg.dataset.state=state;
  if(!message)return;
  const text=svgNode('text',{x:470,y:320,'text-anchor':'middle',fill:'currentColor','font-size':20});
  bubbleLabelLines(message,65).forEach((line,i)=>{const span=svgNode('tspan',{x:470,dy:i?'1.3em':0});span.textContent=line;text.append(span);});
  svg.append(text);
}
// The grouping selector must contain its choices even before a snapshot exists.
bubbleDimensionOptions();bubbleSourceAvailability(false);
$('#bubble-choose-source')?.addEventListener('click',()=>{
  const group=$('#collection-snapshot-toggle');if(group)group.open=true;const select=$('#bubble-snapshot');select.scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});select.focus({preventScroll:true});
});
function bubbleLoading(map=false,table=false){
  const state=insightState.bubble,svg=$('#library-bubbles'),tracks=$('#bubble-tracks'),waiting=map||table;
  for(const [node,active] of [[svg,map],[tracks,table]]){
    if(active)node.setAttribute('aria-busy','true');else node.removeAttribute('aria-busy');
    node.classList.toggle('insight-loading',active);
  }
  $('#bubble-groups').classList.toggle('insight-loading',map);
  const result=state.result,page=state.trackPage;
  for(const id of ['bubble-dimension','bubble-metric','bubble-colour-cloud','bubble-reset'])$('#'+id).disabled=waiting || !state.options;
  $('#bubble-groups-prev').disabled=waiting || !result?.group_offset;
  $('#bubble-groups-next').disabled=waiting || !result || result.group_offset+60>=result.groups_total;
  $('#bubble-tracks-prev').disabled=waiting || !page?.offset;
  $('#bubble-tracks-next').disabled=waiting || !page || page.offset+50>=page.total;
  $('#bubble-svg').disabled=map || !result?.groups.length;
}
function clearBubbleResults(status,evidence){
  const state=insightState.bubble;state.result=null;state.trackPage=null;
  bubbleNodes=[];bubbleButtons=[];bubbleSelection=-1;
  TrackBrowseFacets.paint(insightBrowse('bubble'),null);
  bubblePlaceholder(status==='error'?I18n.t('The action could not be completed'):null,status);
  for(const id of ['bubble-groups','bubble-summary','bubble-tracks','bubble-breadcrumbs','bubble-group-count','bubble-track-count','bubble-selected','bubble-map-note','bubble-color-note','bubble-key-sources','bubble-provider'])$('#'+id).replaceChildren();
  $('#bubble-evidence').textContent=evidence;
  $('#bubble-csv').hidden=true;$('#bubble-csv').removeAttribute('href');$('#bubble-colour-meanings').hidden=true;
}
function renderBubbleTrackPage(tracks,args){
  const state=insightState.bubble;
  state.offset=tracks.offset;
  state.trackPage={offset:tracks.offset,total:tracks.total};
  renderInsightTracks('bubble',tracks,args.snapshot,()=>loadBubbleData({part:'tracks',page:0}));
  $('#bubble-track-count').textContent=num(tracks.total)+' '+I18n.t('entries')+' · '+
    (tracks.total?num(tracks.offset+1)+'–'+num(Math.min(tracks.offset+50,tracks.total)):'0');
  $('#bubble-csv').hidden=false;$('#bubble-csv').href='/api/insights/tracks.csv?'+new URLSearchParams(args);
}
async function loadBubbleData({apply=false,part='all',page}={}){
  const state=insightState.bubble,snapshot=$('#bubble-snapshot').value;
  if($('#view-bubbles').hidden || state.sourceLoading || (state.options && state.options.snapshot.id!==snapshot))return false;
  const revision=++state.revision;
  bubbleSourceAvailability(Boolean(state.options));
  if(!state.options){
    state.appliedSnapshot=null;
    clearBubbleResults('no-source',I18n.t("Save or choose a collection snapshot to draw the map."));
    bubbleLoading();return false;
  }
  const sourceChanged=state.appliedSnapshot!==snapshot;
  if(sourceChanged){state.path=[];state.offset=0;state.groupOffset=0;}
  const map=part!=='tracks' || sourceChanged || !state.result;
  const table=part!=='groups' || sourceChanged || !state.trackPage;
  if(map)bubbleDimensionOptions();
  const filterValues=apply || sourceChanged || !state.appliedFilters?bubbleFilterValues():state.appliedFilters;
  const args=insightArgs('bubble',filterValues),trackArgs={...args,...insightBrowseArgs('bubble')},groupOffset=part==='groups'?page??state.groupOffset:state.groupOffset;
  const offset=part==='tracks'?page??state.offset:state.offset;
  const current=()=>revision===state.revision && snapshot===$('#bubble-snapshot').value && !$('#view-bubbles').hidden;
  bubbleLoading(map,table);
  if(map){
    if(!state.result)bubblePlaceholder(I18n.t('Loading'),'loading');
    else $('#library-bubbles').dataset.state='loading';
    state.result=null;
  }
  try{
    const mapArgs={...args,dimension:state.dimension,metric:$('#bubble-metric').value,group_offset:groupOffset};
    const [r,tracks]=await Promise.all([
      map?api('/api/insights/bubbles?'+new URLSearchParams(mapArgs),{feedback:false}):null,
      table?api('/api/insights/tracks?'+new URLSearchParams({...trackArgs,offset,presentation:'bubbles'}),{feedback:false}):null
    ]);
    if(!current())return false;
    state.appliedSnapshot=snapshot;state.appliedFilters=filterValues;
    if(part==='all' || sourceChanged)bubbleFilterSummary(filterValues);
    if(r){
      state.result=r;state.groupOffset=r.group_offset;
      if(table || !state.trackPage){
        CloudAnalysis.paint($('#bubble-provider'),r.context.provider_counts);
        $('#bubble-summary').innerHTML=insightCards(r.summary,true);
        $('#bubble-evidence').textContent=insightEvidence(r.context);
        renderBubbleBreadcrumbs(r.context.breadcrumbs);
        renderColourLegend();
      }else renderColourLegend(false);
      renderBubbleMap();
      $('#bubble-key-sources').innerHTML=r.dimension==='tone'?keySourceSummary(r.key_source_counts):'';
      ResultNavigation.commit($('#library-bubbles').closest('figure'),snapshot);
    }
    if(tracks)renderBubbleTrackPage(tracks,trackArgs);
    return true;
  }catch(error){
    if(!current())return false;
    if(map)clearBubbleResults('error','');
    bubbleFilterSummary(state.appliedFilters);
    throw error;
  }finally{if(revision===state.revision)bubbleLoading();}
}

function renderBubbleBreadcrumbs(crumbs){
  $('#bubble-breadcrumbs').innerHTML=("<button data-bubble-back=\"0\">"+esc(I18n.t("Collection"))+"</button>")+crumbs.map((p,i)=>'<span>›</span><button data-bubble-back="'+(i+1)+'">'+esc(p.dimension==='colour'?colourDisplayLabel(p.key,p.label):p.label)+'</button>').join('');
  $$('[data-bubble-back]').forEach(button=>{
    button.onmousedown=event=>{
      // In WebKit even programmatic focus can scroll the breadcrumb away
      // before mouseup. Move focus after a completed navigation instead.
      if(event.button===0)event.preventDefault();
    };
    button.onclick=wrap(async()=>{
      const state=insightState.bubble,depth=Number(button.dataset.bubbleBack),focused=document.activeElement;
      if(state.sourceLoading)return;
      state.dimension=state.path[depth]?.dimension || state.dimension;
      state.path=state.path.slice(0,depth);state.offset=0;state.groupOffset=0;
      $('#bubble-track-detail').hidden=true;
      const loading=loadBubbleData(),revision=state.revision;
      if(await loading && revision===state.revision &&
        (document.activeElement===focused || (!focused?.isConnected && document.activeElement===document.body))){
        $('#bubble-breadcrumbs button:last-child')?.focus({preventScroll:true});
      }
    });
  });
}
const bubblePalette=['#a8d9d0','#b8d8ee','#c7d3f0','#c2e2bd','#b9dfe6','#d7c9ed','#9fcedf','#ccded0','#bed0e1','#b5d4bf'];
function bubbleColor(group,mode=$('#bubble-color').value){
  if(mode==='saved')return group.color_hex || '#d7e1e8';
  if(mode==='preparation')return group.manual_cue_percent===null?'#d7e1e8':group.manual_cue_percent>=75?'#9fd5c5':group.manual_cue_percent>=25?'#b9ddec':'#d1e1f3';
  if(mode==='rating')return group.mean_personal_rating===null?'#d7e1e8':group.mean_personal_rating>=4?'#a6d9c7':group.mean_personal_rating>=2?'#bad7ed':'#d1cae6';
  let h=2166136261;for(const c of group.key || group.label)h=Math.imul(h^c.charCodeAt(0),16777619);return bubblePalette[(h>>>0)%bubblePalette.length];
}
function bubbleTextColor(group,mode=$('#bubble-color').value,fill){
  if(mode!=='saved')return '#17344c';
  const hex=(fill ?? bubbleColor(group,mode)).slice(1),values=[0,2,4].map(i=>parseInt(hex.slice(i,i+2),16)/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);
  const luminance=values[0]*.2126+values[1]*.7152+values[2]*.0722;
  return (luminance+.05)/.05>=1.05/(luminance+.05)?'#000000':'#ffffff';
}
function bubbleWeight(value,metric){
  // #197: the unit follows the interface language, e.g. "5 Min." or "1,2 Std." in German.
  if(metric!=='duration')return num(value);
  return value<3600?I18n.number(Math.round(value/60),{style:'unit',unit:'minute',unitDisplay:'short'}):
    I18n.number(Math.round(value/360)/10,{style:'unit',unit:'hour',unitDisplay:'short'});
}
let bubbleNodes=[],bubbleButtons=[],bubbleSelection=-1;
// The inspector has a fixed height, so a part whose text does not fit scrolls on its own.
// A scrolling part takes a place in the tab order; arrow keys then scroll it.
function bubbleScrollStops(){
  for(const part of $('#bubble-selected').querySelectorAll(':scope>*,.bubble-key-evidence ul')){
    const heading=part.previousElementSibling;
    if(part.scrollHeight>part.clientHeight+1 || part.scrollWidth>part.clientWidth+1){
      part.tabIndex=0;
      if(part.tagName==='UL' && heading?.tagName==='SMALL')part.setAttribute('aria-label',heading.textContent.trim());
    }else{part.removeAttribute('tabindex');part.removeAttribute('aria-label');}
  }
}
new ResizeObserver(bubbleScrollStops).observe($('#bubble-selected'));
function bubbleSelected(index){
  const r=insightState.bubble.result,group=r?.groups[index];
  if(!group || bubbleSelection===index)return;
  for(const nodes of [bubbleNodes,bubbleButtons]){
    nodes[bubbleSelection]?.classList.remove('is-selected');
    nodes[index]?.classList.add('is-selected');
  }
  bubbleSelection=index;
  $('#bubble-selected').innerHTML='<h4>'+esc(group.label)+'</h4><p><b>'+esc(bubbleWeight(group.value,r.metric))+'</b> · '+esc(I18n.t(r.metric_label))+'</p><p>'+num(group.entries)+(" "+I18n.t("entries")+" \u00b7 ")+num(group.unknown_usage)+" "+I18n.t("unknown usage counts ·")+" "+num(group.weight_unknown_entries)+(" "+esc(I18n.t("unknown size inputs"))+"</p><p>"+esc(I18n.t("Mean BPM:"))+" ")+esc(group.bpm_mean===null?I18n.t("Unknown"):group.bpm_mean.toFixed(1))+("</p><small>"+esc(I18n.t("Saved tags behind this category")))+(group.saved_tags_total>8?" "+I18n.t("· first 8 of")+" "+num(group.saved_tags_total):'')+'</small><ul>'+group.saved_tags.map(t=>'<li>'+esc(t.tag)+' · '+num(t.tracks)+'</li>').join('')+'</ul>';
  if(group.source_keys)$('#bubble-selected').insertAdjacentHTML('beforeend','<section class="bubble-key-evidence"><small>'+esc(I18n.t('Original key tags'))+'</small><ul>'+group.source_keys.map(item=>'<li>'+esc(item.value || I18n.t('Unknown / not captured'))+' · '+num(item.tracks)+'</li>').join('')+'</ul></section>');
  bubbleScrollStops();
}
const svgNode=(name,attrs={})=>{const element=document.createElementNS('http://www.w3.org/2000/svg',name);for(const [key,value] of Object.entries(attrs))element.setAttribute(key,value);return element;};
function bubbleLabelLines(label,characters){
  const lines=[];let line='';
  for(const word of label.split(/\s+/)){if(line && (line+' '+word).length>characters){lines.push(line);line=word;}else line+=(line?' ':'')+word;}
  if(line)lines.push(line);
  const visible=lines.length>2?[lines[0],lines.slice(1).join(' ')]:lines;
  return visible.slice(0,2).map(text=>text.length>characters?text.slice(0,characters-1)+'…':text);
}
// Fit in CSS pixels, then convert back to SVG units for display and export.
const bubbleLabelFont=12, bubbleLabelPadding=5;
const bubbleGraphemes=typeof Intl.Segmenter==='function'?new Intl.Segmenter(undefined,{granularity:'grapheme'}):null;
function bubbleCharacters(text){return bubbleGraphemes?Array.from(bubbleGraphemes.segment(text),part=>part.segment):Array.from(text);}
function fitBubbleText(text,width,measure,ellipsis=true){
  if(measure(text)<=width)return text;
  const chars=bubbleCharacters(text),suffix=ellipsis?'…':'';
  if(measure(suffix)>width)return '';
  let low=0,high=chars.length;
  while(low<high){const middle=Math.ceil((low+high)/2);if(measure(chars.slice(0,middle).join('')+suffix)<=width)low=middle;else high=middle-1;}
  return chars.slice(0,low).join('').trimEnd()+suffix;
}
function planBubbleLabel(label,radius,measure){
  const font=bubbleLabelFont;
  const widthAt=baseline=>{
    const y=Math.max(Math.abs(baseline-font),Math.abs(baseline+font*.3));
    return y>=radius?0:2*Math.sqrt(radius*radius-y*y);
  };
  let best=null;
  // Counts remain in the category list and accessible label.
  for(let count=1;count<=4;count++){
    const ys=Array.from({length:count},(_,i)=>(i-(count-1)/2)*font*1.15+font*.35);
    const widths=ys.map(widthAt);if(widths.some(w=>w<font*2))continue;
    let rest=label,lines=[];
    for(let i=0;i<count && rest;i++){
      let line=fitBubbleText(rest,widths[i],measure,i===count-1);
      if(i<count-1 && line.length<rest.length){const boundary=line.lastIndexOf(' ');if(boundary>line.length/3)line=line.slice(0,boundary);}
      if(!line || line==='…')break;
      lines.push(line);rest=rest.slice(line.replace(/…$/u,'').length).trimStart();
    }
    if(!lines.length)continue;
    const score=lines.reduce((n,line)=>n+bubbleCharacters(line.replace(/…$/u,'')).length,0);
    if(!best || score>best.score)best={lines,ys,score};
    if(!rest)break;
  }
  return best;
}
let bubbleLabelFrame=0,bubbleLabelLayout=null,bubbleMeasureContext;
function invalidateBubbleLabels(){
  bubbleLabelLayout=null;
  if(bubbleLabelFrame){cancelAnimationFrame(bubbleLabelFrame);bubbleLabelFrame=0;}
}
function scheduleBubbleLabels(){
  const svg=$('#library-bubbles');
  if(bubbleLabelFrame || document.hidden || $('#view-bubbles').hidden || svg.dataset.state!=='ready')return;
  bubbleLabelFrame=requestAnimationFrame(()=>{bubbleLabelFrame=0;layoutBubbleLabels();});
}
function layoutBubbleLabels(){
  const svg=$('#library-bubbles'),result=insightState.bubble.result;
  if(!result || document.hidden || $('#view-bubbles').hidden || svg.dataset.state!=='ready')return;
  const matrix=svg.getScreenCTM();
  if(!matrix || !svg.getBoundingClientRect().width)return;
  const scale=Math.hypot(matrix.a,matrix.b);if(!(scale>0))return;
  const {fontFamily,direction}=getComputedStyle(svg);
  if(bubbleLabelLayout?.result===result && bubbleLabelLayout.scale===scale &&
     bubbleLabelLayout.fontFamily===fontFamily && bubbleLabelLayout.direction===direction)return;

  if(bubbleMeasureContext===undefined){
    // A detached one-pixel canvas supplies text metrics without drawing a surface.
    const canvas=document.createElement('canvas');canvas.width=canvas.height=1;
    bubbleMeasureContext=canvas.getContext('2d');
  }
  if(!bubbleMeasureContext)return;
  bubbleMeasureContext.font='400 '+bubbleLabelFont+'px '+fontFamily;
  bubbleMeasureContext.direction=direction;
  const measurements=new Map();
  const measure=value=>{
    if(measurements.has(value))return measurements.get(value);
    const width=bubbleMeasureContext.measureText(value).width;
    if(measurements.size<2048)measurements.set(value,width);
    return width;
  };
  const font=bubbleLabelFont/scale,pending=[];
  const writeLines=(text,plan)=>{
    text.replaceChildren(...plan.lines.map((line,i)=>{
      const span=svgNode('tspan',{x:0,y:plan.ys[i]/scale,'font-size':font,'font-weight':'400',class:'bubble-label'});
      span.textContent=line;
      return span;
    }));
  };
  for(const g of svg.querySelectorAll('.bubble-node')){
    const group=result.groups[Number(g.dataset.bubbleIndex)],radius=Number(g.querySelector('circle').getAttribute('r'))*scale-bubbleLabelPadding;
    const previous=g.querySelector('text');
    if(!group || radius<=bubbleLabelFont){previous?.remove();continue;}
    const label=String(group.label).replace(/\s+/gu,' ').trim();
    const best=planBubbleLabel(label,radius,measure);
    if(!best){previous?.remove();continue;}
    const text=svgNode('text',{'text-anchor':'middle','font-family':fontFamily,'font-size':font,fill:bubbleTextColor(group)});
    writeLines(text,best);
    if(previous)previous.replaceWith(text);else g.append(text);
    pending.push({text,label,radius});
  }
  // SVG glyphs can extend beyond their canvas advances. Batch all reads before
  // writing, and retry only the rejected labels with more room at the edges.
  const overflows=({text,radius})=>!Array.from(text.children).every(span=>{
    const b=span.getBBox();
    return Math.hypot(Math.max(Math.abs(b.x),Math.abs(b.x+b.width)),Math.max(Math.abs(b.y),Math.abs(b.y+b.height)))<=radius/scale;
  });
  const retry=[];
  for(const item of pending.filter(overflows)){
    const shorter=planBubbleLabel(item.label,item.radius * 0.8,measure);
    if(!shorter){item.text.remove();continue;}
    writeLines(item.text,shorter);
    retry.push(item);
  }
  // Keep the original padded circle and 12 px type as the final constraints.
  for(const {text} of retry.filter(overflows))text.remove();
  bubbleLabelLayout={result,scale,fontFamily,direction};
}
const bubbleLabelObserver=new ResizeObserver(scheduleBubbleLabels);
bubbleLabelObserver.observe($('#library-bubbles'));
document.fonts?.ready.then(()=>{invalidateBubbleLabels();scheduleBubbleLabels();});
document.addEventListener('visibilitychange',scheduleBubbleLabels);

function bubbleLayoutHash(value){
  let hash=2166136261;for(const character of String(value))hash=Math.imul(hash^character.codePointAt(0),16777619);return hash>>>0;
}
function bubbleLayout(groups,result){
  // Stable source identities seed the arrangement, independently of UI language
  // or colour labels. A bounded pack replaces force animation and random jitter.
  const seed=JSON.stringify([result.snapshot.id || '',result.dimension,result.metric,result.context.breadcrumbs.map(p=>[p.dimension,p.key]),result.group_offset]);
  const order=new Map(groups.map(group=>[group,bubbleLayoutHash(JSON.stringify([seed,group.key]))]));
  const root=d3.hierarchy({children:groups}).sum(d=>d.value || 0).sort((a,b)=>order.get(a.data)-order.get(b.data) || (String(a.data.key)<String(b.data.key)?-1:String(a.data.key)>String(b.data.key)?1:0));
  d3.pack().size([940,680]).padding(28)(root);
  const angle=bubbleLayoutHash(seed)/4294967296*Math.PI*2,cos=Math.cos(angle),sin=Math.sin(angle);
  const nodes=root.children || [];
  for(const node of nodes){
    const x=(node.x-root.x)*1.14,y=(node.y-root.y)*1.14;
    // Uniform rotation and centre-distance expansion cannot introduce overlap;
    // keep every radius unchanged so circle areas still encode the metric.
    node.x=root.x+x*cos-y*sin;node.y=root.y+x*sin+y*cos;
  }
  return nodes;
}
function fitBubbleViewBox(svg,nodes){
  const margin=24;
  const left=Math.min(...nodes.map(node=>node.x-node.r))-margin,top=Math.min(...nodes.map(node=>node.y-node.r))-margin;
  const right=Math.max(...nodes.map(node=>node.x+node.r))+margin,bottom=Math.max(...nodes.map(node=>node.y+node.r))+margin;
  svg.setAttribute('viewBox',[left,top,right-left,bottom-top].join(' '));svg.setAttribute('preserveAspectRatio','xMidYMid meet');
}
function bubbleActionLabel(group,result){
  return group.label+', '+bubbleWeight(group.value,result.metric)+', '+num(group.entries)+' '+I18n.t('entries')+'. '+(result.dimension==='tracks'?I18n.t('Inspect track'):I18n.t('Drill down'));
}
let bubblePointerX, bubblePointerY;
const bubbleSvg=$('#library-bubbles'),bubbleLegend=$('#bubble-groups');
function bubbleIndexFor(event,container){
  const item=event.target.closest?.('[data-bubble-index]');
  return item && container.contains(item)?Number(item.dataset.bubbleIndex):-1;
}
function inspectBubblePointer(event){
  // A focus scroll can put a different category underneath a stationary mouse.
  // Compare viewport coordinates across targets, including moves outside the chart.
  const moved=event.clientX!==bubblePointerX || event.clientY!==bubblePointerY;
  const first=bubblePointerX===undefined;
  bubblePointerX=event.clientX;bubblePointerY=event.clientY;
  if(!moved || (first && document.activeElement?.hasAttribute('data-bubble-index')))return;
  const container=bubbleSvg.contains(event.target)?bubbleSvg:bubbleLegend.contains(event.target)?bubbleLegend:null;
  if(container && !bubbleSvg.hasAttribute('aria-busy'))bubbleSelected(bubbleIndexFor(event,container));
}
const activateBubbleControl=wrap(event=>{
  const group=insightState.bubble.result?.groups[bubbleIndexFor(event,event.currentTarget)];
  if(group)return activateBubbleGroup(group);
});
for(const container of [bubbleSvg,bubbleLegend]){
  container.addEventListener('focusin',event=>{
    if(!bubbleSvg.hasAttribute('aria-busy'))bubbleSelected(bubbleIndexFor(event,container));
  });
  container.addEventListener('click',event=>{
    if(insightState.bubble.result && bubbleIndexFor(event,container)>=0)activateBubbleControl(event);
  });
}
bubbleSvg.addEventListener('keydown',event=>{
  if((event.key==='Enter' || event.key===' ') && bubbleIndexFor(event,bubbleSvg)>=0){
    event.preventDefault();
    if(!event.repeat && insightState.bubble.result)activateBubbleControl(event);
  }
});
function renderBubbleMap(){
  const state=insightState.bubble,r=state.result;if(!r)return;
  invalidateBubbleLabels();
  const svg=bubbleSvg,fragment=document.createDocumentFragment(),mode=$('#bubble-color').value;
  bubbleNodes=[];bubbleButtons=[];bubbleSelection=-1;
  for(const group of r.groups)if(group.label_is_message){group.original_label=group.original_label||group.label;group.label=I18n.t(group.original_label);}
  if(r.dimension==='colour')for(const group of r.groups){group.original_label=group.original_label || group.label;group.label=colourDisplayLabel(group.key,group.original_label);}
  const description=svgNode('desc');description.textContent=I18n.t("Library bubbles ·")+" "+insightDims[r.dimension];fragment.append(description);
  const positive=r.groups.filter(g=>g.value>0);
  svg.dataset.state=positive.length?'ready':'empty';
  if(positive.length){
    const nodes=bubbleLayout(positive,r),indices=new Map(r.groups.map((group,i)=>[group,i]));
    fitBubbleViewBox(svg,nodes);
    for(const node of nodes){
      const group=node.data,g=svgNode('g',{class:'bubble-node',transform:'translate('+node.x+','+node.y+')',role:'button',tabindex:'0','aria-label':bubbleActionLabel(group,r)});
      const index=indices.get(group);
      g.dataset.bubbleIndex=String(index);bubbleNodes[index]=g;
      g.append(svgNode('circle',{r:node.r,fill:bubbleColor(group,mode),stroke:'#ffffff','stroke-width':2}));fragment.append(g);
    }
  }else{
    svg.setAttribute('viewBox','0 0 940 680');
    const message=svgNode('text',{x:470,y:320,'text-anchor':'middle',fill:'currentColor','font-size':20});
    message.textContent=r.groups.length?I18n.t("No positive weights · try sizing by track count"):I18n.t("No entries in this branch");fragment.append(message);
  }
  svg.replaceChildren(fragment);
  $('#bubble-group-title').textContent=insightDims[r.dimension];$('#bubble-group-count').textContent=num(r.groups_total)+(" "+I18n.t("Categories")+" \u00b7 ")+(r.groups_total?num(r.group_offset+1)+'–'+num(Math.min(r.group_offset+60,r.groups_total)):'0');
  if(r.groups.length>15){const hint=document.createElement('span');hint.className='bubble-scroll-hint';hint.textContent=I18n.t('Scroll for more categories');$('#bubble-group-count').append(hint);}
  bubbleLegend.innerHTML=r.groups.map((g,i)=>'<button type="button" class="bubble-group-button" data-bubble-index="'+i+'" aria-label="'+esc(bubbleActionLabel(g,r))+'" title="'+esc(g.label)+'"><i class="bubble-swatch" style="background:'+bubbleColor(g,mode)+'"></i><span>'+esc(g.label)+'</span><b>'+esc(bubbleWeight(g.value,r.metric))+'</b></button>').join('');
  bubbleButtons=[...bubbleLegend.children];
  $('#bubble-map-note').textContent=I18n.t("Area:")+" "+I18n.t(r.metric_label)+'. '+I18n.t('Showing {shown} of {total} categories',{shown:r.groups.length,total:r.groups_total})+(r.groups_total>60?" "+I18n.t("on this page; use Next groups to see the rest"):'')+'. '+num(r.zero_weight_groups)+" "+I18n.t("categories have zero/unknown weight and remain in the list. Compare circle areas within this page; full track length is not time played.");
  if(r.excluded_unknown)$('#bubble-map-note').textContent+=' '+I18n.t('{count} unknown hidden',{count:num(r.excluded_unknown)});
  renderBubbleColorNote(mode);
  if(r.groups.length)bubbleSelected(0);else $('#bubble-selected').replaceChildren();
  scheduleBubbleLabels();
}
function renderBubbleColorNote(mode){
  const notes={group:'Colour identifies categories. Exact counts remain in the list.',
    preparation:'Manual-cue coverage (known entries): blue <25%, cyan 25–74%, green ≥75%. Gray: unknown. Analysis is separate.',
    rating:'Mean saved stars, excluding unrated entries: purple <2; blue 2–3.99; green ≥4. Gray: no ratings.',
    saved:'Saved track colour; gray means no single known colour. Inferred RGB is identified. Cue colours are separate.'};
  $('#bubble-color-note').textContent=I18n.t(notes[mode]);
}
function recolorBubbleMap(){
  const result=insightState.bubble.result;
  if(!result)return;
  const mode=$('#bubble-color').value;
  result.groups.forEach((group,index)=>{
    const color=bubbleColor(group,mode),node=bubbleNodes[index];
    bubbleButtons[index].firstElementChild.style.backgroundColor=color;
    if(node){
      node.firstElementChild.setAttribute('fill',color);
      node.querySelector('text')?.setAttribute('fill',bubbleTextColor(group,mode,color));
    }
  });
  renderBubbleColorNote(mode);
}
async function drillBubble(group){
  const state=insightState.bubble;
  if(!state.result || $('#library-bubbles').getAttribute('aria-busy')==='true')return false;
  const dimension=state.result.dimension;
  if(dimension==='tracks'){
    await openTrackDetails($('#bubble-snapshot').value,group.key);return false;
  }
  if(state.path.length>=8)throw new Error(I18n.t("This branch has reached eight levels. Use a breadcrumb to change direction."));
  state.path.push({dimension,key:group.key});const used=new Set(state.path.map(p=>p.dimension));
  const preferred={family:'genre',genre:'initial',initial:'artist',artist:"tracks",year:'genre',added:'genre',bpm:'genre',rating:'genre',usage:'genre',preparation:'genre',format:'genre',tone:'genre',colour:'family'}[dimension];
  state.dimension=[preferred,'family','genre','initial','artist',"tracks"].find(d=>d && !used.has(d)) || "tracks";state.groupOffset=0;state.offset=0;$('#bubble-track-detail').hidden=true;return await loadBubbleData();
}
async function activateBubbleGroup(group){
  const navigation=drillBubble(group),revision=insightState.bubble.revision;
  if(await navigation && revision===insightState.bubble.revision){
    const breadcrumb=$('#bubble-breadcrumbs button:last-child');
    if(breadcrumb){
      breadcrumb.scrollIntoView({block:'nearest',inline:'nearest',behavior:'instant'});
      breadcrumb.focus({preventScroll:true});
    }
  }
}
$('#bubble-dimension').onchange=wrap(()=>{insightState.bubble.dimension=$('#bubble-dimension').value;return loadBubbleData({part:'groups',page:0});});
$('#bubble-metric').onchange=wrap(()=>loadBubbleData({part:'groups',page:0}));
$('#bubble-color').onchange=()=>{renderColourLegend(false);recolorBubbleMap();};
$('#bubble-reset').onclick=wrap(async()=>{insightState.bubble.path=[];insightState.bubble.dimension='family';insightState.bubble.offset=0;insightState.bubble.groupOffset=0;$('#bubble-track-detail').hidden=true;await loadBubbleData();});
$('#bubble-groups-prev').onclick=wrap(()=>loadBubbleData({part:'groups',page:Math.max(0,insightState.bubble.groupOffset-60)}));
$('#bubble-groups-next').onclick=wrap(()=>loadBubbleData({part:'groups',page:insightState.bubble.groupOffset+60}));
$('#bubble-tracks-prev').onclick=wrap(()=>loadBubbleData({part:'tracks',page:Math.max(0,insightState.bubble.offset-50)}));
$('#bubble-tracks-next').onclick=wrap(()=>loadBubbleData({part:'tracks',page:insightState.bubble.offset+50}));
$('#bubble-svg').onclick=()=>{
  layoutBubbleLabels();
  const original=$('#library-bubbles'),svg=original.cloneNode(true),bounds=original.viewBox.baseVal;svg.setAttribute('xmlns','http://www.w3.org/2000/svg');svg.setAttribute('width',String(Math.ceil(bounds.width)));svg.setAttribute('height',String(Math.ceil(bounds.height)));svg.removeAttribute('aria-busy');
  const description=svgNode('desc');description.textContent=I18n.t("Static visible bubble-map snapshot.")+" "+(insightState.bubble.options?.snapshot.label || I18n.t("Collection"))+" "+I18n.t("· Captured")+" "+(insightState.bubble.options?.snapshot.captured || I18n.t("date unavailable"))+'. '+$('#bubble-map-note').textContent+" "+I18n.t("Branch:")+" "+$('#bubble-breadcrumbs').textContent+'. '+$('#bubble-color-note').textContent;svg.prepend(description);
  const content=new XMLSerializer().serializeToString(svg),blob=new Blob([content],{type:'image/svg+xml;charset=utf-8'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='library-bubbles.svg';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
};

function colourDisplayLabel(key,fallback){
  const options=insightState.bubble.options,colour=options?.colours.find(c=>c.key===key),meaning=colour && options.colour_meanings?.[colour.hex || colour.key];
  const label=colour?.status==='unknown'?I18n.t('Colour not captured'):colour?.status==='unassigned'?I18n.t('No assigned colour'):fallback;
  return meaning?meaning+' · '+label:label;
}
function renderColourLegend(fields=true){
  const options=insightState.bubble.options;if(!options)return;
  $('#bubble-colour-meanings').hidden=!($('#bubble-color').value==='saved' || insightState.bubble.dimension==='colour' || insightState.bubble.path.some(p=>p.dimension==='colour'));
  if(!fields)return;
  $('#colour-meanings-fields').innerHTML=options.colours.filter(c=>c.status==='assigned').map(c=>'<label>'+esc(c.status==='unknown'?I18n.t('Colour not captured'):c.status==='unassigned'?I18n.t('No assigned colour'):c.label)+' · '+num(c.tracks)+(" "+esc(I18n.t("entries"))+"<input data-colour-legend=\"")+esc(c.hex || c.key)+'" value="'+esc(options.colour_meanings?.[c.hex || c.key] || '')+("\" maxlength=\"120\" placeholder=\""+esc(I18n.t("Optional: opener, banger, finale…"))+"\"></label>")).join('') || ("<p class=\"subtle\">"+esc(I18n.t("No assigned colours were captured. Unknown colour data needs a fresh native capture or an XML containing Colour fields."))+"</p>");
}
$('#colour-meanings-form').onsubmit=wrap(async event=>{
  event.preventDefault();const meanings=Object.fromEntries($$('[data-colour-legend]').map(input=>[input.dataset.colourLegend,input.value]));
  const state=insightState.bubble,snapshot=$('#bubble-snapshot').value,options=state.options;
  const r=await api('/api/insights/colour-meanings',{method:'POST',body:JSON.stringify({snapshot,meanings})});
  if($('#bubble-snapshot').value!==snapshot || options!==state.options)return;
  options.colour_meanings=r.meanings;$('#colour-meanings-state').textContent=I18n.t(r.note);
  if(state.result){renderBubbleMap();renderBubbleBreadcrumbs(state.result.context.breadcrumbs);}
});
$('#bubble-colour-cloud').onclick=wrap(async()=>{const s=insightState.bubble;s.path=[];s.dimension='colour';s.offset=0;s.groupOffset=0;$('#bubble-color').value='saved';$('#bubble-metric').value='tracks';await loadBubbleData();});

function renderTonalKeys(keys){
  const headers=['Saved tonality','Entries','Recorded usage','Mean BPM','Median BPM'].map((label,index)=>
    '<th'+(index?' data-sort-type="number"':'')+'>'+esc(I18n.t(label))+'</th>'
  ).join('');
  const cell=(value,digits)=>'<td data-sort-value="'+esc(value)+'">'+
    esc(insightUnknown(value)?I18n.t('Unknown'):I18n.number(value,{maximumFractionDigits:digits}))+'</td>';
  return '<table><thead><tr>'+headers+'</tr></thead><tbody>'+keys.map((key,index)=>
    '<tr><td><button class="text-button" data-tonality-index="'+index+'">'+DisplayPreferences.keyBadge(key.tonality)+'</button></td>'+
    cell(key.entries,0)+cell(key.recorded_plays,0)+cell(key.bpm_mean,1)+cell(key.bpm_median,1)+'</tr>'
  ).join('')+'</tbody></table>';
}

function renderNearbyKeys(keys=[],args={}){
  const summary=$('#tonal-nearby-summary');
  summary.hidden=!keys.length;
  if(!keys.length){summary.replaceChildren();return;}
  const min=args.bpm_min,max=args.bpm_max;
  const bpm=min && max?num(min)+'–'+num(max):min?'≥ '+num(min):max?'≤ '+num(max):'';
  summary.innerHTML='<strong>'+esc(I18n.t('Nearby keys'))+'</strong>'+keys.map(DisplayPreferences.keyBadge).join('')+
    (bpm?'<span class="tonal-nearby-bpm">'+esc(bpm)+' BPM</span>':'');
}

async function reloadAppliedTonalData(){
  const applied=insightState.tonal.appliedArgs;
  if(applied?.snapshot===$('#tonal-snapshot').value)await loadTonalData(undefined,applied);
}

async function loadTonalData(reveal,applied){
  const state=insightState.tonal,revision=++state.revision;if(!state.options){state.result=null;state.appliedArgs=null;TrackBrowseFacets.paint(insightBrowse('tonal'),null);$('#tonal-evidence').textContent=I18n.t("Choose or save a collection snapshot to inspect its keys and tempo.");for(const id of ['tonal-summary','tonal-tempo-stats','tonal-histogram','tonal-keys','tonal-tracks','tonal-count','tonal-key-sources'])$('#'+id).innerHTML='';renderNearbyKeys();$('#tonal-csv').hidden=true;$('#tonal-prev').disabled=true;$('#tonal-next').disabled=true;return;}
  const args=applied
    ? {...applied,...DisplayPreferences.args(),...CollectionSort.args('tonal-tracks')}
    : insightArgs('tonal');
  const trackArgs={...args,...insightBrowseArgs('tonal')};
  const [r,tracks]=await Promise.all([api('/api/insights/tonality?'+new URLSearchParams(args)),api('/api/insights/tracks?'+new URLSearchParams({...trackArgs,offset:state.offset}))]);
  if(revision!==state.revision || args.snapshot!==$('#tonal-snapshot').value)return;
  state.result=r;
  state.appliedArgs=args;
  $('#tonal-evidence').textContent=insightEvidence(r.context);$('#tonal-tempo-stats').innerHTML=insightTempoLine(r.summary);
  renderNearbyKeys(r.context.nearby_keys,args);
  $('#tonal-summary').innerHTML=[[I18n.t("Tracks"),r.summary.entries],[I18n.t("Known tonality"),r.summary.tonality_known],[I18n.t("Unknown tonality"),r.summary.tonality_unknown],[I18n.t("Colour tagged"),r.summary.coloured],[I18n.t("Colour not captured"),r.summary.colour_unknown]].filter(([label])=>!DisplayPreferences.get().hide_unknown||![I18n.t("Unknown tonality"),I18n.t("Colour not captured")].includes(label)).map(([label,value])=>'<div><span>'+esc(label)+'</span><strong>'+num(value)+'</strong></div>').join('');
  const max=Math.max(1,...r.bpm_histogram.map(b=>b.tracks));
  $('#tonal-histogram').innerHTML=r.bpm_histogram.map((b,i)=>'<button class="tempo-band" data-tempo-band="'+i+'"><span>'+esc(b.minimum+'–'+b.maximum)+'</span><span class="hist-bar"><i style="width:'+100*b.tracks/max+'%"></i></span><b>'+num(b.tracks)+'</b></button>').join('')+'<p class="subtle">'+(DisplayPreferences.get().hide_unknown?I18n.t('{count} unknown hidden',{count:num(r.summary.bpm_unknown)}):num(r.summary.bpm_unknown)+" "+I18n.t("entries without known BPM."))+(r.bpm_bands_total>200?" "+I18n.t("First 200 bands shown; narrow the BPM range to inspect unusual values."):'')+'</p>';
  $('#tonal-keys').innerHTML=renderTonalKeys(r.tonalities);
  CloudAnalysis.paint($('#tonal-provider'),r.context.provider_counts);$('#tonal-note').textContent=I18n.t('Key display only; original tags stay unchanged.')+(r.excluded_unknown?' '+I18n.t('{count} unknown hidden',{count:num(r.excluded_unknown)}):'');$('#tonal-key-sources').innerHTML=keySourceSummary(r.key_source_counts);
  renderInsightTracks('tonal',tracks,args.snapshot,reloadAppliedTonalData);
  $('#tonal-count').textContent=num(tracks.total)+(" "+I18n.t("entries")+" \u00b7 ")+(tracks.total?num(state.offset+1)+'–'+num(Math.min(state.offset+50,tracks.total)):'0');$('#tonal-prev').disabled=!state.offset;$('#tonal-next').disabled=state.offset+50>=tracks.total;
  $('#tonal-csv').hidden=false;$('#tonal-csv').href='/api/insights/tracks.csv?'+new URLSearchParams(trackArgs);
  $$('[data-tonality-index]').forEach(b=>b.onclick=wrap(async event=>{
    const key=r.tonalities[Number(b.dataset.tonalityIndex)].tonality;
    $('#tonal-tone').value=JSON.stringify(DisplayPreferences.group(key));
    $('#tonal-key-matching').value='exact';updateTonalMatching();window.BrowseState?.remember();
    await applyInsightFilters('tonal',false,ResultNavigation.after(event));
  }));
  $$('[data-tempo-band]').forEach(b=>b.onclick=wrap(async event=>{
    const band=r.bpm_histogram[Number(b.dataset.tempoBand)];
    $('#tonal-bpm-min').value=band.minimum;$('#tonal-bpm-max').value=band.maximum;window.BrowseState?.remember();
    await applyInsightFilters('tonal',false,ResultNavigation.after(event));
  }));
  ResultNavigation.commit($('#tonal-tracks'),args.snapshot);
  reveal?.($('#tonal-tracks'),{label:'Tonality and tempo'});
}
window.addEventListener('workbench-display-preferences',()=>{
  const view=document.querySelector('.view:not([hidden])')?.id,prefix={'view-bubbles':'bubble','view-insights':'dj','view-tonality':'tonal'}[view];
  if(!prefix)return;
  (async()=>{
    const read=()=>insightSnapshotOptions(prefix,{restore:false});
    if(prefix==='bubble'){
      if(!await prepareBubbleSource(read))return;
      insightState.bubble.groupOffset=0;insightState.bubble.offset=0;await loadBubbleData();
    }else if(await read()!==false){
      if(prefix==='tonal')await loadTonalData();else await loadDJData();
    }
  })().catch(error=>notify(error.message,true));
});
$('#tonal-prev').onclick=wrap(async()=>{insightState.tonal.offset=Math.max(0,insightState.tonal.offset-50);await reloadAppliedTonalData();});
$('#tonal-next').onclick=wrap(async()=>{insightState.tonal.offset+=50;await reloadAppliedTonalData();});
