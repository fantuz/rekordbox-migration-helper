/* Native captures share the collection selector; source files are never mutated. */
window.NativeCollection=(()=>{
  const revisions={review:0};
  const bases=[
    ['path','Same recorded path'],['stale_path','Same current path, recorded sizes differ'],
    ['relative_path','Same relative path under different roots'],['usb_export','rekordbox USB filename matches'],
    ['metadata','Same artist and title'],['isrc','Same recorded ISRC'],
    ['catalog_id','Same confirmed catalog track ID'],['filename_id','Same filename ID hint']
  ];
  const storedBasis=window.BrowseState?.value('native-review-basis');
  const reviewDefaults={offset:0,basis:'path',q:'',sort:'count',direction:'desc',provider:'all',
    criterion:'',confidence:'',review_status:'',flag:'',exact_records:'',min_records:'',min_roots:'',
    sizeChoice:'',size_delta_mode:'',size_delta_limit:''};
  const state={review:{...reviewDefaults,basis:bases.some(([key])=>key===storedBasis)?storedBasis:'path',
    flag:window.BrowseState?.value('native-zero-filter')||''}};
  let staleScope=null,facetRequest=null,restoredBookmark=false,unlinkedSource='',byteTask=null;
  const sizeChoices={
    small_bytes:['Up to 4 KiB','within_bytes','4096'],
    small_percent:['Up to 1%','within_percent','1'],
    large_percent:['Over 1%','above_percent','1'],
    custom_bytes:['Custom byte limit','within_bytes'],
    custom_percent:['Custom percentage limit','within_percent']
  };
  const readOnlyBases=new Set(['stale_path','relative_path','usb_export']);
  const duplicatePresets={
    relative_path:['Same relative path across roots','Group records with the same relative folder and filename under at least two recorded roots.',{basis:'relative_path',min_roots:'2'}],
    stale_path:['Recorded size conflict','Show records at the same current path whose captured sizes disagree.',{basis:'stale_path',criterion:'size_differs'}],
    missing_artist:['Missing artist at the same path','Show same-path groups with at least one blank or placeholder artist.',{basis:'path',flag:'missing_artist'}],
    usb_export:['rekordbox USB path evidence','Show USB filename candidates and recorded original-path links for comparison.',{basis:'usb_export'}]
  };
  const presetFilters={q:'',provider:'all',criterion:'',confidence:'',flag:'',exact_records:'',min_records:'',
    min_roots:'',sizeChoice:'',size_delta_mode:'',size_delta_limit:''};
  const pathRuleLabels={
    collision_suffix:'Collision suffix',truncated_name:'Truncated filename',same_size:'Same recorded size',
    close_duration:'Close recorded duration',recorded_original:'Recorded original path'
  };
  const confidenceTiers={
    same_path:['Same path','All candidates carry the same recorded current path.'],
    normalized_path_size:['Path and size','The recorded paths normalize to the same location and all recorded sizes agree.'],
    metadata_duration:['Tags and duration','Artist and title agree and all recorded durations are within two seconds.'],
    limited:['Limited evidence','Only limited captured evidence supports this group.'],
    conflicting:['Conflicting evidence','Recorded sizes, durations or ISRCs disagree.']
  };
  const keeperReasons={
    manual_cues:'Manual cues gave this record priority.',
    highest_score:'This record had the highest score.',
    tied_score:'Scores tied. The stable track ID broke the tie.',
    no_evidence:'No captured evidence contributed to a keeper score.'
  };
  const labels={unreviewed:'Unreviewed',keep_separate:'Keep separate',candidate:'Candidate for later cleanup'};
  const fileStates=['playable','missing','inaccessible','unverified'];
  const fileStateLabels={playable:'Accessible',missing:'Missing',inaccessible:'Inaccessible',unverified:'Unverified'};
  const fileBadge=status=>'<span class="file-status file-status-'+esc(status)+'">'+text(fileStateLabels[status] || 'Unverified')+'</span>';
  const source=()=>window.Journeys?.context()?.source || '';
  const active=()=>source().startsWith('capture:') || source().startsWith('snapshot:');
  const text=s=>esc(I18n.t(s));
  const numberOrUnknown=value=>value==null?text('Unknown'):esc(I18n.number(value));
  function staleArgs(basis){
    return basis==='stale_path' && staleScope?.source===source()?staleScope.filters:{};
  }
  const {choices,numeric}=BrowseState;
  const byteLimit=numeric(0,true);
  BrowseState.registerBookmark('review',{
    basis:choices(bases.map(([key])=>key)),
    provider:BrowseState.provider,
    criterion:choices(Object.keys(recordedEvidenceMessages)),
    confidence:choices(Object.keys(confidenceTiers)),
    review_status:choices(Object.keys(labels)),
    flag:value=>MetadataFlags.options().some(([key])=>key===value)?value:'',
    min_records:numeric(2,true),
    exact_records:choices(['2']),
    min_roots:choices(['2','3']),
    size_choice:choices(Object.keys(sizeChoices)),
    size_limit:numeric(),
    sort:choices(['title','count','root_count','confidence_tier','duration_spread','recorded_size_delta','review']),
    direction:choices(['asc','desc']),
    min:numeric(),
    max:numeric()
  },()=>{
    if(!active() && !restoredBookmark)return null;
    const {basis,provider,criterion,confidence,review_status,flag,min_records,exact_records,min_roots,
      sizeChoice,size_delta_limit,sort,direction}=state.review;
    const {min,max}=staleArgs(basis);
    return {basis,provider:provider==='all'?'':provider,criterion,confidence,review_status,flag,
      min_records,exact_records,min_roots,size_choice:sizeChoice,
      size_limit:sizeChoice.startsWith('custom_')?size_delta_limit:'',
      sort:sort==='count'?'':sort,direction:direction==='desc'?'':direction,
      min:min==='0'?'':min,max};
  },filters=>{
    const {size_choice,size_limit,min,max,...values}=filters;
    if(values.min_records && values.exact_records){
      delete values.min_records;
      delete values.exact_records;
    }
    const choice=sizeChoices[size_choice];
    const limit=choice?.[2]??(choice?.[1]==='within_bytes'?byteLimit(size_limit):size_limit);
    Object.assign(state.review,reviewDefaults,values);
    if(choice && limit){
      Object.assign(state.review,{sizeChoice:size_choice,size_delta_mode:choice[1],size_delta_limit:limit});
    }
    staleScope=null;
    if(state.review.basis==='stale_path' && (min || max) && Number(min||0)<=Number(max||Infinity)){
      staleScope={source:source(),filters:{min:min||'0',max:max||''}};
    }
    restoredBookmark=true;
  });
  function openStalePaths({min='0',max='',provider='all',hide_metadata_sidecars}={}){
    const filters={min,max};
    if(hide_metadata_sidecars!=null)filters.hide_metadata_sidecars=hide_metadata_sidecars;
    staleScope={source:source(),filters};
    Object.assign(state.review,{basis:'stale_path',q:'',criterion:'',confidence:'',review_status:'',provider,
      flag:'',exact_records:'',min_records:'',min_roots:'',sizeChoice:'',size_delta_mode:'',size_delta_limit:'',
      sort:'count',direction:'desc',offset:0});
    return update('review');
  }
  function openUnlinkedAnalysis(){
    unlinkedSource=source();
    BrowseState.open('review',{basis:'path'});
  }
  function setup(){
    const host=$('#view-review');
    if(!host || host.querySelector('.native-collection'))return;
    const old=document.createElement('div');old.className='workspace-collection';
    while(host.firstChild)old.append(host.firstChild);host.append(old);
    const panel=document.createElement('div');panel.className='native-collection';panel.hidden=true;host.append(panel);
  }
  function playback(id){const s=source();return TrackPlayback.button(s.startsWith('snapshot:')?s.slice(9):s,id);}
  function track(t){
    return '<div class="track-cell-line">'+playback(t.id)+'<strong class="track-cell-title" dir="auto">'+
      esc(t.title || I18n.t('Untitled'))+'</strong></div><div class="track-cell-meta">'+
      (t.artist?'<bdi>'+esc(t.artist)+'</bdi>':'')+catalogTrackIdentifier(t.catalog_ids)+'</div>';
  }
  function pager(view,data){
    const first=data.total?data.offset+1:0,last=Math.min(data.offset+50,data.total);
    return '<nav class="native-pagination" aria-label="'+text('Results pages')+'"><button type="button" class="button secondary" data-native-prev="'+view+'" '+(!data.offset?'disabled':'')+'>'+text('Previous')+'</button><span class="native-page-range" aria-live="polite">'+num(first)+'–'+num(last)+' '+text('of')+' '+num(data.total)+' '+text('results')+'</span><button type="button" class="button secondary" data-native-next="'+view+'" '+(data.offset+50>=data.total?'disabled':'')+'>'+text('Next')+'</button></nav>';
  }
  function heading(field,label,values,cssClass=''){
    const direction=values.sort===field?(values.direction==='asc'?'ascending':'descending'):'none';
    return '<th scope="col" class="'+esc(cssClass)+'" aria-sort="'+direction+'"><button type="button" class="result-sort-button native-global-sort" data-native-sort="'+esc(field)+'" title="'+text(label)+'" aria-label="'+text('Sort all results by')+' '+text(label)+'"><span class="native-sort-label">'+text(label)+'</span></button></th>';
  }
  function selectFilter(name,label,options,current){
    return '<label>'+text(label)+'<select name="'+name+'">'+options.map(([value,caption])=>
      '<option value="'+value+'"'+(value===current?' selected':'')+'>'+text(caption)+'</option>').join('')+'</select></label>';
  }
  function catalogEvidence(evidence){
    if(!evidence)return '';
    if(evidence.confirmed)return catalogTrackIdentifier({[evidence.provider]:{track_id:evidence.track_id}});
    return '<small>'+text('Filename ID hint')+' · <bdi dir="ltr">'+esc(evidence.track_id)+'</bdi></small>';
  }
  function countChips(counts,values){
    const sizes=['','2','3','5','10'];
    const pressed=values.exact_records?'2':values.min_records==='2'?'custom':values.min_records;
    return '<div class="metadata-quick-filters native-record-counts" role="group" aria-label="'+text('Group size')+'">'+
      sizes.map(key=>'<button type="button" class="metadata-flag-filter" data-native-count="'+key+
        '" aria-pressed="'+(pressed===key)+'">'+(key && key!=='2'?esc(num(Number(key)))+'+':text(key?'Exactly 2':'Any group size'))+
        (key?' <b>'+esc(num(counts?.[key]??0))+'</b>':'')+'</button>').join('')+'</div>';
  }
  function presetChips(values){
    return '<div class="metadata-quick-filters native-duplicate-presets" role="group" aria-label="'+text('Duplicate review presets')+'">'+
      Object.entries(duplicatePresets).map(([key,[label,description,filters]])=>{
        const selected=!Object.keys(staleArgs(values.basis)).length &&
          Object.entries({...presetFilters,...filters}).every(([field,value])=>values[field]===value);
        return '<button type="button" class="metadata-flag-filter" data-native-preset="'+key+'" title="'+text(description)+
          '" aria-pressed="'+selected+'">'+text(label)+' <b data-native-preset-count>…</b></button>';
      }).join('')+'</div>';
  }
  function sizeDifference(row){
    const delta=row.recorded_size_delta;
    if(delta==null)return text('Unknown');
    const percent=row.recorded_size_delta_percent;
    return numberOrUnknown(delta)+(percent==null?'':' · '+esc(I18n.number(percent/100,{style:'percent',maximumFractionDigits:2})))+
      (row.recorded_size_known<row.count?' <small>'+text('Partial size evidence')+'</small>':'');
  }
  function pathRules(rules){
    return (rules||[]).filter(key=>Object.hasOwn(pathRuleLabels,key)).map(key=>text(pathRuleLabels[key])).join(' · ');
  }
  function rootEditor(roots){
    return '<div class="native-root-editor"><label>'+text('Recorded root overrides')+
      '<textarea name="custom_roots" rows="3" spellcheck="false" dir="ltr" aria-describedby="native-root-help">'+
      esc(roots.join('\n'))+'</textarea></label><p id="native-root-help" class="subtle">'+
      text('Add one absolute recorded folder per line. Matching paths use the longest override before the detected root.')+
      '</p><button type="button" class="button secondary" data-native-save-roots disabled>'+text('Save roots')+'</button></div>';
  }
  function rootList(roots,label,className){
    if(!roots?.length)return '';
    return '<details class="native-group-roots '+className+'"'+(roots.length<=6?' open':'')+'><summary>'+
      text(label)+' · '+num(roots.length)+'</summary><ul>'+
      roots.map(root=>'<li><code dir="auto">'+esc(root)+'</code></li>').join('')+'</ul></details>';
  }
  function confidenceReason(row){
    const tier=confidenceTiers[row.confidence_tier];
    if(row.confidence_tier==='conflicting'){
      const conflicts=['size_differs','duration_differs','isrc_differs'].filter(key=>row.evidence?.[key]);
      if(conflicts.length)return conflicts.map(key=>I18n.t(recordedEvidenceMessages[key])).join(' · ');
    }
    return tier?I18n.t(tier[1]):'';
  }
  function confidenceLabel(row){
    const tier=confidenceTiers[row.confidence_tier];
    const label=tier?'<span class="native-confidence-label" title="'+esc(confidenceReason(row))+'">'+text(tier[0])+'</span>':'—';
    return label+byteBadge(row.content_hash);
  }
  function byteBadge(proof){
    const identical=proof?.status==='identical';
    const label=identical?I18n.t('Byte-identical when checked'):'';
    return '<span data-native-byte-badge'+(identical?' class="native-confidence-label" title="'+
      esc(label+' · '+snapshotMoment(proof.checked_at))+'"':' hidden')+'>'+esc(label)+'</span>';
  }
  function byteStatus(proof){
    if(!proof)return '';
    const label=proof.status==='identical'?'Byte-identical when checked':'The audio files differ in bytes.';
    return I18n.t(label)+' · '+I18n.t('Read {bytes} on {date}.',{
      bytes:bytes(proof.bytes_read),date:snapshotMoment(proof.checked_at)
    });
  }
  function byteControls(result){
    const options=result.content_hash_options;
    if(!options)return result.content_hash?'<p class="subtle">'+esc(byteStatus(result.content_hash))+'</p>':'';
    return '<section class="native-audio-hash"><p><strong>'+text('Audio byte comparison')+'</strong></p>'+
      '<p class="subtle">'+text('Equal audio files can have different cues, ratings and playlists. Compare library records before removing any.')+'</p>'+
      '<label>'+text('Read budget (MiB)')+' <select data-native-byte-budget>'+
      options.budget_mib.map(value=>'<option value="'+esc(value)+'"'+(value===options.default_budget_mib?' selected':'')+'>'+num(value)+'</option>').join('')+
      '</select></label> <button type="button" class="button secondary" data-native-byte-start>'+text('Compare audio bytes')+
      '</button> <button type="button" class="button secondary" data-native-byte-cancel hidden>'+text('Cancel')+
      '</button><progress data-native-byte-progress max="100" value="0" aria-label="'+text('Audio byte comparison progress')+
      '" hidden></progress><p class="subtle" role="status" data-native-byte-status>'+esc(byteStatus(result.content_hash))+'</p></section>';
  }
  async function paintFacetCounts(select,presets,scope,sidecars,customRoots,reviewStatus){
    const key=JSON.stringify([scope,sidecars,customRoots]);
    if(facetRequest?.key!==key || facetRequest.expires<=Date.now()){
      const pending={key,scope,sidecars,expires:Infinity};
      facetRequest=pending;
      pending.counts=api('/api/collection/duplicate-facets?'+new URLSearchParams({
        source:scope,hide_metadata_sidecars:sidecars
      }),{feedback:false}).then(result=>{
        pending.expires=Date.now()+30000;
        return result;
      }).catch(()=>{
        pending.expires=0;
        return null;
      });
    }
    const pending=facetRequest;
    select.setAttribute('aria-busy','true');
    const result=await pending.counts;
    if(!select.isConnected || scope!==source() || facetRequest!==pending || select.form.elements.review_status.value!==reviewStatus)return;
    select.removeAttribute('aria-busy');
    const counts=result?.basis_counts || {};
    for(const [basis,label] of bases){
      const option=select.querySelector('option[value="'+basis+'"]');
      if(option && Number.isInteger(counts[basis]))option.textContent=I18n.t(label)+' · '+num(counts[basis]);
    }
    return counts;
    for(const button of presets.querySelectorAll('[data-native-preset]')){
      const count=result?.preset_counts?.[button.dataset.nativePreset]?.[reviewStatus];
      button.querySelector('[data-native-preset-count]').textContent=Number.isInteger(count)?num(count):'—';
    }
  }
  function keeperSummary(result){
    const keeper=result.keeper;
    if(!keeper || result.entry_kind==='reference')return '';
    const id=keeper.suggested_track_id;
    const reason=keeperReasons[keeper.reason];
    const selection=id?'<strong>'+text('Suggested keeper')+'</strong> · <bdi>'+esc(keeper.suggested_title || I18n.t('Untitled'))+'</bdi>':
      text('No keeper suggested');
    return '<section class="native-keeper-summary"><p>'+selection+'</p><p class="subtle">'+
      (reason?text(reason)+' ':'')+text('Keeper suggestions are advisory.')+
      '</p><details><summary>'+text('How the keeper score works')+'</summary><p class="subtle">'+
      text('Captured manual cues add 100 points plus 1 per cue up to 10 more. Recent accessible file evidence adds 20. Each saved star adds 4 up to 20. Plays add 1 each up to 20, playlists add 2 each up to 20, and automatic cues add 1 each up to 10. Unknown values add 0.')+
      '</p></details></section>';
  }
  function keeperFields(track){
    const keeper=track.keeper_inputs;
    if(!keeper)return '';
    const observed=fileStateLabels[keeper.accessibility];
    const date=Number.isFinite(keeper.checked_at)?' · '+esc(I18n.date(new Date(keeper.checked_at*1000))):'';
    return [['Keeper score',numberOrUnknown(keeper.score)],['Playlist membership',numberOrUnknown(keeper.playlist_count)],
      ['Saved file accessibility',(observed?text(observed):text('Not checked'))+date]].map(([label,value])=>
      '<div><dt>'+text(label)+'</dt><dd>'+value+'</dd></div>').join('');
  }
  function keeperPlaylists(track){
    const names=track.keeper_inputs?.playlists;
    if(!names?.length)return '';
    return '<details class="native-keeper-playlists"><summary>'+text('Playlist names')+'</summary><ul>'+
      names.map(name=>'<li><bdi>'+esc(name)+'</bdi></li>').join('')+'</ul></details>';
  }
  const separateAnalysisLabel='Each record has its own saved analysis folder';
  function analysisSize(value){
    if(value==null)return text('Unknown');
    const exact=I18n.number(value,{style:'unit',unit:'byte',unitDisplay:'long'});
    return '<span data-analysis-bytes="'+esc(value)+'" title="'+esc(exact)+'">'+esc(bytes(value))+'</span>';
  }
  function analysisMark(group){
    return group.analysis_evidence?.distinct_per_record?
      '<abbr class="native-analysis-mark" role="img" aria-label="'+text(separateAnalysisLabel)+'" title="'+text(separateAnalysisLabel)+'">ANLZ</abbr>':'';
  }
  function groupAnalysis(result){
    const evidence=result.analysis_evidence;
    if(!evidence || result.count<2)return '';
    const state=evidence.distinct_per_record?separateAnalysisLabel:
      evidence.distinct_per_record===false?'Some records share a saved analysis folder.':'Folder evidence is incomplete for this group.';
    const heading='<section class="native-group-analysis"><h4>'+text('Saved analysis folders')+'</h4><p>'+text(state)+'</p>';
    if(!evidence.records_with_folder)return heading+'</section>';
    const values=[
      ['Records with a saved folder',num(evidence.records_with_folder)+' / '+num(result.count)],
      ['Distinct saved folders',num(evidence.folder_count)],
      ['Folders with saved size evidence',num(evidence.folders_with_size)+' / '+num(evidence.folder_count)],
      ['Estimated additional analysis size',analysisSize(evidence.estimated_bytes)]
    ];
    return heading+'<dl>'+
      values.map(([label,value])=>'<div><dt>'+text(label)+'</dt><dd>'+value+'</dd></div>').join('')+'</dl>'+
      (evidence.estimated_bytes==null?'':'<p class="subtle">'+
        text('The estimate uses saved logical bytes from folders assigned only to other records and excludes the suggested keeper’s folder.')+'</p>')+
      '</section>';
  }
  function bindUnlinkedAnalysis(panel,scope){
    const disclosure=panel.querySelector('.native-unlinked-analysis');
    const host=disclosure.querySelector('.native-unlinked-content');
    let loaded=false,loading=false;
    async function loadPage(offset=0,focus=null){
      if(loading)return;
      loading=true;
      host.setAttribute('aria-busy','true');
      host.innerHTML='<p role="status">'+text('Loading')+'</p>';
      try{
        const result=await api('/api/collection/analysis-inventory?'+new URLSearchParams({source:scope,offset}),{feedback:false});
        if(source()!==scope || !host.isConnected)return;
        loaded=true;
        if(result.count==null){
          host.innerHTML='<p>'+text('Run Source analyzer with recursive inventory to capture analysis folders and sizes.')+'</p>';
          return;
        }
        if(!result.count){
          host.innerHTML='<p>'+text('No unlinked analysis folders in this inventory.')+'</p>';
          return;
        }
        const rows=result.rows.map(row=>'<tr><th scope="row"><code dir="auto">'+esc(row.folder)+'</code></th><td>'+
          analysisSize(row.bytes)+'</td></tr>').join('');
        host.innerHTML='<div class="native-unlinked-table"><table><thead><tr><th scope="col">'+text('Folder')+
          '</th><th scope="col">'+text('Recorded size')+'</th></tr></thead><tbody>'+rows+'</tbody></table></div>'+
          '<nav class="native-pagination" aria-label="'+text('Results pages')+'">'+
          '<button type="button" class="button secondary small" data-unlinked-page="prev" '+(result.offset?'':'disabled')+'>'+text('Previous')+'</button>'+
          '<span class="native-page-range" role="status" tabindex="-1">'+num(result.rows.length?result.offset+1:0)+'–'+
          num(result.rows.length?result.offset+result.rows.length:0)+' '+text('of')+' '+num(result.count)+'</span>'+
          '<button type="button" class="button secondary small" data-unlinked-page="next" '+(result.offset+result.limit<result.count?'':'disabled')+'>'+text('Next')+'</button></nav>';
        for(const button of host.querySelectorAll('[data-unlinked-page]'))button.onclick=()=>{
          const direction=button.dataset.unlinkedPage;
          void loadPage(Math.max(0,result.offset+(direction==='next'?result.limit:-result.limit)),direction);
        };
        if(focus && disclosure.open && document.activeElement===document.body){
          (host.querySelector('[data-unlinked-page="'+focus+'"]:enabled') || host.querySelector('.native-page-range')).focus({preventScroll:true});
        }
      }catch{
        loaded=false;
        if(host.isConnected && scope===source())host.innerHTML='<p role="status">'+text('Analysis folder inventory could not be loaded.')+'</p>';
      }finally{
        loading=false;
        host.removeAttribute('aria-busy');
      }
    }
    disclosure.ontoggle=()=>{if(disclosure.open && !loaded)void loadPage();};
  }
  function reviewList(result,values,advancedOpen){
    const readOnly=readOnlyBases.has(values.basis) || result.read_only;
    const filters=selectFilter('mode','Evidence',bases,values.basis)+
      '<label>'+text('Search')+'<input name="query" value="'+esc(values.q)+
      '" placeholder="'+text('Title, artist or library-id:123')+'"></label>';
    const rootChoices=[['','Any'],['2','At least 2 roots'],['3','At least 3 roots']];
    const selected=[recordedEvidenceMessages[values.criterion],confidenceTiers[values.confidence]?.[0],labels[values.review_status],sizeChoices[values.sizeChoice]?.[0],
      values.min_roots && rootChoices.find(([key])=>key===values.min_roots)?.[1]].filter(Boolean);
    const advancedFilters=CloudAnalysis.control('native-review-provider',values.provider)+
      selectFilter('criterion','Evidence criteria',[['','Any'],...Object.entries(recordedEvidenceMessages)],values.criterion)+
      selectFilter('confidence','Confidence',[['','Any'],...Object.entries(confidenceTiers).map(([key,[label]])=>[key,label])],values.confidence)+
      selectFilter('review_status','Review status',[['','Any review status'],...Object.entries(labels)],values.review_status)+
      '<label>'+text('Minimum records')+'<input name="min_records" type="number" min="2" step="1" value="'+esc(values.min_records)+'"></label>'+
      selectFilter('min_roots','Minimum distinct roots',rootChoices,values.min_roots)+
      selectFilter('size_choice','Recorded size difference',[['','Any'],...Object.entries(sizeChoices).map(([key,choice])=>[key,choice[0]])],values.sizeChoice)+
      '<label data-native-custom-size hidden>'+text('Custom size limit')+'<input name="custom_size" type="number" min="0"'+
        ' value="'+esc(values.sizeChoice.startsWith('custom_')?values.size_delta_limit:'')+'"></label>';
    const rows=result.rows.map(row=>{
      const reference=row.entry_kind==='reference';
      const rules=pathRules(row.path_rules);
      const roots=row.root_count==null?text('Unknown'):num(row.root_count);
      const confidence=confidenceLabel(row);
      return `
      <tr>
        <td><strong class="native-candidate-title" dir="auto" title="${esc(row.title)}">${esc(row.title)}</strong><span class="native-candidate-artist" dir="auto" title="${esc(row.artist)}">${esc(row.artist)}</span><div class="track-cell-meta">${catalogEvidence(row.catalog_evidence)}</div>${reference?'<small>'+text('Recorded path link')+'</small>':''}${rules?'<small class="native-path-rule-summary">'+rules+'</small>':''}</td>
        <td class="native-count"><span class="native-record-count-value">${num(row.count)}</span>${analysisMark(row)}${row.root_count==null?'':'<small class="native-roots-inline">'+text('Roots')+' · '+roots+'</small>'}${row.confidence_tier?'<small class="native-confidence-inline">'+confidence+'</small>':''}</td>
        <td class="native-roots">${roots}</td>
        <td class="native-confidence">${confidence}</td>
        <td class="native-spread">${row.duration_spread==null?text('Unknown'):esc(I18n.number(row.duration_spread))}</td>
        <td class="native-size-delta">${sizeDifference(row)}</td>
        ${readOnly?'':'<td class="native-review-state">'+text(labels[row.review] || 'Unreviewed')+'</td>'}
        <td><button class="button secondary" data-native-group="${esc(row.id)}">${text('Review')}</button></td>
      </tr>`;
    }).join('');
    const references=result.reference_count?' · '+num(result.reference_count)+' '+text(result.reference_count===1?'Recorded path link':'Recorded path links'):'';
    return `
      <div class="native-review-shortcuts">
        ${presetChips(values)}
        <p class="subtle native-review-preset-note">${text('Presets replace the other review filters. Counts cover the loaded snapshot and selected review status.')}</p>
        <div class="native-metadata-filters">${MetadataFlags.controls(result.flag_counts,values.flag)}</div>
        ${values.basis==='metadata'?'<p class="subtle native-metadata-basis">'+
          text('Same artist and title needs meaningful saved values in both fields. Blank and placeholder values are skipped.')+
          ' <button type="button" class="text-button" data-review-missing-artists>'+text('Review missing artists in DJ Insights')+'</button></p>':''}
      </div>
      <div class="review-workspace native-review-workspace">
        <article class="wide-card review-candidates">
          <h2>${text('Captured duplicate candidates')}</h2>
          <div class="native-review-links">
            <button type="button" class="text-button" data-cleanup-from="review">${text('Collection cleanup')}</button>
            <details class="native-unlinked-analysis"><summary>${text('Unlinked analysis folders')}</summary><div class="native-unlinked-content"></div></details>
          </div>
          <details class="native-review-note"><summary>${text('Details')}</summary><p>${esc(result.note)}</p><p>${text('Filename ID hints are inferred from the filename. Confirm the store listing before using an ID.')}</p><p>${text('Recorded size conflicts may reflect changed tags or audio. Size difference alone cannot identify the cause.')}</p></details>
          <form class="native-filter">
            ${filters}<button type="submit" class="button">${text('Apply')}</button>
            <details class="native-review-more"${advancedOpen?' open':''}>
              <summary>${text('Metadata and media filters')}${selected.length?' <span class="subtle">'+selected.map(text).join(' · ')+'</span>':''}</summary>
              <div class="native-review-more-controls">${advancedFilters}</div>
              ${readOnly?'<p class="subtle">'+text('This evidence mode is read-only. Its entries are unreviewed.')+'</p>':''}
              ${values.basis==='relative_path'?rootEditor(result.custom_roots||[]):''}
            </details>
            <div class="native-quick-filters">
              ${countChips(result.record_counts,values)}
            </div>
          </form>
          <p class="native-result-count">${num(result.groups)} ${text('candidate groups')} · ${esc(trackCount(result.tracks))}${references}</p>
          ${result.rows.length?'':'<p class="subtle" role="status">'+text('No groups in this scope. Choose different evidence or clear filters.')+'</p>'}
          <div class="native-table">
            <table data-sort-scope="server"><thead><tr>
              ${heading('title','Track',values)+heading('count','Records',values,'native-count')+
                heading('root_count','Roots',values,'native-roots')+
                heading('confidence_tier','Confidence',values,'native-confidence')+
                heading('duration_spread','Duration spread',values,'native-spread')+
                heading('recorded_size_delta','Recorded size delta (bytes)',values,'native-size-delta')+
                (readOnly?'':heading('review','Review status',values,'native-review-state'))}
              <th scope="col" class="native-action">${text('Review')}</th>
            </tr></thead><tbody>${rows}</tbody></table>
          </div>
          ${pager('review',result)}
        </article>
        <section class="native-detail" id="native-review-detail">
          <div class="detail-empty"><h3>${text('Review')}</h3><p>${text('Compare captured records')}</p></div>
        </section>
      </div>`;
  }
  async function load(reveal){
    setup();const panel=$('#view-review .native-collection'),old=$('#view-review .workspace-collection');
    if(!panel)return;
    panel.hidden=!active();old.hidden=active();if(!active())return;
    const scope=source(),revision=++revisions.review,values=state.review;
    panel.setAttribute('aria-busy','true');
    // Preserve the current page while the next complete-dataset sort is requested.
    // api() displays the shared Loading / Waiting indicator for slow responses.
    if(!panel.querySelector('.native-table') || panel.dataset.loadedScope!==scope)
      panel.innerHTML='<p role="status">'+text('Loading')+'</p>';
    let r,params;
    try{
      const {sizeChoice:_,...filters}=values;
      params={source:scope,...filters,...DisplayPreferences.args(),...staleArgs(values.basis)};
      r=await api('/api/collection/duplicates?'+new URLSearchParams(params));
    }finally{
      if(revision===revisions.review)panel.removeAttribute('aria-busy');
    }
    if(scope!==source() || revision!==revisions.review)return;
    const advancedOpen=panel.querySelector('.native-review-more')?.open;
    ReviewWorkspace.dispose(panel.querySelector('.review-workspace'));
    panel.dataset.loadedScope=scope;
    panel.innerHTML=reviewList(r,values,advancedOpen);
    bindUnlinkedAnalysis(panel,scope);
    if(scope===unlinkedSource){
      unlinkedSource='';
      if(!panel.closest('.view').hidden)panel.querySelector('.native-unlinked-analysis').open=true;
    }
    restoredBookmark=false;
    BrowseState.commit('review');
    const filters=panel.querySelector('.native-metadata-filters');
    panel.querySelector('.native-review-note').insertAdjacentHTML('beforeend','<p>'+text('Filter groups containing flagged records. Keep all siblings visible for comparison.')+'</p>');
    filters.querySelectorAll('[data-metadata-flag]').forEach(button=>button.onclick=wrap(async event=>{
      values.flag=button.dataset.metadataFlag;values.offset=0;BrowseState.set('native-zero-filter',values.flag);
      await load(ResultNavigation.after(event));
    }));
    const providerControl=panel.querySelector('[data-cloud-analysis-provider]');CloudAnalysis.paint(providerControl,r.cloud?.counts);
    const display=document.createElement('div');
    display.innerHTML=DisplayPreferences.controls({keys:false,unknown:false,sidecars:true});
    panel.querySelector('.native-review-more-controls').append(display);DisplayPreferences.sync();
    const explanation=document.createElement('p');
    explanation.textContent=I18n.t(CloudAnalysis.note);
    panel.querySelector('.native-review-note').append(explanation);
    const noteText=DisplayPreferences.sidecarNote(r);
    if(noteText){
      const note=document.createElement('p');
      note.className='subtle cloud-analysis-note';
      note.textContent=noteText;
      panel.querySelector('.native-filter').after(note);
    }
    const form=panel.querySelector('form'),fields=form.elements;
    fields.mode.title=I18n.t('Same recorded path is used first. Workbench remembers your choice in this tab. Counts cover the selected collection before review filters.');
    const presets=panel.querySelector('.native-duplicate-presets');
    const refreshCounts=()=>paintFacetCounts(fields.mode,presets,scope,params.hide_metadata_sidecars,r.custom_roots||[],fields.review_status.value);
    fields.review_status.onchange=()=>{void refreshCounts();};
    presets.querySelectorAll('[data-native-preset]').forEach(button=>button.onclick=wrap(async event=>{
      const [, , filters]=duplicatePresets[button.dataset.nativePreset];
      staleScope=null;
      Object.assign(values,presetFilters,filters,{review_status:fields.review_status.value,offset:0});
      BrowseState.set('native-review-basis',values.basis);
      BrowseState.set('native-zero-filter',values.flag);
      await load(ResultNavigation.after(event));
    }));
    const missingArtists=panel.querySelector('[data-review-missing-artists]');
    if(missingArtists)missingArtists.onclick=wrap(()=>MetadataFlags.openGaps(scope,'missing_artist'));
    const saveRoots=form.querySelector('[data-native-save-roots]');
    if(saveRoots){
      const rootInput=fields.custom_roots;
      const roots=()=>rootInput.value.split(/\r?\n/).map(line=>line.trim()).filter(Boolean);
      rootInput.oninput=()=>{saveRoots.disabled=JSON.stringify(roots())===JSON.stringify(r.custom_roots||[]);};
      saveRoots.onclick=wrap(async()=>{
        const focused=document.activeElement===saveRoots;
        saveRoots.disabled=true;rootInput.disabled=true;
        try{
          await api('/api/collection/duplicate-roots',{method:'POST',body:JSON.stringify({source:scope,roots:roots()})});
          if(facetRequest?.scope===scope)facetRequest=null;
          if(source()!==scope || $('#view-review').hidden || values.basis!=='relative_path')return;
          values.offset=0;
          await load();
          if(focused && source()===scope && !$('#view-review').hidden && document.activeElement===document.body)
            panel.querySelector('[name="custom_roots"]')?.focus({preventScroll:true});
        }finally{
          if(form.isConnected){rootInput.disabled=false;rootInput.oninput();}
        }
      });
    }
    const minimum=fields.min_records,sizeInput=fields.custom_size;
    function customSize(){
      const choice=sizeChoices[fields.size_choice.value];
      const custom=Boolean(choice && choice[2]==null);
      sizeInput.closest('[data-native-custom-size]').hidden=!custom;
      sizeInput.required=custom;sizeInput.disabled=!custom;
      sizeInput.step=choice?.[1]==='within_bytes'?'1':'any';
      sizeInput.max=choice?.[1]==='within_bytes'?String(Number.MAX_SAFE_INTEGER):'';
    }
    customSize();
    fields.size_choice.onchange=customSize;
    async function applyFilters(event,preset=null){
      const basis=fields.mode.value,sizeChoice=fields.size_choice.value,choice=sizeChoices[sizeChoice];
      const minRecords=preset===null?minimum.value:preset==='2'?'':preset;
      if(basis==='stale_path' && values.basis!==basis)staleScope=null;
      if(basis!==values.basis)BrowseState.set('native-review-basis',basis);
      Object.assign(values,{q:fields.query.value,provider:fields.provider.value,basis,
        criterion:fields.criterion.value,confidence:fields.confidence.value,
        review_status:fields.review_status.value,
        offset:0,min_records:minRecords,exact_records:preset===null?(minRecords?'':values.exact_records):preset==='2'?'2':'',
        min_roots:fields.min_roots.value,
        sizeChoice,size_delta_mode:choice?.[1]||'',size_delta_limit:choice?.[2]??(choice?sizeInput.value:'')});
      await load(ResultNavigation.after(event));
    }
    form.onsubmit=wrap(async event=>{event.preventDefault();await applyFilters(event);});
    form.querySelectorAll('[data-native-count]').forEach(button=>button.onclick=wrap(async event=>{
      minimum.value=Number(button.dataset.nativeCount)>2?button.dataset.nativeCount:'';
      if(form.reportValidity())await applyFilters(event,button.dataset.nativeCount);
    }));
    panel.querySelectorAll('[data-native-sort]').forEach(button=>button.onclick=wrap(async()=>{
      const field=button.dataset.nativeSort;
      values.direction=values.sort===field&&values.direction==='asc'?'desc':'asc';
      values.sort=field;values.offset=0;
      await load();
      panel.querySelector('[data-native-sort="'+field+'"]')?.focus({preventScroll:true});
    }));
    panel.querySelector('[data-native-prev]').onclick=wrap(async()=>{values.offset=Math.max(0,values.offset-50);await load();});
    panel.querySelector('[data-native-next]').onclick=wrap(async()=>{values.offset+=50;await load();});
    ReviewWorkspace.refresh(panel.querySelector('.review-workspace'),panel.querySelector('.native-detail'),[],false);
    panel.querySelectorAll('[data-native-group]').forEach(b=>{b.setAttribute('aria-controls','native-review-detail');b.setAttribute('aria-current','false');b.onclick=wrap(()=>detail(b.dataset.nativeGroup,0,b));});
    const results=panel.querySelector('.native-table');
    ResultNavigation.commit(results,scope);
    reveal?.(results,{reset:true,label:'Duplicate review'});
    void refreshCounts().then(counts=>{
      // A first visit lands on the first evidence kind that has groups, not on an empty table.
      if(!counts || window.BrowseState?.value('native-review-basis') || values.basis!=='path' || counts.path!==0
        || scope!==source() || revision!==revisions.review || !panel.isConnected)return;
      const next=bases.map(([key])=>key).find(key=>counts[key]>0);
      if(!next)return;
      values.basis=next;values.offset=0;BrowseState.set('native-review-basis',next);
      void load();
    });
  }
  function bindByteComparison(host,root,id,groupQuery,initialProof){
    const panel=host.querySelector('.native-audio-hash');
    if(!panel)return;
    const url='/api/collection/duplicates/'+encodeURIComponent(id)+'/verify-bytes?'+new URLSearchParams(groupQuery);
    const start=panel.querySelector('[data-native-byte-start]'),budget=panel.querySelector('[data-native-byte-budget]');
    const cancel=panel.querySelector('[data-native-byte-cancel]'),progress=panel.querySelector('[data-native-byte-progress]');
    const status=panel.querySelector('[data-native-byte-status]');
    let proof=initialProof;
    function paint(task,result){
      if(!panel.isConnected)return;
      if(result){
        proof=result;
        const trigger=[...root.querySelectorAll('[data-native-group]')].find(button=>button.dataset.nativeGroup===id);
        [host,trigger?.closest('tr')].filter(Boolean).forEach(container=>{
          container.querySelectorAll('[data-native-byte-badge]').forEach(node=>node.outerHTML=byteBadge(result));
        });
      }
      start.disabled=budget.disabled=!!task;
      progress.hidden=!task;
      progress.value=task?.state?.progress||0;
      cancel.hidden=!task?.id;
      cancel.disabled=Boolean(task?.state?.cancel_requested || task?.cancelling);
      const message=task?.state?.message || 'Checking local audio files for comparison';
      status.textContent=task?I18n.t(message):byteStatus(proof);
    }
    if(byteTask?.url===url){byteTask.paint=paint;paint(byteTask);}
    cancel.onclick=wrap(async()=>{
      const task=byteTask;
      if(!task?.id || task.url!==url || cancel.disabled)return;
      task.cancelling=true;task.paint(task);
      try{await api('/api/tasks/'+encodeURIComponent(task.id)+'/cancel',{method:'POST',body:'{}'});}
      catch(error){task.cancelling=false;task.paint(task);throw error;}
    });
    start.onclick=wrap(async()=>{
      if(byteTask)throw new Error(I18n.t('An audio byte comparison is already running.'));
      const task=byteTask={url,paint,id:null,state:null,cancelling:false};
      task.paint(task);
      let result;
      try{
        const request=await api(url,{method:'POST',feedback:false,body:JSON.stringify({budget_mib:Number(budget.value)})});
        task.id=request.job;
        task.paint(task);
        result=await poll(task.id,null,Symbol(),{scoped:true,onProgress:state=>{task.state=state;task.paint(task);}});
      }finally{
        if(byteTask===task)byteTask=null;
        task.paint(null,result);
      }
    });
  }
  async function detail(id,offset=0,trigger=null){
    const scope=source(),revision=++revisions.review,basis=state.review.basis;
    const root=$('#view-review .native-review-workspace'),host=root.querySelector('.native-detail');
    host.innerHTML='<p>'+text('Loading')+'</p>';
    ReviewWorkspace.refresh(root,host);ReviewWorkspace.present(root,trigger);
    root.querySelectorAll('[data-native-group]').forEach(button=>button.setAttribute('aria-current',String(button.dataset.nativeGroup===id)));
    const groupQuery={source:scope,basis,...DisplayPreferences.args(),...staleArgs(basis),provider:state.review.provider};
    const r=await api('/api/collection/duplicates/'+encodeURIComponent(id)+'?'+new URLSearchParams({...groupQuery,offset}));
    if(scope!==source() || revision!==revisions.review)return;
    const hadFocus=host.contains(document.activeElement);
    const stale=basis==='stale_path',reference=r.entry_kind==='reference';
    const readOnly=readOnlyBases.has(basis) || r.read_only;
    const fields=[['duration','Duration (seconds)'],['recorded_size','Recorded size (bytes)'],['rating','Rating'],
      ['play_count','Play count'],['manual_cues','Manual cues'],['auto_cues','Automatic cues'],['isrc','ISRC'],
      ['recorded_size_delta_from_min','Difference from smallest recorded size (bytes)']];
    const scopeMessage=reference?'These paths were captured on the same library record.':
      stale?'Same-path size conflicts show recorded evidence only. Review the file before deciding which record is stale.':
      readOnly?'Path evidence is advisory. Review the recorded paths before making changes.':
      'Review notes are saved locally. Merging and path edits require the XML + ZIP export workspace.';
    const actions=readOnly?'':'<div class="native-review-actions"><label>'+text('Review status')+'<select class="native-status">'+
      Object.entries(labels).map(([v,l])=>'<option value="'+v+'" '+(v===r.review?'selected':'')+'>'+text(l)+'</option>').join('')+
      '</select></label><button class="button native-save">'+text('Save review')+'</button></div>';
    const groupRules=pathRules(r.path_rules);
    const tier=confidenceTiers[r.confidence_tier];
    const stripped=JSON.stringify(r.stripped_roots)===JSON.stringify(r.roots)?null:r.stripped_roots;
    const recordedPath=(label,path)=>'<div class="native-record-path"><span>'+text(label)+'</span><code dir="auto">'+esc(path||'')+'</code></div>';
    host.innerHTML='<article class="wide-card"><p class="native-review-scope">'+text(scopeMessage)+'</p>'+
      (tier?'<p class="subtle native-detail-confidence"><strong>'+text('Confidence')+'</strong> · '+text(tier[0])+
        ' · '+esc(confidenceReason(r))+byteBadge(r.content_hash)+'</p>':'')+
      keeperSummary(r)+
      groupAnalysis(r)+
      byteControls(r)+
      (groupRules?'<p class="subtle native-group-path-rules">'+groupRules+'</p>':'')+
      rootList(r.roots,'Recorded roots','native-recorded-roots')+
      rootList(stripped,'Prefixes removed for matching','native-stripped-roots')+
      '<p class="native-detail-size-delta">'+text('Recorded size delta (bytes)')+' · '+sizeDifference(r)+'</p>'+
      '<div class="native-compare-records">'+r.rows.map(t=>{
        const rules=pathRules(t.path_rules);
        const suggested=!reference && r.keeper?.suggested_track_id===String(t.id);
        return '<article class="native-compare-record" data-file-track="'+esc(t.id)+'"><header>'+track(t)+
          '<span class="native-file-status">'+fileBadge('unverified')+'</span>'+MetadataFlags.badges(t)+
          (suggested?'<span class="native-keeper-badge">'+text('Suggested keeper')+'</span>':'')+'</header><dl>'+
          fields.map(([field,label])=>'<div><dt>'+text(label)+'</dt><dd>'+
            (field==='rating'&&!readOnly?InlineRating.render(t.id,t.rating,scope):field.startsWith('recorded_size')?numberOrUnknown(t[field]):esc(t[field] ?? I18n.t('Unknown')))+'</dd></div>').join('')+
          (t.tonality?'<div><dt>'+text('Tonality')+'</dt><dd>'+DisplayPreferences.keyBadge(t.tonality)+'</dd></div>':'')+
          keeperFields(t)+'</dl>'+keeperPlaylists(t)+recordedPath('Current path',t.current_path)+
          (r.analysis_evidence && t.analysis_path?recordedPath('Analysis path',t.analysis_path):'')+
          (t.original_path && t.path_rules?.includes('recorded_original')?recordedPath('Recorded original path',t.original_path):'')+
          (rules?'<p class="subtle native-track-path-rules">'+rules+'</p>':'')+'</article>';
      }).join('')+'</div>'+pager('detail',r)+actions+'</article>';
    bindByteComparison(host,root,id,groupQuery,r.content_hash);
    host.querySelector('[data-native-prev]').onclick=wrap(()=>detail(id,Math.max(0,offset-50)));
    host.querySelector('[data-native-next]').onclick=wrap(()=>detail(id,offset+50));
    if(!readOnly)host.querySelector('.native-save').onclick=wrap(async()=>{
      const status=host.querySelector('.native-status').value;
      await api('/api/collection/duplicates/'+encodeURIComponent(id)+'/review',{method:'POST',body:JSON.stringify({source:scope,basis,status})});
      if(facetRequest?.scope===scope)facetRequest=null;
      if(scope!==source() || revision!==revisions.review || !root.isConnected || root.closest('[hidden]'))return;
      if(state.review.review_status && status!==state.review.review_status){
        state.review.offset=0;await load();notify(I18n.t('Review saved locally'));return;
      }
      // Update only the affected row: replacing the whole list loses the
      // user's scroll position and can race with scroll anchoring in browsers.
      const trigger=[...root.querySelectorAll('[data-native-group]')].find(button=>button.dataset.nativeGroup===id);
      const cell=trigger?.closest('tr')?.querySelector('.native-review-state');
      if(cell)cell.textContent=I18n.t(labels[status] || 'Unreviewed');
      const statusFilter=root.querySelector('select[name="review_status"]');
      if(statusFilter?.value)statusFilter.dispatchEvent(new Event('change'));
      await detail(id,offset);notify(I18n.t('Review saved locally'));
    });
    ReviewWorkspace.refresh(root,host,['.native-review-actions']);
    // Availability is advisory: a record is never deleted or excluded
    // automatically because a disk is disconnected or access is denied.
    const evidence=document.createElement('div');
    evidence.className='native-file-evidence';
    evidence.innerHTML='<p>'+text('Local file evidence is advisory; unavailable files are not duplicates to delete.')+'</p><div class="native-file-summary" role="status"></div><label>'+text('File evidence')+'<select class="native-file-filter"><option value="all">'+text('All records')+'</option>'+fileStates.map(k=>'<option value="'+k+'">'+text(fileStateLabels[k])+'</option>').join('')+'</select></label><button type="button" class="button secondary native-file-refresh">'+text('Refresh file evidence')+'</button>';
    const cards=host.querySelector('.native-compare-records');
    cards.before(evidence);
    const selector=evidence.querySelector('.native-file-filter');
    const refresh=evidence.querySelector('.native-file-refresh');
    let current=null;
    selector.onchange=()=>{
      for(const card of cards.querySelectorAll('[data-file-track]'))
        card.hidden=Boolean(current && selector.value!=='all' && current[card.dataset.fileTrack]!==selector.value);
    };
    function paintEvidence(){
      const counts=Object.fromEntries(fileStates.map(k=>[k,0]));
      for(const card of cards.querySelectorAll('[data-file-track]')){
        const status=current?.[card.dataset.fileTrack]||'unverified';counts[status]++;
        card.querySelector('.native-file-status').innerHTML=fileBadge(status);
      }
      evidence.querySelector('.native-file-summary').innerHTML=fileStates.map(k=>fileBadge(k)+' '+num(counts[k])).join(' · ');selector.onchange();
    }
    cards.addEventListener('workbench-file-status',event=>{
      const card=event.target.closest('[data-file-track]');if(!card || !fileStates.includes(event.detail?.status))return;
      current={...current,[card.dataset.fileTrack]:event.detail.status};paintEvidence();
    });
    async function loadEvidence(refreshNow=false,reveal){
      const ids=r.rows.map(t=>String(t.id));
      if(!ids.length)return;
      refresh.disabled=true;
      try{
        const evidenceResult=await api('/api/playback/availability',{feedback:false,method:'POST',
          body:JSON.stringify({source:scope,track_ids:ids,refresh:refreshNow})});
        if(refreshNow)TrackPlayback.recheck({invalidate:true,source:scope});
        if(scope!==source() || revision!==revisions.review || !host.isConnected)return;
        current=evidenceResult.statuses;
        const counts=Object.fromEntries(fileStates.map(k=>[k,0]));
        for(const card of cards.querySelectorAll('[data-file-track]')){
          const status=current[card.dataset.fileTrack] || 'unverified';
          counts[status]++;
          card.querySelector('.native-file-status').innerHTML=fileBadge(status);
        }
        evidence.querySelector('.native-file-summary').innerHTML=fileStates.map(k=>fileBadge(k)+' '+num(counts[k])).join(' · ');
        selector.onchange();
        reveal?.(cards,{label:'Compare captured records'});
      }catch{
        // Local-only access may be unavailable in a remote browser.
        evidence.querySelector('.native-file-summary').textContent=I18n.t('File evidence unavailable');
      }finally{refresh.disabled=false;}
    }
    refresh.onclick=wrap(event=>loadEvidence(true,ResultNavigation.after(event)));
    void loadEvidence();
    if(hadFocus)host.querySelector('.review-panel-heading h3').focus({preventScroll:true});
  }
  function update(view){
    if(active() && ['statistics','review','reference'].includes(view)){$('#collection-metrics').hidden=true;$('.dataset-bar').hidden=true;}
    if(view==='reference')return window.FileReferences?.load().catch(e=>notify(e.message,true));
    if(view==='review')return load().catch(e=>notify(e.message,true));
  }
  window.addEventListener('workbench-context',()=>{
    state.review.offset=0;revisions.review++;
    if(staleScope?.source!==source())staleScope=null;
    if(facetRequest?.scope!==source())facetRequest=null;
    const view=$('.view:not([hidden])')?.id?.replace('view-','');
    if(view==='statistics')renderStatistics().catch(e=>notify(e.message,true));
    update(view);
    if(view==='history')loadHistory().catch(e=>notify(e.message,true));
  });
  window.addEventListener('workbench-display-preferences',()=>{
    const view=$('.view:not([hidden])')?.id?.replace('view-','');
    if(staleScope)delete staleScope.filters.hide_metadata_sidecars;
    if(facetRequest?.sidecars!==DisplayPreferences.args().hide_metadata_sidecars)facetRequest=null;
    if(active()&&view==='review'){state.review.offset=0;void update(view);}
  });
  return {active,source,update,openStalePaths,openUnlinkedAnalysis};
})();

window.Investigations=(()=>{
  let preview=null,revision=0,loading=false,action=null;
  const text=s=>esc(I18n.t(s));
  const keys=()=>[...document.querySelectorAll('[data-investigation]:checked')].map(e=>e.value);
  function updateBusyState(){
    const host=$('#investigations-content'),message=action || (loading?'Loading':'');
    let status=$('#investigations-status');
    if(!status){
      status=document.createElement('p');status.id='investigations-status';status.className='subtle';
      status.setAttribute('role','status');host.before(status);
    }
    status.hidden=!message;
    const label=message?I18n.t(message):'';
    if(status.textContent!==label)status.textContent=label;
    if(message){
      host.setAttribute('aria-busy','true');
      host.querySelectorAll('button:enabled,input[type=checkbox]:enabled').forEach(control=>{
        control.dataset.investigationLocked='';control.disabled=true;
      });
    }else{
      host.removeAttribute('aria-busy');
      host.querySelectorAll('[data-investigation-locked]').forEach(control=>{
        control.disabled=false;delete control.dataset.investigationLocked;
      });
    }
  }
  async function runAction(message,operation){
    if(loading || action)return;
    action=message;updateBusyState();
    try{await operation();}
    finally{action=null;updateBusyState();}
  }
  async function load(){
    const version=++revision;invalidate();loading=true;updateBusyState();
    try{
      const data=await api('/api/investigations',{feedback:false});
      if(version!==revision)return;
      render(data,version);
      updateBusyState();
      if(window.WorkspaceMaintenance)await WorkspaceMaintenance.load(data,()=>version===revision);
    }finally{
      if(version===revision){loading=false;updateBusyState();}
    }
  }
  function render(data,version){
    const host=$('#investigations-content');
    host.innerHTML='<p class="callout">'+text('Archive saved investigations to remove them from active menus. Restore a cleanup below. Original libraries, music, uploaded inputs and exports are preserved. Archives retain their disk space.')+'</p><div class="action-row"><button class="button" id="investigations-preview">'+text('Preview cleanup')+'</button><button class="button secondary" id="investigations-refresh">'+text('Refresh')+'</button></div><div id="investigation-preview"></div>'+[...new Set(data.items.map(i=>i.kind))].map(kind=>'<fieldset><legend><label><input type="checkbox" data-investigation-kind="'+kind+'">'+esc(kind)+'</label></legend>'+data.items.filter(i=>i.kind===kind).map(i=>'<label class="investigation-row"><input type="checkbox" data-investigation="'+kind+'" value="'+esc(i.key)+'" '+(i.blocked?'disabled':'')+'><span><strong>'+esc(i.label)+'</strong><small>'+esc(date(i.created))+' · '+esc(i.id)+(i.blocked?' · '+esc(i.blocked):'')+'</small></span></label>').join('')+'</fieldset>').join('')+'<h3>'+text('Restore archived investigations')+'</h3>'+data.archives.map(a=>'<p>'+esc(date(a.created))+' · '+num(a.items)+' '+text('items')+' <button class="button secondary" data-restore-investigations="'+a.id+'">'+text('Restore cleanup')+'</button></p>').join('');
    host.querySelectorAll('[data-investigation-kind]').forEach(c=>c.onchange=()=>{host.querySelectorAll('[data-investigation="'+c.dataset.investigationKind+'"]:not(:disabled)').forEach(i=>i.checked=c.checked);invalidate();});
    host.querySelectorAll('[data-investigation]').forEach(c=>c.onchange=invalidate);
    $('#investigations-refresh').onclick=wrap(load);
    $('#investigations-preview').onclick=wrap(()=>runAction('Loading',async()=>{
      const selection=keys();const r=await api('/api/investigations/preview',{method:'POST',body:JSON.stringify({keys:selection})});
      if(version!==revision)return;
      preview={keys:selection,token:r.token};$('#investigation-preview').innerHTML='<article class="wide-card"><h3>'+text('Cleanup preview')+'</h3><p>'+esc(r.note)+'</p><ul>'+r.items.map(i=>'<li>'+esc(i.kind)+' · '+esc(i.label)+'</li>').join('')+'</ul>'+r.blockers.map(b=>'<p class="callout">'+esc(b.key)+' · '+esc(b.reason)+'</p>').join('')+'<button class="button" id="investigations-confirm" '+(r.blockers.length?'disabled':'')+'>'+text('Archive selected investigations')+'</button></article>';
      $('#investigations-confirm').onclick=wrap(()=>runAction('Working',async()=>{
        if(!preview)return;
        await api('/api/investigations/archive',{method:'POST',body:JSON.stringify(preview)});
        await refreshLists();
      }));
    }));
    host.querySelectorAll('[data-restore-investigations]').forEach(b=>b.onclick=wrap(()=>runAction('Working',async()=>{
      await api('/api/investigations/'+b.dataset.restoreInvestigations+'/restore',{method:'POST',body:'{}'});
      await refreshLists();
    })));
  }
  function invalidate(){preview=null;$('#investigation-preview')?.replaceChildren();}
  async function refreshLists(){await load();await Journeys.load();await loadAnalyzer();await loadLab();await loadWorkspace();notify(I18n.t('Saved investigations updated'));}
  return {load,runAction,updateBusyState};
})();

// The memory the application may spend on kept libraries and file-name caches (#188).
window.MemoryBudget=(()=>{
  const node=id=>document.getElementById(id);
  const size=bytes=>I18n.number(bytes/1024**3,{maximumFractionDigits:1})+' GiB';
  async function load(){
    const info=await api('/api/resources',{feedback:false}),select=node('memory-budget-select');
    const ceiling=Math.min(info.maximum_gib,Math.max(info.minimum_gib,Math.floor(info.ceiling_bytes/1024**3)));
    const chosen=Math.round(info.budget_bytes/1024**3*100)/100;
    select.replaceChildren(new Option(I18n.t('Default ({size})',{size:size(info.default_bytes)}),''));
    for(let gib=info.minimum_gib;gib<=ceiling;gib++)select.append(new Option(I18n.number(gib)+' GiB',String(gib)));
    select.value=chosen===Math.round(info.default_bytes/1024**3*100)/100?'':String(Math.round(chosen));
    node('memory-budget').hidden=false;
  }
  node('memory-budget-select').onchange=wrap(async()=>{
    const value=node('memory-budget-select').value;
    await api('/api/resources',{method:'POST',body:JSON.stringify({memory_gib:value?Number(value):null})});
    notify(I18n.t('Memory budget saved'));
  });
  return {load};
})();
