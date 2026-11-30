/* Shared wait feedback. A slow request is not a timeout or proof of failure. */
window.Activity=(()=>{
  const SHOW_AFTER=200,WAIT_AFTER=1000,LONG_AFTER=30000;
  const pending=new Map();let timer=null,operation=null;
  const toast=document.getElementById('toast');
  const overlay=document.getElementById('progress');
  const workspaceHeader=document.querySelector('main > .topbar');
  let toastTimer=null,toastFocus=null,toastAnchor=null,overlayFocus=null,locked=[];
  const diagnostics=new WeakMap();
  const areas={
    analyzer:'Source analysis',import:'Library preparation',upload:'Library preparation',
    collection:'Collection statistics','collection/references':'File references','collection/duplicates':'Duplicate review',
    'file-health':'File health','collection-cleanup':'Collection cleanup',
    pairs:'Duplicate review',inventory:'Media inventory',dropbox:'Dropbox','google-drive':'Google Drive',
    lab:'Saved investigations',export:'Export',tasks:'Operation in progress'
  };
  const kinds={
    network:'The application could not be reached.',
    format:'The application returned an unreadable response.',
    response:'The action could not be completed',
    task:'Operation failed'
  };
  const banner=document.createElement('aside');banner.id='request-activity';banner.hidden=true;
  banner.innerHTML='<span class="spinner" aria-hidden="true"></span><div><strong role="status" aria-live="polite" aria-atomic="true"></strong><p role="status" aria-live="polite"></p><small aria-live="off"></small></div>';
  document.body.append(banner);
  const title=banner.querySelector('strong'),hint=banner.querySelector('p'),elapsed=banner.querySelector('small');
  const put=(node,text)=>{if(node.textContent!==text)node.textContent=text;};
  const frontDialog=()=>document.activeElement?.closest('dialog[open]') || [...document.querySelectorAll('dialog[open]')].at(-1);
  function placeNotice(modal){
    if(toast.hidden)return;
    if(!modal && toast.dataset.severity==='error'){
      // A persistent notification belongs in the document flow, clear of
      // workspace controls. Keep it near the initiating action when visible.
      const anchor=toastAnchor?.isConnected && !toastAnchor.closest('[hidden],details:not([open])')
        ? toastAnchor : workspaceHeader;
      if(anchor.nextElementSibling!==toast)anchor.after(toast);
      return;
    }
    const parent=modal || document.body;
    if(toast.parentElement!==parent)parent.append(toast);
  }
  function render(){
    const now=performance.now(),entries=[...pending.values()],modal=frontDialog();
    const parent=modal || document.body;
    placeNotice(modal);
    const inProgress=modal?.id==='progress' && operation;
    const entry=inProgress?operation:entries.reduce((old,row)=>!old || row.started<old.started?row:old,null);
    if(!entry || now-entry.started<SHOW_AFTER){banner.hidden=true;return;}
    // Keep feedback inside the modal top layer when a dialog is open. No focus
    // moves, modal opens, or page-wide input locks are needed for ordinary loads.
    if(banner.parentElement!==parent)parent.append(banner);
    const quiet=now-(inProgress?entry.updated:entry.started),waiting=quiet>=WAIT_AFTER;
    if(inProgress&&!waiting&&document.getElementById('progress-cloud')?.hidden===false){banner.hidden=true;return;}
    banner.dataset.waiting=String(waiting);banner.hidden=false;
    put(title,I18n.t(waiting?'Waiting…':inProgress?'Working':'Loading'));
    put(hint,quiet>=LONG_AFTER?I18n.t('This is taking longer. Avoid starting the same action again.'):
      waiting?I18n.t(inProgress?'Waiting for the next progress update.':'Waiting for the application to respond.'):'');
    hint.hidden=!hint.textContent;
    put(elapsed,I18n.t('Elapsed: {seconds} s',{seconds:Math.floor((now-entry.started)/1000)}));
  }
  function trackClock(){
    if((pending.size || operation) && timer===null)timer=setInterval(render,100);
    if(!pending.size && !operation && timer!==null){clearInterval(timer);timer=null;}
  }
  function begin(){
    const key=Symbol(),started=performance.now();pending.set(key,{started,updated:started});
    trackClock();
    render();let finished=false;
    return ()=>{
      if(finished)return;finished=true;pending.delete(key);
      trackClock();
      render();
    };
  }
  function progress(value,message){
    if(!operation){const started=performance.now();operation={started,updated:started};trackClock();}
    if(operation.value!==value || operation.message!==message){operation.updated=performance.now();operation.value=value;operation.message=message;}
    render();
  }
  function focusIfVisible(element){
    if(element instanceof HTMLElement && element.isConnected && !element.closest('[hidden],[inert],dialog:not([open])')
      && !element.matches(':disabled') && element.getClientRects().length)element.focus({preventScroll:true});
  }
  function openProgress(){
    if(overlay.open)return;
    if(!toast.hidden)hideToast();
    overlayFocus=document.activeElement;
    overlay.hidden=false;
    overlay.showModal();
    overlay.style.setProperty('--progress-opening-top',overlay.getBoundingClientRect().top+'px');
    overlay.dataset.positioned='true';
    locked=[...document.querySelectorAll('body > main, body > .sidebar')].filter(node=>!node.inert);
    for(const node of locked)node.inert=true;
    document.documentElement.dataset.operationBusy='true';
    overlay.querySelector('#progress-title').focus({preventScroll:true});
  }
  function finishProgress(){
    const wasOpen=overlay.open;
    const restore=frontDialog()===overlay;
    for(const node of locked)node.inert=false;
    locked=[];
    if(wasOpen)overlay.close();
    overlay.hidden=true;
    delete overlay.dataset.positioned;
    overlay.style.removeProperty('--progress-opening-top');
    document.documentElement.dataset.operationBusy='false';
    if(wasOpen && restore)focusIfVisible(overlayFocus);
    overlayFocus=null;
    operation=null;
    trackClock();
    render();
  }
  function failure(url,method,kind,status,message){
    const path=String(url).match(/^\/api\/([a-z-]+)(?:\/([a-z-]+))?(?:[/?]|$)/u);
    const route=path?.[1]+'/'+path?.[2];
    const area=Object.hasOwn(areas,route)?areas[route]:Object.hasOwn(areas,path?.[1])?areas[path[1]]:'Library Workbench';
    const error=new Error(message || I18n.t(kinds[kind]));
    const verb=['GET','POST','PUT','PATCH','DELETE'].includes(method)?method:'GET';
    diagnostics.set(error,{area,verb,kind,status:Number.isInteger(status)&&status>=100&&status<=599?status:null});
    return error;
  }
  function notificationElement(tag,content,label){
    const node=document.createElement(tag);
    node.textContent=content;
    if(label)node.className=label;
    return node;
  }
  function hideToast(restore=false){
    clearTimeout(toastTimer);
    const focus=restore && toast.contains(document.activeElement);
    toast.hidden=true;
    if(toast.parentElement!==document.body)document.body.append(toast);
    if(focus)focusIfVisible(toastFocus);
  }
  function notify(value,error,origin){
    toastFocus=origin instanceof HTMLElement?origin:document.activeElement;
    toastAnchor=toastFocus?.closest('main form,main article');
    toast.dataset.severity=error?'error':'status';
    toast.replaceChildren();
    const message=String(value instanceof Error?value.message:value ?? '');
    if(!error){
      toast.setAttribute('role','status');
      toast.textContent=message;
    }else{
      toast.removeAttribute('role');
      const details=diagnostics.get(value);
      const area=details && !['Library Workbench','Operation in progress'].includes(details.area) ? ' · '+I18n.t(details.area) : '';
      const heading=notificationElement('strong',I18n.t('Operation failed')+area);
      const bounded=Array.from(message.slice(0,720).replace(/[\u0000-\u0008\u000b-\u001f\u007f]/gu,' '));
      const content=notificationElement('p',bounded.slice(0,360).join('')+(bounded.length>360?'…':''));
      content.setAttribute('role','alert');
      const dismiss=notificationElement('button',I18n.t('Dismiss'),'text-button');
      dismiss.type='button';dismiss.onclick=()=>hideToast(true);
      const tools=notificationElement('div','','notification-actions');
      tools.append(heading,dismiss);
      toast.append(tools,content);
      if(details){
        const report=[I18n.t(details.area),details.verb+(details.status===null?'':' · HTTP '+details.status),I18n.t(kinds[details.kind])].join('\n');
        const panel=document.createElement('details');
        panel.append(notificationElement('summary',I18n.t('Details')),
          notificationElement('pre',report));
        const copy=notificationElement('button',I18n.t('Copy diagnostics'),'button secondary small');
        const copied=notificationElement('small','','subtle');
        copied.setAttribute('role','status');
        copy.type='button';
        copy.onclick=async()=>{
          try{await navigator.clipboard.writeText(report);copied.textContent=I18n.t('Diagnostics copied');}
          catch{copied.textContent=I18n.t('Could not copy diagnostics. Select and copy the details.');}
        };
        panel.append(copy,copied);
        toast.append(panel);
      }
    }
    toast.hidden=false;
    render();
    clearTimeout(toastTimer);
    if(!error)toastTimer=setTimeout(hideToast,4500);
  }
  new MutationObserver(render).observe(document.body,{subtree:true,attributes:true,attributeFilter:['open']});
  window.addEventListener('workbench-language',render);
  const responseStatus=error=>diagnostics.get(error)?.status ?? null;
  return {begin,progress,openProgress,finishProgress,failure,responseStatus,notify};
})();
