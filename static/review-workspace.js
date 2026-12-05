/* One review surface: independent desktop panes, a native modal on narrow screens. */
window.ReviewWorkspace=(()=>{
  const entries=new Map();
  const label=(tag,key,className='')=>{
    const node=document.createElement(tag);node.className=className;I18n.text(node,key);return node;
  };
  // A captured-library list uses the whole workspace until a group is opened for comparison.
  const resting=entry=>entry.compact || (entry.full && !entry.ready);
  function restore(entry,focus=true){
    if(entry.panel.parentElement===entry.drawer)entry.home.after(entry.panel);
    entry.panel.hidden=resting(entry);
    if(focus && entry.root.isConnected && !entry.root.closest('[hidden]')){
      const target=entry.opener?.isConnected?entry.opener:entry.openButton;
      target?.focus({preventScroll:true});
    }
  }
  // Column widths are set in em and suit the bundled font. With another font or a longer
  // translation a heading can still be cut off in the wide list. Its column then takes the
  // missing width from the Track column, smallest need first, for as long as the Track
  // column keeps TRACK_MINIMUM pixels. A heading that cannot be fitted keeps its tooltip.
  const TRACK_MINIMUM=220;
  function fitHeadings(entry){
    const heads=[...entry.root.querySelectorAll('.review-candidates .native-table thead th')];
    for(const head of heads)head.style.width='';
    if(!entry.full || entry.compact || entry.ready || heads.length<2)return;
    const missing=heads.map((head,index)=>{
      const label=index?head.querySelector('.native-sort-label'):null;
      return label?.getClientRects().length?Math.max(0,label.scrollWidth-label.clientWidth):0;
    });
    if(!missing.some(Boolean))return;
    let spare=heads[0].getBoundingClientRect().width-TRACK_MINIMUM;
    const widths=heads.map(head=>{
      const style=getComputedStyle(head),frame=style.boxSizing==='border-box'?0:
        ['paddingLeft','paddingRight','borderLeftWidth','borderRightWidth'].reduce((sum,name)=>sum+parseFloat(style[name]),0);
      return head.getBoundingClientRect().width-frame;
    });
    const order=missing.map((value,index)=>[value+2,index]).filter(([value])=>value>2).sort((a,b)=>a[0]-b[0]);
    for(const [need,index] of order){
      if(need>spare)break;
      spare-=need;heads[index].style.width=Math.ceil(widths[index]+need)+'px';
    }
  }
  // At this width or less, the list and the comparison are stacked.
  const NARROW=930;
  // refresh() mounts a workspace. Duplicate review calls it when it first draws the candidates of a loaded
  // workspace: with a comparison, or with no candidate in scope. Until then the root follows its own width:
  // data-review-narrow stacks the empty list above the comparison panel, as data-review-compact does once mounted.
  // Set before the frame is painted, it changes the columns but not the root's own size, whose height the
  // workspace style fixes.
  const unmounted=new ResizeObserver(records=>{
    for(const {target} of records){
      const width=target.getBoundingClientRect().width,narrow=String(width<=NARROW);
      if(width && target.dataset.reviewNarrow!==narrow)target.dataset.reviewNarrow=narrow;
    }
  });
  function watch(root){if(root && !entries.has(root))unmounted.observe(root);}
  function layout(entry){
    const width=entry.root.getBoundingClientRect().width;if(!width)return;
    entry.compact=width<=NARROW;entry.root.dataset.reviewCompact=String(entry.compact);
    entry.root.dataset.reviewSelection=String(entry.ready);
    if(!entry.compact && entry.drawer.open)closeDrawer(entry,false);
    if(!entry.drawer.open)entry.panel.hidden=resting(entry);
    fitHeadings(entry);
  }
  function closeComparison(entry){
    // Desktop: give the list its full width back and return focus to the opened row.
    entry.ready=false;entry.openButton.disabled=true;
    for(const node of entry.root.querySelectorAll('[aria-current="true"]'))node.setAttribute('aria-current','false');
    layout(entry);
    const target=entry.opener?.isConnected?entry.opener:entry.root.querySelector('.review-candidates [data-native-group]');
    target?.focus({preventScroll:true});
  }
  function closeDrawer(entry,focus=true){
    entry.returnFocus=focus;
    if(entry.drawer.open)entry.drawer.close();
    restore(entry,false);
  }
  function mount(root,panel){
    if(entries.has(root))return entries.get(root);
    unmounted.unobserve(root);delete root.dataset.reviewNarrow;
    const home=document.createComment('review panel position');panel.before(home);
    const drawer=document.createElement('dialog');drawer.className='review-drawer';
    drawer.dataset.i18nAria='Duplicate review';I18n.apply(drawer);root.append(drawer);
    const openButton=label('button','Review','button secondary review-open-selected');openButton.type='button';
    openButton.disabled=true;
    const bar=document.createElement('div');bar.className='review-list-heading';
    const candidates=root.querySelector('.review-candidates');
    bar.append(candidates.querySelector(':scope>h2') || label('strong','Review'),openButton);candidates.prepend(bar);
    const entry={root,panel,home,drawer,openButton,compact:false,opener:null,ready:false,
      full:root.classList.contains('native-review-workspace')};entries.set(root,entry);
    panel.classList.add('review-inspector');panel.tabIndex=-1;
    openButton.onclick=()=>present(root,openButton);
    drawer.addEventListener('close',()=>{if(!drawer.open)restore(entry,entry.returnFocus!==false);});
    drawer.addEventListener('keydown',event=>{
      if(event.key!=='Tab')return;
      const controls=[...drawer.querySelectorAll('button,a[href],input,select,textarea,[tabindex]')]
        .filter(node=>node.tabIndex>=0 && !node.disabled && node.getClientRects().length && !node.closest('[hidden],[inert]'));
      const first=controls[0],last=controls.at(-1),active=document.activeElement;
      if(!first){event.preventDefault();entry.panel.focus();}
      else if(event.shiftKey && (active===first || !controls.includes(active))){event.preventDefault();last.focus();}
      else if(!event.shiftKey && active===last){event.preventDefault();first.focus();}
    });
    drawer.addEventListener('click',event=>{
      if(event.target!==drawer)return;
      const r=drawer.getBoundingClientRect();
      if(event.clientX<r.left || event.clientX>r.right || event.clientY<r.top || event.clientY>r.bottom)drawer.close();
    });
    // Change layout outside the observer delivery phase: opening/closing a
    // modal changes document scrollbars and can resize the observed root.
    entry.observer=new ResizeObserver(()=>{
      cancelAnimationFrame(entry.frame);entry.frame=requestAnimationFrame(()=>layout(entry));
    });entry.observer.observe(root);layout(entry);
    return entry;
  }
  function refresh(root,panel,actions=[],ready=true){
    if(!root || !panel)return;
    const entry=mount(root,panel);entry.ready=ready;entry.openButton.disabled=!ready;
    if(!ready && entry.drawer.open)closeDrawer(entry);
    const body=document.createElement('div');body.className='review-inspector-body';body.tabIndex=0;
    body.dataset.i18nAria='Review';body.setAttribute('role','region');I18n.apply(body);
    while(panel.firstChild)body.append(panel.firstChild);
    const dock=document.createElement('div');dock.className='review-action-dock';
    for(const selector of actions){const node=body.querySelector(selector);if(node)dock.append(node);}
    const toolbar=document.createElement('div');toolbar.className='review-panel-heading';
    const native=root.classList.contains('native-review-workspace');
    const heading=label('h3',native?'Compare captured records':'Review');heading.tabIndex=-1;
    const close=label('button','Close','button secondary review-close');close.type='button';close.onclick=()=>entry.drawer.open?entry.drawer.close():closeComparison(entry);
    toolbar.append(heading,close);panel.append(toolbar);
    if(native && dock.childElementCount)panel.append(dock);
    panel.append(body);if(!native && dock.childElementCount)panel.append(dock);
    layout(entry);
  }
  function present(root,opener){
    const entry=entries.get(root);if(!entry || !entry.ready)return;
    entry.opener=opener || entry.openButton;entry.returnFocus=true;layout(entry);entry.panel.hidden=false;
    if(entry.compact){
      entry.drawer.append(entry.panel);if(!entry.drawer.open)entry.drawer.showModal();
    }else{
      root.scrollIntoView({block:'start',behavior:'instant'});
      // Opening the comparison narrows the list and can move rows: keep the opened one in sight.
      if(entry.full && opener?.isConnected)(opener.closest('tr') || opener).scrollIntoView({block:'nearest',behavior:'instant'});
    }
    entry.panel.querySelector('.review-inspector-body').scrollTop=0;
    entry.panel.querySelector('.review-panel-heading h3').focus({preventScroll:true});
  }
  function closeAll(){for(const entry of entries.values())if(entry.drawer.open)closeDrawer(entry,false);}
  function dispose(root){
    const entry=entries.get(root);if(!entry)return;
    closeDrawer(entry,false);entry.observer.disconnect();cancelAnimationFrame(entry.frame);entries.delete(root);
  }
  window.addEventListener('workbench-context',closeAll);
  // Translated headings have other lengths; measure again once the new text is in place.
  window.addEventListener('workbench-language',()=>requestAnimationFrame(()=>{for(const entry of entries.values())layout(entry);}));
  return {watch,refresh,present,closeAll,dispose};
})();
