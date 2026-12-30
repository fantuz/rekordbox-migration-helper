/* Local appearance preferences; no library data or API requests. */
(() => {
  const widths={compact:200,standard:240,wide:300},key='library-workbench.sidebar-size.v1',select=document.getElementById('sidebar-size');
  const apply=value=>{const size=Object.hasOwn(widths,value)?value:'standard';document.documentElement.style.setProperty('--sidebar-width',widths[size]+'px');select.value=size;};
  let saved;try{saved=localStorage.getItem(key);}catch{}
  apply(saved);
  select.addEventListener('change',()=>{apply(select.value);try{localStorage.setItem(key,select.value);}catch{}});

  // Keep every destination directly clickable, with one Tab stop per open toolbar.
  const foldedKey='library-workbench.folded-navigation.v1';
  const groups=[...document.querySelectorAll('.sidebar .nav-group')];
  let savedGroups;
  try{savedGroups=JSON.parse(localStorage.getItem(foldedKey));}catch{}
  const folded=new Set(Array.isArray(savedGroups)?savedGroups:[]);
  const destinations=new Map();
  function expand({toggle,toolbar},open){
    toggle.setAttribute('aria-expanded',String(open));
    toolbar.hidden=!open;
  }
  function tabStop({buttons},button){
    for(const item of buttons)item.tabIndex=item===button?0:-1;
  }
  for(const group of groups){
    const id=group.dataset.navSection, toggle=group.querySelector('.nav-group-title button');
    const toolbar=document.getElementById(toggle.getAttribute('aria-controls'));
    const buttons=[...toolbar.querySelectorAll('.nav[data-view]')];
    const section={toggle,toolbar,buttons};
    const current=toolbar.querySelector('[aria-current="page"]');
    tabStop(section,current||buttons[0]);
    // The initial "start" marker can be replaced by a bookmark when BrowseState starts.
    // Only enter() knows which group the restored view actually needs.
    expand(section,!folded.has(id));
    toggle.addEventListener('click',()=>{
      expand(section,toolbar.hidden);
      if(toolbar.hidden)folded.add(id);else folded.delete(id);
      try{localStorage.setItem(foldedKey,JSON.stringify([...folded]));}catch{}
    });
    for(const button of buttons){
      button.addEventListener('focus',()=>tabStop(section,button));
      destinations.set(button.dataset.view,{section,button});
    }
    toolbar.addEventListener('keydown',event=>{
      if(event.altKey||event.ctrlKey||event.metaKey||event.shiftKey||event.defaultPrevented)return;
      const index=buttons.indexOf(event.target);
      if(index<0)return;
      let next;
      switch(event.key){
        case 'ArrowDown': next=(index+1)%buttons.length;break;
        case 'ArrowUp': next=(index+buttons.length-1)%buttons.length;break;
        case 'Home': next=0;break;
        case 'End': next=buttons.length-1;break;
        default:return;
      }
      event.preventDefault();
      buttons[next].focus();
    });
  }
  // Links in the workflow map and a restored view use the same path as a sidebar click.
  window.WorkspaceNavigation={enter(view){
    const destination=destinations.get(view);
    if(!destination)return;
    expand(destination.section,true);
    tabStop(destination.section,destination.button);
  }};

  const expanded=document.getElementById('bubble-expanded'),view=document.getElementById('view-bubbles'),anchor=document.createComment('bubble view position');
  const navigation=document.getElementById('collection-navigation'),navigationAnchor=document.createComment('collection navigation position');
  navigation.before(navigationAnchor);
  view.before(anchor);
  document.getElementById('bubble-expand').addEventListener('click',()=>{expanded.append(navigation,view);expanded.showModal();});
  document.getElementById('bubble-expand-close').addEventListener('click',()=>expanded.close());
  expanded.addEventListener('close',()=>{navigationAnchor.after(navigation);anchor.after(view);if(!view.hidden)document.getElementById('bubble-expand').focus();});
})();
