/* Reveal committed results for explicit user actions and keep editable fields focused. */
window.ResultNavigation=(()=>{
  const storageKey='workbench-result-scroll-v1',rendered=new Map();
  let interaction=0,pending=null;
  try{
    if(performance.getEntriesByType('navigation')[0]?.type==='reload'){
      const saved=JSON.parse(sessionStorage.getItem(storageKey)||'null');
      if(typeof saved?.view==='string'&&typeof saved.scope==='string'
          &&Number.isFinite(saved.page)&&Number.isFinite(saved.pane))pending=saved;
    }
    sessionStorage.removeItem(storageKey);
  }catch{}
  for(const kind of ['pointerdown','keydown','wheel','touchmove']){
    document.addEventListener(kind,event=>{if(event.isTrusted){interaction++;pending=null;}},{capture:true,passive:true});
  }

  const motion=()=>matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth';
  const visible=node=>node?.isConnected&&!node.closest('[hidden],[inert]')&&node.getClientRects().length;
  function scrollPane(target){
    for(let parent=target.parentElement;parent&&parent!==document.scrollingElement;parent=parent.parentElement){
      if(parent.scrollHeight>parent.clientHeight && /^(auto|scroll|overlay)$/.test(getComputedStyle(parent).overflowY))return parent;
    }
    return document.scrollingElement;
  }
  function reveal(target,reset){
    if(reset && target.scrollTop)target.scrollTo({top:0,behavior:'instant'});
    const pane=scrollPane(target);
    const documentPane=pane===document.scrollingElement;
    const bounds=documentPane?null:pane.getBoundingClientRect();
    const edge=bounds?bounds.top+pane.clientTop:0;
    const height=bounds?pane.clientHeight:document.documentElement.clientHeight;
    const gap=12;
    const rowStart=target.getBoundingClientRect();
    const preview=Math.max(0,Math.min(rowStart.height,160,height-2*gap));
    if(rowStart.top<edge+gap||rowStart.top+preview>edge+height-gap){
      pane.scrollBy({top:rowStart.top-edge-gap,behavior:motion()});
    }
  }

  function after(event){
    const origin=event?.currentTarget;
    const view=origin?.closest('.view');
    if(!event?.isTrusted||!view)return undefined;
    const expected=++interaction,active=document.activeElement;
    const editing=origin.contains(active)&&
      active.matches('textarea,select,input:not([type=button]):not([type=submit]):not([type=checkbox]):not([type=radio])');
    const selection=editing&&active.selectionStart!=null?[active.selectionStart,active.selectionEnd,active.selectionDirection]:null;
    const fieldName=editing?active.name:'';
    const fieldId=editing?active.id:'';
    const value=editing?active.value:'';

    return (target,{reset=false,label,focus=true}={})=>{
      if(expected!==interaction||!visible(target)||!view.contains(target))return;
      const focused=document.activeElement;
      if(focus&&focused!==active&&focused!==origin&&focused!==document.body)return;
      if(document.querySelector('dialog[open]')&&!target.closest('dialog[open]'))return;
      let field=null;
      if(editing){
        if(active.isConnected)field=active;
        else if(fieldId)field=view.querySelector('#'+CSS.escape(fieldId));
        else if(fieldName)field=view.querySelector('[name="'+CSS.escape(fieldName)+'"]');
      }
      if(focus&&visible(field)){
        field.focus({preventScroll:true});
        if(selection&&field.value===value)field.setSelectionRange(...selection);
      }else if(focus){
        target.tabIndex=-1;
        if(label&&!target.hasAttribute('aria-labelledby')){
          if(!target.hasAttribute('role'))target.setAttribute('role','region');
          target.setAttribute('aria-label',I18n.t(label));
        }
        target.focus({preventScroll:true});
      }
      reveal(target,reset);
    };
  }
  function restore(view){
    if(pending?.view!==view)return false;
    const data=rendered.get(view);
    if(!visible(data?.target))return true;
    const position=pending;
    pending=null;
    if(position.scope===data.scope){
      data.target.scrollTo({top:position.pane,behavior:'instant'});
      window.scrollTo({top:position.page,behavior:'instant'});
    }else window.scrollTo({top:0,behavior:'instant'});
    return true;
  }
  function commit(target,scope){
    const view=target?.closest('.view')?.id.slice(5);
    if(!view)return;
    rendered.set(view,{target,scope});
    restore(view);
  }
  addEventListener('pagehide',()=>{
    const view=document.querySelector('.view:not([hidden])')?.id.slice(5),data=rendered.get(view);
    if(!visible(data?.target)||!data.scope)return;
    try{
      sessionStorage.setItem(storageKey,JSON.stringify({view,scope:data.scope,page:window.scrollY,pane:data.target.scrollTop}));
    }catch{}
  });
  return {after,commit,restore};
})();
