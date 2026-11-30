/* Accessible, non-destructive sorting for tables rendered by the workbench.
 * Source/API order remains unchanged: only the rows already on this page move.
 * Paginated searches still require a server-side query to sort all results.
 */
window.ResultSorting=(()=>{
  let sorter,groupSeparator,decimalSeparator,localizedDigits;
  const statusRank={playable:0,missing:1,inaccessible:2,unverified:3,unchecked:4};
  const statusLabels={playable:'Accessible',missing:'Missing',inaccessible:'Inaccessible',unverified:'Unverified',unchecked:'Unchecked'};
  const original=new WeakMap(),state=new WeakMap();
  function setLocale(){
    sorter=new Intl.Collator(I18n.language,{numeric:true,sensitivity:'base'});
    const format=new Intl.NumberFormat(I18n.language);
    const parts=format.formatToParts(10000.1);
    groupSeparator=parts.find(p=>p.type==='group')?.value;
    decimalSeparator=parts.find(p=>p.type==='decimal')?.value;
    localizedDigits=Array.from({length:10},(_,number)=>format.format(number));
  }
  setLocale();
  function textOf(cell){return (cell.dataset.sortValue ?? cell.innerText ?? cell.textContent ?? '').trim();}
  function numberOf(cell,value){
    if(!value)return null;
    if(cell.hasAttribute('data-sort-value')){
      const number=Number(value);
      return Number.isFinite(number)?number:null;
    }
    let text=value.replace(/[\u061c\u200e\u200f]/gu,'').replace(/\u2212/gu,'-');
    if(groupSeparator)text=text.replaceAll(groupSeparator,'');
    if(decimalSeparator)text=text.replaceAll(decimalSeparator,'.');
    for(const [number,digit] of localizedDigits.entries()){
      if(digit!==String(number))text=text.replaceAll(digit,String(number));
    }
    if(/^\d+:\d{2}(?::\d{2})?$/u.test(text)){
      return text.split(':').reduce((sum,n)=>60*sum+Number(n),0);
    }
    if(!/^[+\-]?(?:\d+(?:\.\d+)?|\.\d+)(?:\s*[%٪])?$/u.test(text))return null;
    const number=Number(text.replace(/[\s%٪]/gu,''));
    return Number.isFinite(number)?number:null;
  }
  function compare(a,b,kind,direction){
    if(a.missing!==b.missing)return a.missing?1:-1;
    if(a.missing)return 0;
    let result;
    if(kind==='status')result=(statusRank[a.text]??99)-(statusRank[b.text]??99);
    else if(kind==='number'||(a.number!==null&&b.number!==null))result=a.number-b.number;
    else result=sorter.compare(a.text,b.text);
    return result*(direction==='descending'?-1:1);
  }
  function sort(table,index,direction){
    const tbody=table.tBodies[0],rows=Array.from(tbody?.rows||[]);
    const head=table.tHead?.rows[0]?.cells[index];
    if(!tbody || !head || rows.some(row=>row.cells.length!==head.parentElement.cells.length))return;
    let baseline=original.get(table);
    if(!baseline || baseline.size!==rows.length || rows.some(r=>!baseline.has(r))){
      baseline=new Map(rows.map((r,i)=>[r,i]));original.set(table,baseline);
    }
    const kind=head.dataset.sortType;
    const values=rows.map(row=>{
      const cell=row.cells[index],text=textOf(cell),number=numberOf(cell,text);
      return {row,text,number,missing:!text||(kind==='number'&&number===null)};
    });
    values.sort((a,b)=>compare(a,b,kind,direction)||baseline.get(a.row)-baseline.get(b.row));
    tbody.append(...values.map(value=>value.row));
    state.set(table,{index,direction});
    for(const th of table.tHead.rows[0].cells){
      const order=th.getAttribute('aria-sort');
      if(table.dataset.sortScope==='server' && !th.querySelector('[data-sort-column]') &&
         (order==='ascending'||order==='descending'))th.dataset.resultServerOrder=order;
      th.removeAttribute('aria-sort');
    }
    head.setAttribute('aria-sort',direction);
  }
  function prepare(table){
    if(table.matches('[data-result-sort="off"]'))return;
    const server=table.dataset.sortScope==='server';
    const headings=table.tHead?.rows[0]?.cells||[],body=table.tBodies[0];
    if(!headings.length || !body || [...body.rows].some(r=>r.cells.length!==headings.length))return;
    if(!server && !table.dataset.statusColumn && [...body.rows].some(row=>row.querySelector('[data-play-track]'))){
      const th=document.createElement('th');th.textContent=I18n.t('File status');
      th.dataset.sortType='status';th.dataset.resultFileStatus='true';table.tHead.rows[0].append(th);
      for(const row of body.rows){
        const b=row.querySelector('[data-play-track]'),status=b?.dataset.fileStatus || 'unchecked';
        const td=document.createElement('td');td.className='result-file-status-cell';td.dataset.sortValue=status;
        td.textContent=I18n.t(statusLabels[status]||'Unchecked');row.append(td);
      }
      table.dataset.statusColumn='true';
    }
    for(let index=0;index<table.tHead.rows[0].cells.length;index++){
      const th=headings[index];
      if(th.dataset.resultSort==='off' || (server && th.dataset.resultSort!=='page') || th.querySelector('[data-sort-column]'))continue;
      if(th.querySelector('button,a,input,select,textarea') || !th.textContent.trim())continue;
      const button=document.createElement('button');button.type='button';button.className='result-sort-button';
      button.dataset.sortColumn=String(index);
      button.title=I18n.t('Sort visible rows by')+' '+th.textContent.trim();
      button.setAttribute('aria-label',I18n.t('Sort visible rows by')+' '+th.textContent.trim());
      while(th.firstChild)button.append(th.firstChild);
      th.append(button);th.classList.add('result-sortable');
    }
  }
  function visit(root){
    if(root.nodeType!==1)return;
    if(root.matches?.('table'))prepare(root);
    for(const table of root.querySelectorAll?.('table')||[])prepare(table);
  }
  const observer=new MutationObserver(records=>{
    // A single visit covers a newly rendered table, without repeatedly sorting
    // or rewriting the DOM of tables that are already initialized.
    const roots=new Set();
    for(const record of records){
      if(record.type==='childList')for(const node of record.addedNodes)if(node.nodeType===1)roots.add(node);
    }
    for(const root of roots)visit(root);
  });
  observer.observe(document.body,{childList:true,subtree:true});
  document.addEventListener('workbench-file-status',event=>{
    const row=event.target.closest('tr'),cell=row?.querySelector('.result-file-status-cell');
    if(!cell)return;
    const status=event.detail?.status || 'unverified';cell.dataset.sortValue=status;
    cell.textContent=I18n.t(statusLabels[status]||'Unverified');
  });
  document.addEventListener('click',event=>{
    const button=event.target.closest('[data-sort-column]');if(!button)return;
    const table=button.closest('table'),th=button.closest('th');if(!table||!th)return;
    const index=Number(button.dataset.sortColumn),prior=state.get(table);
    const direction=prior?.index===index&&prior.direction==='ascending'?'descending':'ascending';
    sort(table,index,direction);
  });
  window.addEventListener('workbench-language',()=>{
    setLocale();
    for(const table of document.querySelectorAll('table[data-status-column]')){
      const heading=table.querySelector('th[data-result-file-status] .result-sort-button');
      if(heading)heading.textContent=I18n.t('File status');
      for(const cell of table.querySelectorAll('.result-file-status-cell'))cell.textContent=I18n.t(statusLabels[cell.dataset.sortValue]||'Unchecked');
    }
    visit(document.body);
    for(const button of document.querySelectorAll('[data-sort-column]')){
      const label=I18n.t('Sort visible rows by')+' '+button.textContent.trim();
      button.title=label;button.setAttribute('aria-label',label);
    }
  });
  visit(document.body);
  return {sort,prepare};
})();
