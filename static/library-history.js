/* Library history: removals, playlist rebuilds and edits over time, from saved captures.
   Server data is summarized and paged; library text never becomes markup. */
window.LibraryHistory=(()=>{
  const t=(key,params)=>I18n.t(key,params),e=value=>esc(value),node=id=>document.getElementById('library-history-'+id);
  const SVG='http://www.w3.org/2000/svg';
  const KINDS=['removed_local','removed_cloud','playlist_created','playlist_deleted','playlist_rebuilt','temporary_playlist'];
  const WHERE=['here','elsewhere','unknown'];
  // Fixed event palette (spec 2026-12-13); every colour is paired with a pattern, outline or text.
  const COLOURS={removed_local:'#4e9af1',removed_cloud:'#e8a33d',dropbox_gone:'#d9534f',playlist:'#9b7fe0',journal:'#3fb68b'};
  const colour=kind=>COLOURS[kind]||COLOURS[kind.startsWith('removed_')?kind:'playlist'];
  const KIND_NAMES={removed_local:'Removed from the collection (local file)',removed_cloud:'Removed from the collection (cloud file)',
    playlist_created:'Playlist created',playlist_deleted:'Playlist deleted',playlist_rebuilt:'Playlist rebuilt',temporary_playlist:'Temporary playlist'};
  const BATCH_TEXT={removed_local:'{count} local entries removed',removed_cloud:'{count} cloud entries removed',
    playlist_created:'{count} playlists created',playlist_deleted:'{count} playlists deleted',playlist_rebuilt:'{count} playlists rebuilt',
    temporary_playlist:'{count} temporary playlists'};
  const REASONS={start_not_recorded:'start not recorded',before_backups:'before the closing backups'};
  let state={source:'',range:'all',kinds:new Set(KINDS),where:new Set(WHERE),page:0},last=null,planBatch=null,revision=0;
  const dropbox=new Map();
  const moment=value=>value?I18n.date(new Date(value),{year:'numeric',month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}):t('Unknown');
  const clock=value=>I18n.date(new Date(value),{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  const where=(label,reason)=>t(label)+(reason&&REASONS[reason]?' · '+t(REASONS[reason]):'');
  const svg=(name,attributes={},text)=>{const element=document.createElementNS(SVG,name);for(const [key,value] of Object.entries(attributes))element.setAttribute(key,value);if(text!=null)element.textContent=text;return element;};

  function patterns(target){
    const defs=svg('defs');
    for(const [kind,value] of Object.entries(COLOURS)){
      const pattern=svg('pattern',{id:'lh-hatch-'+kind,width:6,height:6,patternUnits:'userSpaceOnUse',patternTransform:'rotate(45)'});
      pattern.append(svg('rect',{width:6,height:6,fill:value,'fill-opacity':.18}),svg('line',{x1:0,y1:0,x2:0,y2:6,stroke:value,'stroke-width':3}));
      defs.append(pattern);
    }
    target.append(defs);
  }
  function paint(kind,label){
    const name=kind.startsWith('removed_')||kind==='dropbox_gone'||kind==='journal'?kind:'playlist',value=COLOURS[name];
    if(label==='elsewhere')return {fill:'url(#lh-hatch-'+name+')',stroke:value,'stroke-width':1};
    if(label==='unknown')return {fill:'none',stroke:value,'stroke-width':1.5,'stroke-dasharray':'3 2'};
    return {fill:value,stroke:value,'stroke-width':1};
  }

  async function load(){
    const revisionNow=++revision;
    const {sources,folders}=await api('/api/history/sources');
    const folderSelect=node('folder');
    folderSelect.replaceChildren(new Option(t('The folder of the newest saved capture'),''),...(folders||[]).map(folder=>new Option(folder,folder)));
    if(revisionNow!==revision)return;
    const select=node('source'),old=state.source||select.value;
    select.replaceChildren(...sources.map(row=>{
      const option=document.createElement('option');option.value=row.source;
      option.textContent=[t(row.kind==='automatic'?'Automatic capture':'Saved source capture'),row.folder||'',row.created?moment(row.created):''].filter(Boolean).join(' · ');
      return option;
    }));
    node('empty').hidden=sources.length>0;node('content').hidden=!sources.length;
    if(!sources.length)return;
    select.value=sources.some(row=>row.source===old)?old:sources[0].source;
    state.source=select.value;state.page=0;
    await refresh();
  }

  async function refresh(){
    if(!state.source)return;
    const revisionNow=++revision;
    const query=new URLSearchParams({source:state.source,range:state.range,kinds:[...state.kinds].join(','),where:[...state.where].join(','),page:String(state.page)});
    const data=await api('/api/history?'+query);
    if(revisionNow!==revision)return;
    last=data;
    summary(data);timeline(data);size(data);batches(data);maintenance(data);
  }

  function summary(data){
    const library=data.library||{},backups=data.backups||[],settings=data.settings||{};
    const items=[
      ['Library',(library.folder||t('Unknown'))+(library.dbid?' · DBID '+library.dbid:'')],
      ['Captured',moment(data.captured_at)],
      ['Closing backups',backups.length?backups.map(row=>I18n.date(new Date(row.close_time),{month:'short',day:'numeric'})).join(' · '):t('None found')],
      ['Journal since',data.journal_since?moment(data.journal_since):t('No journal yet')],
      ['Last automatic capture',data.last_auto?moment(data.last_auto.at)+' · '+t(data.last_auto.trigger==='after_close'?'after rekordbox closed':'when Workbench started'):t('None yet')],
      ['Automatic captures',t(settings.auto_capture?'On':'Off')],
      ['Watched folder',settings.library_folder||t('The folder of the newest saved capture')],
    ];
    node('summary').innerHTML=items.map(([label,value])=>'<div><span>'+e(t(label))+'</span><b>'+e(value)+'</b></div>').join('');
    node('auto').checked=Boolean(settings.auto_capture);node('folder').value=settings.library_folder||'';if(node('folder').value!==(settings.library_folder||''))node('folder').value='';
    const paused=data.paused;
    node('warning').hidden=!(paused&&paused.state==='low');
    if(paused&&paused.state==='low'){
      const largest=(paused.largest_user_items||[]).map(item=>item.name+' ('+bytes(item.bytes)+')').join(', ');
      node('warning').textContent=t('Automatic captures are paused: less than 20% of the disk holding Workbench data is free. Largest items you keep: {items}',{items:largest||t('None found')});
    }
    const messages=(data.messages||[]).map(m=>'<li>'+e(typeof m==='string'?m:t(m.key,m.params))+'</li>').join('');
    node('messages').innerHTML=messages?'<ul>'+messages+'</ul>':'';
  }

  function axis(target,x,start,end,top,height,width){
    for(let index=0;index<=4;index++){
      const value=start+(end-start)*index/4,position=x(value);
      target.append(svg('line',{x1:position,x2:position,y1:top,y2:top+height,class:'lh-grid'}));
      const label=svg('text',{x:Math.min(Math.max(position,40),width-40),y:top+height+14,'text-anchor':'middle',class:'lh-axis'},
        I18n.date(new Date(value*1000),end-start>3*86400?{month:'short',day:'numeric'}:{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}));
      target.append(label);
    }
  }

  function timeline(data){
    const box=node('timeline');box.replaceChildren();
    const points=data.timeline||[],sessions=(data.sessions||[]).filter(row=>row.start||row.closed_before),journal=data.journal||[];
    if(!points.length&&!journal.length){box.innerHTML='<p class="subtle">'+e(t('Nothing matches these filters in this range.'))+'</p>';return;}
    const step=data.bucket_seconds||86400,width=960,left=44,right=12,top=12,height=170,band=22;
    const times=[...points.map(p=>p.bucket),...journal.map(p=>p.bucket)];
    let start=Math.min(...times),end=Math.max(...times)+step;
    if(end-start<step*8){const pad=(step*8-(end-start))/2;start-=pad;end+=pad;}
    const x=value=>left+(value-start)/(end-start)*(width-left-right);
    const totals=new Map();for(const p of points)totals.set(p.bucket,(totals.get(p.bucket)||0)+p.count);
    const peak=Math.max(1,...totals.values());
    // Square-root heights keep a single removal visible next to a batch of a thousand.
    const scale=count=>Math.max(2,Math.sqrt(count)/Math.sqrt(peak)*height);
    const chart=svg('svg',{viewBox:'0 0 '+width+' '+(top+height+band+34),role:'img','aria-label':t('Timeline'),class:'lh-svg'});
    patterns(chart);
    axis(chart,x,start,end,top,height,width);
    chart.append(svg('text',{x:4,y:top+8,class:'lh-axis'},num(peak)));
    const barWidth=Math.max(2,(width-left-right)*step/(end-start)-1);
    const stacked=new Map();
    const order=(a,b)=>KINDS.indexOf(a.kind)-KINDS.indexOf(b.kind)||WHERE.indexOf(a.label)-WHERE.indexOf(b.label);
    for(const p of [...points].sort(order)){
      const offset=stacked.get(p.bucket)||0,total=totals.get(p.bucket),share=scale(total)*p.count/total;
      const rect=svg('rect',{x:x(p.bucket),y:top+height-offset-share,width:barWidth,height:Math.max(share,1),'data-kind':p.kind,'data-label':p.label,class:'lh-bar',...paint(p.kind,p.label)});
      rect.append(svg('title',{},num(p.count)+' · '+t(KIND_NAMES[p.kind])+' · '+t(p.label)+' · '+moment(p.bucket*1000)));
      chart.append(rect);stacked.set(p.bucket,offset+share);
    }
    const edits=new Map();for(const p of journal)edits.set(p.bucket,(edits.get(p.bucket)||0)+p.count);
    for(const [bucket,count] of edits){
      const mark=svg('circle',{cx:x(bucket)+barWidth/2,cy:top+4,r:3.5,fill:COLOURS.journal,class:'lh-edit','data-kind':'journal'});
      mark.append(svg('title',{},t('{count} edits recorded by Workbench',{count:num(count)})+' · '+moment(bucket*1000)));chart.append(mark);
    }
    const bandTop=top+height+20;
    chart.append(svg('text',{x:4,y:bandTop+12,class:'lh-axis'},t('Sessions')));
    for(const row of sessions){
      const from=Date.parse(row.start||row.closed_before)/1000,to=row.end?Date.parse(row.end)/1000:end;
      if(to<start||from>end)continue;
      const known=Boolean(row.start);
      const rect=svg('rect',{x:x(Math.max(from,start)),y:bandTop,width:Math.max(2,x(Math.min(to,end))-x(Math.max(from,start))),height:14,rx:2,
        class:'lh-session'+(known?'':' lh-session-unknown'),'data-start-source':row.start_source||'unknown'});
      rect.append(svg('title',{},(known?t('rekordbox open on this computer from {start}',{start:moment(row.start)}):t('rekordbox open on this computer; start not recorded'))+(row.end?' · '+t('closed {end}',{end:moment(row.end)}):'')));
      chart.append(rect);
    }
    box.append(chart);
    legend();
  }

  function legend(){
    const rows=[['removed_local','here'],['removed_cloud','here'],['playlist_rebuilt','here']].map(([kind])=>
      '<span><i style="background:'+colour(kind)+'"></i>'+e(t(KIND_NAMES[kind]))+'</span>');
    rows.push('<span><i style="background:'+COLOURS.journal+';border-radius:50%"></i>'+e(t('Edits recorded by Workbench'))+'</span>');
    rows.push('<span><i class="lh-swatch-solid"></i>'+e(t('here'))+'</span>','<span><i class="lh-swatch-hatched"></i>'+e(t('elsewhere'))+'</span>','<span><i class="lh-swatch-outline"></i>'+e(t('unknown'))+'</span>');
    node('legend').innerHTML=rows.join('')+'<small>'+e(t('Bar height grows with the square root of the count.'))+'</small>';
  }

  function size(data){
    const box=node('size');box.replaceChildren();
    const series=data.size_series||{},days=series.days||[];
    if(days.length<2){box.innerHTML='<p class="subtle">'+e(t('Not enough days to draw.'))+'</p>';return;}
    const width=960,left=56,right=12,top=10,height=150;
    const start=Date.parse(days[0]),end=Date.parse(days.at(-1));
    const peak=Math.max(1,...days.map((_,i)=>series.local[i]+series.cloud[i]));
    const x=day=>left+(Date.parse(day)-start)/Math.max(end-start,1)*(width-left-right),y=value=>top+height-value/peak*height;
    const chart=svg('svg',{viewBox:'0 0 '+width+' '+(top+height+26),role:'img','aria-label':t('Collection size'),class:'lh-svg'});
    patterns(chart);
    axis(chart,value=>left+(value*1000-start)/Math.max(end-start,1)*(width-left-right),start/1000,end/1000,top,height,width);
    chart.append(svg('text',{x:4,y:top+8,class:'lh-axis'},num(peak)));
    const area=(lower,upper)=>'M'+days.map((d,i)=>x(d)+','+y(upper[i])).join('L')+'L'+days.map((d,i)=>[d,i]).reverse().map(([d,i])=>x(d)+','+y(lower[i])).join('L')+'Z';
    const zero=days.map(()=>0),stack=days.map((_,i)=>series.local[i]+series.cloud[i]);
    const local=svg('path',{d:area(zero,series.local),fill:COLOURS.removed_local,'fill-opacity':.55,stroke:COLOURS.removed_local,'data-series':'local'});
    local.append(svg('title',{},t('Local')+' · '+num(series.local.at(-1))));
    const cloud=svg('path',{d:area(series.local,stack),fill:'url(#lh-hatch-removed_cloud)',stroke:COLOURS.removed_cloud,'data-series':'cloud'});
    cloud.append(svg('title',{},t('Cloud')+' · '+num(series.cloud.at(-1))));
    chart.append(local,cloud);box.append(chart);
    node('size-legend').innerHTML='<span><i style="background:'+COLOURS.removed_local+'"></i>'+e(t('Local'))+' · '+num(series.local.at(-1))+'</span><span><i class="lh-swatch-hatched" style="--lh-swatch:'+COLOURS.removed_cloud+'"></i>'+e(t('Cloud'))+' · '+num(series.cloud.at(-1))+'</span><small>'+e(t('Active entries per day, from when each was added and removed.'))+'</small>';
  }

  function detail(batch){
    if(batch.kind==='playlist_rebuilt')return (batch.rebuilds||[]).map(r=>e(r.name)+': '+e(t('{lost} titles lost · {collapsed} duplicates collapsed · cloud {before} → {after}',{lost:num(r.titles_lost.length),collapsed:num(r.duplicates_collapsed),before:num(r.cloud_before),after:num(r.cloud_after)}))).join('<br>');
    if(!batch.kind.startsWith('removed_'))return e((batch.playlists||[]).join(', '));
    const parts=[e(t('a copy remains for {remaining} of {count}',{remaining:num(batch.copies_remaining),count:num(batch.count)}))];
    const checked=dropbox.get(batch.id);
    if(checked)parts.push(e(t('Dropbox: {present} present · {gone} gone · {unchecked} not checked',checked)));
    return parts.join('<br>');
  }

  function batches(data){
    const rows=data.batches||[];
    if(!rows.length){node('batches').innerHTML='<p class="subtle">'+e(t('Nothing matches these filters in this range.'))+'</p>';node('pages').replaceChildren();return;}
    node('batches').innerHTML='<table class="lh-table"><thead><tr><th>'+e(t('When'))+'</th><th>'+e(t('What'))+'</th><th>'+e(t('Where'))+'</th><th>'+e(t('Details'))+'</th><th>'+e(t('Actions'))+'</th></tr></thead><tbody>'+
      rows.map(batch=>'<tr data-batch="'+e(batch.id)+'" data-kind="'+e(batch.kind)+'" data-label="'+e(batch.label)+'">'+
        '<td><time datetime="'+e(batch.start)+'">'+e(clock(batch.start))+'</time></td>'+
        '<td><i class="lh-kind" style="background:'+colour(batch.kind)+'"></i>'+e(t(BATCH_TEXT[batch.kind],{count:num(batch.count)}))+'</td>'+
        '<td><span class="lh-where lh-where-'+e(batch.label)+'">'+e(where(batch.label,(batch.reasons||[])[0]))+'</span></td>'+
        '<td>'+detail(batch)+'</td>'+
        '<td class="lh-actions"><button type="button" class="text-button" data-lh-open>'+e(t('Open'))+'</button>'+
        (batch.kind.startsWith('removed_')?'<button type="button" class="text-button" data-lh-plan>'+e(t('Check against a plan'))+'</button>':'')+
        (batch.kind==='removed_cloud'?'<button type="button" class="text-button" data-lh-dropbox>'+e(t('Check Dropbox'))+'</button>':'')+'</td></tr>').join('')+'</tbody></table>';
    for(const row of node('batches').querySelectorAll('tr[data-batch]')){
      const batch=rows.find(item=>item.id===row.dataset.batch);
      row.querySelector('[data-lh-open]').onclick=wrap(()=>open(batch));
      const plan=row.querySelector('[data-lh-plan]');if(plan)plan.onclick=()=>{planBatch=batch;node('plan-file').value='';node('plan-file').click();};
      const check=row.querySelector('[data-lh-dropbox]');if(check)check.onclick=wrap(()=>checkDropbox(batch));
    }
    const pages=Math.max(1,Math.ceil((data.batch_total||0)/50));
    node('pages').innerHTML=pages>1?'<button type="button" class="button secondary small" data-lh-page="-1"'+(state.page?'':' disabled')+'>'+e(t('Previous'))+'</button><span>'+e(t('Page {page} of {pages}',{page:num(state.page+1),pages:num(pages)}))+'</span><button type="button" class="button secondary small" data-lh-page="1"'+(state.page+1<pages?'':' disabled')+'>'+e(t('Next'))+'</button>':'';
    node('pages').querySelectorAll('[data-lh-page]').forEach(button=>button.onclick=wrap(async()=>{state.page+=Number(button.dataset.lhPage);await refresh();}));
  }

  async function open(batch){
    const data=await api('/api/history/batch/'+encodeURIComponent(batch.id)+'?'+new URLSearchParams({source:state.source}));
    const box=node('detail');
    const removal=batch.kind.startsWith('removed_');
    box.innerHTML='<h4>'+e(t(BATCH_TEXT[batch.kind],{count:num(batch.count)}))+' · '+e(clock(batch.start))+'</h4>'+
      '<table class="lh-table"><thead><tr><th>'+e(t(removal?'Title':'Playlist'))+'</th><th>'+e(t('Where'))+'</th><th>'+e(t(removal?'Copies':'Details'))+'</th><th></th></tr></thead><tbody>'+
      data.entries.map(entry=>removal
        ?'<tr data-entry="'+e(entry.id)+'"><td><bdi>'+e(entry.title||entry.id)+'</bdi><small class="subtle"> · '+e(entry.artist||'')+'</small><br><small class="lh-path">'+e(entry.path||'')+'</small></td><td><span class="lh-where lh-where-'+e(entry.label)+'">'+e(where(entry.label,entry.reason))+'</span></td><td>'+(entry.copies.length?entry.copies.map(c=>e(c.title||c.id)+' <small class="subtle">'+e(c.id)+'</small>').join('<br>'):e(t('No copy remains')))+'</td><td><button type="button" class="text-button" data-lh-entry="'+e(entry.id)+'">'+e(t('History'))+'</button></td></tr>'
        :'<tr><td>'+e(entry.name||entry.id)+'</td><td><span class="lh-where lh-where-'+e(entry.label)+'">'+e(where(entry.label,entry.reason))+'</span></td><td>'+(entry.rebuild?e(t('{lost} titles lost · {collapsed} duplicates collapsed · cloud {before} → {after}',{lost:num(entry.rebuild.titles_lost.length),collapsed:num(entry.rebuild.duplicates_collapsed),before:num(entry.rebuild.cloud_before),after:num(entry.rebuild.cloud_after)})):'')+'</td><td></td></tr>').join('')+
      '</tbody></table>'+(data.total>data.entries.length?'<p class="subtle">'+e(t('Showing {shown} of {total}',{shown:num(data.entries.length),total:num(data.total)}))+'</p>':'')+
      (removal?'<button type="button" class="button secondary small" data-lh-entries-csv>'+e(t('Export CSV'))+'</button>':'');
    box.hidden=false;
    box.querySelectorAll('[data-lh-entry]').forEach(button=>button.onclick=wrap(()=>showEntry(button.dataset.lhEntry)));
    const csv=box.querySelector('[data-lh-entries-csv]');
    if(csv)csv.onclick=wrap(async()=>{
      const entries=[];for(let offset=0;offset<data.total;offset+=200){entries.push(...(await api('/api/history/batch/'+encodeURIComponent(batch.id)+'?'+new URLSearchParams({source:state.source,offset:String(offset)}))).entries);}
      download('library-history-batch.csv',[['id','title','artist','path','service','removed_at','where','reason','copies'],...entries.map(r=>[r.id,r.title,r.artist,r.path,r.service,r.updated_at,r.label,r.reason||'',r.copies.map(c=>c.id).join(' ')])]);
    });
    box.scrollIntoView({block:'nearest'});
  }

  function lines(data){
    const out=[],entry=data.entry||{};
    if(entry.added_at)out.push([entry.added_at,t('added to the collection')+(entry.device?' · '+t('device {device}',{device:entry.device}):'')]);
    for(const row of data.playlists||[]){
      out.push([row.added_at,t('added to playlist {name}',{name:row.name||t('Untitled')})]);
      if(row.row_deleted)out.push([row.changed_at,(row.playlist_deleted?t('playlist {name} deleted',{name:row.name||t('Untitled')}):t('removed from playlist {name}',{name:row.name||t('Untitled')}))+' · '+t(row.label)]);
    }
    if(data.removal)out.push([data.removal.updated_at,t('removed {where}',{where:where(data.removal.label,data.removal.reason)})]);
    for(const row of data.journal||[])out.push([row.start_at,t('{field} changed: {before} → {after}',{field:I18n.field?I18n.field(row.field||''):row.field,before:shown(row.before),after:shown(row.after)})]);
    out.sort((a,b)=>String(a[0]).localeCompare(String(b[0])));
    const items=out.map(([when,text])=>'<li><time>'+e(moment(when))+'</time> '+e(text)+'</li>').join('');
    const copies=(data.copies||[]).map(c=>'<li><bdi>'+e(c.title||c.id)+'</bdi> <small class="subtle">'+e(c.id)+' · '+e(c.service||'')+' · '+e(t(c.state==='active'?'active':'Unknown'))+'</small></li>').join('');
    return (items?'<ul class="lh-lines">'+items+'</ul>':'<p class="subtle">'+e(t('No history recorded for this entry.'))+'</p>')+
      '<h4>'+e(t('Copies'))+'</h4>'+(copies?'<ul class="lh-lines">'+copies+'</ul>':'<p class="subtle">'+e(t('No copy remains'))+'</p>');
  }
  const shown=value=>value==null||value===''?'—':Array.isArray(value)?value.join(', '):String(value);

  async function showEntry(identity){
    const data=await api('/api/history/track/'+encodeURIComponent(identity)+'?'+new URLSearchParams({source:state.source}));
    node('entry-title').textContent=(data.entry.title||identity)+(data.entry.artist?' · '+data.entry.artist:'');
    node('entry-body').innerHTML='<p class="subtle lh-path">'+e(data.entry.path||'')+'</p>'+lines(data);
    node('entry').showModal();
  }

  async function fillTrack(container,source,trackId){
    container.innerHTML='<p class="subtle">'+e(t('Loading'))+'</p>';
    try{
      const data=await api('/api/history/track/'+encodeURIComponent(trackId)+'?'+new URLSearchParams({source}),{feedback:false});
      container.innerHTML=lines(data);
    }catch{
      container.innerHTML='<p class="subtle">'+e(t('No Library history for this entry in its capture.'))+'</p>';
    }
  }

  async function checkDropbox(batch){
    const {job}=await api('/api/history/dropbox',{method:'POST',body:JSON.stringify({source:state.source,batch_id:batch.id})});
    const result=await poll(job);
    const states=Object.values(result?.states||{}),count=value=>num(states.filter(s=>s===value).length);
    dropbox.set(batch.id,{present:count('present'),gone:count('gone'),unchecked:count('not_checked')});
    if(last)batches(last);
  }

  async function checkPlan(file){
    if(!file||!planBatch)return;
    const form=new FormData();form.append('source',state.source);form.append('batch_id',planBatch.id);form.append('file',file);
    const response=await fetch('/api/history/plan',{method:'POST',body:form,headers:{'X-Workbench-Token':token}});
    const body=await response.json().catch(()=>({}));
    if(!response.ok)throw new Error(body.error?I18n.error(body.error,body.error_key,body.error_params):t('The action could not be completed'));
    const groups=[['done_as_planned','Done as planned'],['planned_not_done','Planned, not done'],['done_not_planned','Done, not planned'],['without_copy','Removed without a remaining copy']];
    const box=node('detail');box.hidden=false;
    box.innerHTML='<h4>'+e(t('Plan check'))+' · '+e(file.name)+'</h4><dl class="lh-plan">'+groups.map(([key,label])=>'<div data-lh-plan-group="'+key+'"><dt>'+e(t(label))+'</dt><dd>'+num(body[key].length)+(body[key].length?'<small class="subtle"> · '+e(body[key].slice(0,20).join(', '))+(body[key].length>20?' …':'')+'</small>':'')+'</dd></div>').join('')+'</dl>';
    const guard=body.guard||{},count=key=>num((guard[key]||[]).length);
    // #262: a path goes into an XML removal playlist only when every active entry on it is planned.
    box.insertAdjacentHTML('beforeend','<h4>'+e(t('Before removing through rekordbox XML'))+'</h4><ul class="lh-lines" id="library-history-guard">'+
      '<li data-lh-guard="listable">'+e(t('Safe to list: {count}',{count:count('listable')}))+'</li>'+
      '<li data-lh-guard="blocked">'+e(t('Blocked, another entry shares the path: {count}',{count:count('blocked')}))+'</li>'+
      '<li data-lh-guard="several_passes">'+e(t('Path shared by planned entries, one pass each: {count}',{count:count('several_passes')}))+'</li>'+
      '<li data-lh-guard="no_path">'+e(t('No local path: {count}',{count:count('no_path')}))+'</li>'+
      '<li data-lh-guard="not_active">'+e(t('Already removed or not in this capture: {count}',{count:count('not_active')}))+'</li></ul>'+
      '<p class="subtle">'+e(t('After each Import Playlist and removal, check the result against the plan by ID.'))+'</p>'+
      ((guard.listable||[]).length?'<button type="button" class="button secondary small" id="library-history-guard-xml">'+e(t('Download guarded XML playlist'))+'</button>':''));
    const xml=node('guard-xml');
    if(xml)xml.onclick=wrap(async()=>{
      const form=new FormData();form.append('source',state.source);form.append('file',file);
      const response=await fetch('/api/history/plan/xml',{method:'POST',body:form,headers:{'X-Workbench-Token':token}});
      if(!response.ok){const failure=await response.json().catch(()=>({}));throw new Error(failure.error?I18n.error(failure.error,failure.error_key,failure.error_params):t('The action could not be completed'));}
      const url=URL.createObjectURL(await response.blob()),link=document.createElement('a');
      link.href=url;link.download='rekordbox-removal-guarded.xml';link.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
    });
  }

  function download(name,rows){
    const safe=value=>{let s=value==null?'':String(value);if(/^[\p{White_Space}\p{Cf}\p{Cc}]*[=+\-@]/u.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"';};
    const csv='﻿'+rows.map(row=>row.map(safe).join(',')).join('\r\n');
    const url=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'})),link=document.createElement('a');
    link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
  }

  async function exportBatches(){
    if(!last)return;
    const rows=[];const pages=Math.max(1,Math.ceil((last.batch_total||0)/50));
    for(let page=0;page<pages;page++){
      const query=new URLSearchParams({source:state.source,range:state.range,kinds:[...state.kinds].join(','),where:[...state.where].join(','),page:String(page)});
      rows.push(...(await api('/api/history?'+query)).batches);
    }
    download('library-history.csv',[['start','end','kind','count','where','reason','copies_remaining','playlists'],
      ...rows.map(b=>[b.start,b.end,b.kind,b.count,b.label,(b.reasons||[]).join(' '),b.copies_remaining??'',(b.playlists||[]).join(' | ')])]);
  }

  function maintenance(data){
    const rows=data.maintenance||[];
    node('maintenance').innerHTML=rows.length?'<ul class="lh-lines">'+rows.map(row=>'<li><time>'+e(moment(row.at))+'</time> '+e(t('Freed {size} because free disk space was below 20%',{size:bytes(row.freed_bytes)}))+'</li>').join('')+'</ul>':'<p class="subtle">'+e(t('No forced clean-up yet.'))+'</p>';
  }

  async function saveSettings(value){
    const settings=await api('/api/history/settings',{method:'POST',body:JSON.stringify(value)});
    node('auto').checked=settings.auto_capture;node('folder').value=settings.library_folder;
    notify(t('Library history settings saved'));
    if(last){last.settings=settings;summary(last);}
  }

  function bind(){
    const kinds=node('kinds'),wheres=node('where');
    kinds.innerHTML=KINDS.map(kind=>'<label><input type="checkbox" value="'+kind+'" checked><i class="lh-kind" style="background:'+colour(kind)+'"></i>'+e(t(KIND_NAMES[kind]))+'</label>').join('');
    wheres.innerHTML=WHERE.map(label=>'<label><input type="checkbox" value="'+label+'" checked><i class="lh-swatch-'+(label==='here'?'solid':label==='elsewhere'?'hatched':'outline')+'"></i>'+e(t(label))+'</label>').join('');
    const toggle=(set,input)=>{if(input.checked)set.add(input.value);else set.delete(input.value);};
    kinds.onchange=wrap(async event=>{toggle(state.kinds,event.target);if(!state.kinds.size){event.target.checked=true;state.kinds.add(event.target.value);}state.page=0;await refresh();});
    wheres.onchange=wrap(async event=>{toggle(state.where,event.target);if(!state.where.size){event.target.checked=true;state.where.add(event.target.value);}state.page=0;await refresh();});
    node('range').querySelectorAll('[data-range]').forEach(button=>button.onclick=wrap(async()=>{
      state.range=button.dataset.range;state.page=0;
      node('range').querySelectorAll('[data-range]').forEach(item=>item.setAttribute('aria-pressed',String(item===button)));
      await refresh();
    }));
    node('source').onchange=wrap(async()=>{state.source=node('source').value;state.page=0;dropbox.clear();node('detail').hidden=true;await refresh();});
    node('auto').onchange=wrap(()=>saveSettings({auto_capture:node('auto').checked}));
    node('folder-save').onclick=wrap(()=>saveSettings({library_folder:node('folder').value}));
    node('plan-file').onchange=wrap(()=>checkPlan(node('plan-file').files[0]));
    node('export').onclick=wrap(exportBatches);
    node('entry-close').onclick=()=>node('entry').close();
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',bind);else bind();
  return {load,fillTrack};
})();
