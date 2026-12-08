/* Collection sorting is performed by Python before pagination. */
window.CollectionSort=(()=>{
  const state={};
  function args(key){return state[key] || (state[key]=window.BrowseState?.value('sort:'+key) || {sort:'',direction:'asc'});}
  function bind(selector,key,fields,rows,reload){
    const root=document.querySelector(selector),table=root?.querySelector('table');if(!table)return;
    table.dataset.sortScope='server';
    const choices=fields.flat().filter(Boolean),current=args(key);
    const controls=document.createElement('div');controls.className='filter-actions collection-sort';
    controls.dataset.tableSort=key;
    if(table.previousElementSibling?.dataset.tableSort===key)table.previousElementSibling.remove();
    const select=document.createElement('select');select.setAttribute('aria-label',I18n.t('Sort all results by'));
    for(const field of ['',...new Set(choices)]){
      const option=document.createElement('option');option.value=field;
      option.textContent=field?I18n.field(field):I18n.t('Original order');select.append(option);
    }
    select.value=current.sort;controls.append(select);table.before(controls);
    const change=(field,direction)=>{state[key]={sort:field,direction:direction || (current.sort===field && current.direction==='asc'?'desc':'asc')};
      window.BrowseState?.set('sort:'+key,state[key]);return reload();};
    select.onchange=wrap(()=>change(select.value,'asc'));
    const direction=document.createElement('select');direction.setAttribute('aria-label',I18n.t('Sort direction'));
    for(const [id,label] of [['asc','Ascending'],['desc','Descending']])direction.append(new Option(I18n.t(label),id));
    direction.value=current.direction;controls.append(direction);direction.onchange=wrap(()=>change(select.value,direction.value));
    const headers=[...table.tHead.rows[0].cells];
    if(choices.includes('file_status')){
      // New track tables render their own status column. Older tables leave its
      // field in the sort map past the last rendered header.
      if(!fields.slice(0,headers.length).flat().includes('file_status')){
        const head=document.createElement('th');head.textContent=I18n.t('File health');table.tHead.rows[0].append(head);
        [...table.tBodies[0].rows].forEach((tr,index)=>{const cell=tr.insertCell();cell.textContent=I18n.t(({playable:'Accessible',missing:'Missing',inaccessible:'Inaccessible',unverified:'Unverified'})[rows[index]?.file_status] || 'Unchecked');});
        headers.push(head);
      }
      controls.title=I18n.t('Last saved File health scan; unchecked tracks sort last');
    }
    headers.forEach((th,index)=>{
      const available=[fields[index]].flat().filter(Boolean);if(!available.length)return;
      const active=available.includes(current.sort),field=active?current.sort:available[0];
      const button=document.createElement('button');button.type='button';button.className='result-sort-button';
      button.textContent=th.textContent;
      button.dataset.collectionSort=String(index);
      button.title=I18n.t('Sort all results by')+' '+I18n.field(field);
      button.setAttribute('aria-label',I18n.t('Sort all results by')+' '+th.textContent.trim());
      th.scope='col';th.replaceChildren(button);th.setAttribute('aria-sort',active?(current.direction==='asc'?'ascending':'descending'):'none');
      button.onclick=wrap(async()=>{
        await change(field);
        if(document.activeElement===document.body)
          root.querySelector('thead [data-collection-sort="'+index+'"]')?.focus({preventScroll:true});
      });
    });
  }
  function list(selector,key,fields,reload){
    const root=document.querySelector(selector);if(!root)return;
    root.parentElement.querySelector('[data-list-sort="'+key+'"]')?.remove();
    const box=document.createElement('div');box.dataset.listSort=key;box.className='collection-sort filter-actions';
    const select=document.createElement('select');select.setAttribute('aria-label',I18n.t('Sort all results by'));
    for(const field of ['',...fields])select.append(new Option(field?I18n.field(field):I18n.t('Original order'),field));
    const current=args(key);select.value=current.sort;box.append(select);
    const direction=document.createElement('select');direction.setAttribute('aria-label',I18n.t('Sort direction'));
    for(const [id,label] of [['asc','Ascending'],['desc','Descending']])direction.append(new Option(I18n.t(label),id));
    direction.value=current.direction;box.append(direction);root.before(box);
    select.onchange=direction.onchange=wrap(async()=>{state[key]={sort:select.value,direction:direction.value};window.BrowseState?.set('sort:'+key,state[key]);await reload();});
  }
  return {args,bind,list};
})();
