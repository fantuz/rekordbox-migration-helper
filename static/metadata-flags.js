/* Captured metadata warnings; independent of live file availability. */
window.MetadataFlags=(()=>{
  const gaps={missing_artist:'Missing artist',missing_album:'Missing album',placeholder:'Placeholder tag or folder'};
  const djGaps={...gaps,missing_genre:'Missing genre',missing_year:'Missing year'};
  const labels={zero_duration:'Zero duration',zero_size:'Zero recorded size',...gaps};
  const djLabels={...labels,...djGaps};
  const tools={musicbrainz:'Review with MusicBrainz',onetagger:'Review with OneTagger'};
  const badge=key=>'<span class="metadata-flag metadata-flag-'+key+'">'+esc(I18n.t(djLabels[key]))+'</span>';
  function badges(row){return (row.flags||[]).filter(k=>Object.hasOwn(djLabels,k)).map(badge).join(' ');}
  const options=(includeDJGaps=false)=>[['','All records'],...Object.entries(includeDJGaps?djLabels:labels)];
  function controls(counts={},selected='',includeDJGaps=false){
    return '<div class="metadata-quick-filters" role="group" aria-label="'+esc(I18n.t('Metadata flags'))+'">'+
      options(includeDJGaps).map(([key,label])=>'<button type="button" class="metadata-flag-filter '+(key?'metadata-flag-'+key:'')+'" data-metadata-flag="'+key+'" aria-pressed="'+String(key===selected)+'">'+
        esc(I18n.t(label))+(key?' <b>'+num(counts[key]||0)+'</b>':'')+'</button>').join('')+'</div>';
  }
  function showEnrichment(host, snapshot, flag){
    if(!Object.hasOwn(djGaps,flag) || !snapshot)return;
    const actions=document.createElement('div');
    actions.className='lab-actions';
    for(const [view,label] of Object.entries(tools)){
      const button=document.createElement('button');
      button.type='button';button.className='button secondary small';
      button.dataset.metadataEnrichment=view;button.textContent=I18n.t(label);
      button.onclick=wrap(async()=>{
        const source='snapshot:'+snapshot;
        if(Journeys.context()?.source!==source)await Journeys.selectContext(source);
        showView(view,{enrichmentSnapshot:snapshot});
      });
      actions.append(button);
    }
    host.append(actions);
  }
  async function openGaps(source, flag='missing_artist'){
    if(!source || !Object.hasOwn(djGaps,flag))return;
    if(Journeys.context()?.source!==source)await Journeys.selectContext(source);
    showView('insights',{metadataGap:flag});
  }
  return {badges,controls,options,showEnrichment,openGaps};
})();
