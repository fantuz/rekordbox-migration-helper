"""CI-only sharing journeys with synthetic metadata; no providers or personal files."""
import json
from pathlib import Path
import re
import time

from metadata_export import script_json


def embedded_data(document):
    match=re.search(r'window\.METADATA_SNAPSHOT=(.*?);</script>',document,re.S)
    assert match,'Standalone HTML has no metadata payload'
    return json.loads(match.group(1))


def wait_offline(page,expression,arg=None,timeout=30):
    """Wait until expression is true on an offline export page.

    The export's Content Security Policy has no 'unsafe-eval'. wait_for_function runs a string predicate through
    eval, which Chromium allows only on its first check, so a condition that became true later failed with
    EvalError. evaluate() is not affected, so poll with it.
    """
    deadline=time.monotonic()+timeout
    while not page.evaluate(expression,arg):
        assert time.monotonic()<deadline,f'Timed out waiting for {expression}'
        page.wait_for_timeout(50)


def check_sharing_ui(page,base,sid,output):
    page.select_option('#language','en')
    page.wait_for_function('document.documentElement.dataset.languageBusy!=="true"')
    # Opening Share asks for the export preview from the view switch and from the source list.
    # The same choices are sent once (#199).
    previews=[]
    def preview(request):
        if request.method=='POST' and request.url==base+'/api/quick-export/preview':previews.append(request.post_data)
    page.on('request',preview)
    with page.expect_response(lambda r:r.url==base+'/api/quick-export' and r.request.method=='GET'):
        page.locator('.nav[data-view="quick"]').click()
    page.wait_for_selector('#share-preset')
    page.wait_for_function('!document.querySelector("#share-disclosure").textContent.includes("…")')
    page.wait_for_timeout(500)
    assert len(previews)==1,previews
    opened=page.locator('#quick-source').input_value()
    page.select_option('#quick-source','lab:'+sid)
    page.wait_for_timeout(500)
    assert len(previews)==(1 if opened=='lab:'+sid else 2),(opened,previews)
    page.remove_listener('request',preview)
    assert page.locator('#share-preset').input_value()=='public'
    page.wait_for_function('!document.querySelector("#quick-generate").disabled')
    assert page.locator('#quick-paths').is_disabled()

    def generate():
        before=page.locator('#quick-history .export-record').count()
        page.locator('#quick-generate').click()
        page.wait_for_function('(before)=>document.querySelectorAll("#quick-history .export-record").length>before',arg=before)
        record=page.locator('#quick-history .export-record').first
        href=record.locator('a[href$="/report"]').get_attribute('href')
        details=page.context.request.get(base+href)
        assert details.ok,details.status
        info=details.json()
        html_file=next(f for f in info['files'] if f['kind']=='html')
        response=page.context.request.get(base+html_file['download'])
        assert response.ok,response.status
        return info,embedded_data(response.text()),response.text()

    public,aggregate,html=generate()
    assert aggregate['preset']=='public' and aggregate['rows']==[] and aggregate['columns']==[]
    assert aggregate['track_count']==12 and aggregate['aggregates']['tracks']==12
    assert aggregate['data_state']=='captured' and public['staged_changes_applied'] is False
    assert not aggregate['includes_paths']
    assert all(field not in aggregate['aggregates'] for field in ('playlists','play_count','date_added','last_played','id','title'))
    assert 'Local comment Ελληνικά' not in html and 'window.metadataExecuted=1' not in html
    public_path=(Path(output)/'synthetic-public-summary.html').resolve();public_path.write_text(html,encoding='utf-8')
    offline=page.context.new_page();errors=[];offline.on('pageerror',lambda error:errors.append(str(error)))
    try:
        offline.goto(public_path.as_uri(),wait_until='load')
        assert offline.locator('#navigation [data-view="tracks"]').count()==0
        assert offline.locator('.filters').is_hidden()
        assert offline.locator('#metadata-table tbody tr').count()>=1
        assert offline.locator('#metrics').inner_text().find('12')>=0
        assert offline.locator('#offline-bubble-map circle').count()>0
        assert offline.locator('#offline-bubble-dimension option').count()>1
        offline.select_option('#offline-bubble-dimension','artists')
        assert offline.locator('#offline-bubble-map circle').count()>0
        assert offline.locator('#offline-bubble-note').inner_text()
        assert offline.locator('#offline-bubble-legend span').count()>0
        offline.locator('#offline-bubble-map [role="button"]').first.click()
        wait_offline(offline,'new URLSearchParams(location.hash.slice(1)).get("view")==="artists"')
        offline.wait_for_selector('#navigation [data-view="artists"][aria-current="page"]',state='attached')
        assert offline.locator('#metadata-table tbody tr').count()>0
        offline.screenshot(path=str(Path(output)/'public-summary.png'))
        offline.goto(public_path.as_uri(),wait_until='load')
        offline.wait_for_selector('#navigation [data-view="index"][aria-current="page"]',state='attached')
        offline.select_option('#offline-bubble-dimension','genres')
        offline.evaluate('''() => {
          window.METADATA_SNAPSHOT.aggregates.categories.artists=Array.from({length:57},(_,i)=>({label:'Synthetic artist '+i,count:57-i}));
        }''')
        offline.select_option('#offline-bubble-dimension','artists')
        geometry=offline.locator('#offline-bubble-map').evaluate('''svg => {
          const bounds=svg.viewBox.baseVal;
          const circles=[...svg.querySelectorAll('circle')].map(c=>[c.cx.baseVal.value,c.cy.baseVal.value,c.r.baseVal.value]);
          return {count:circles.length,valid:circles.every(([x,y,r],i)=>r>0 && x-r>=0 && y-r>=0 && x+r<=bounds.width && y+r<=bounds.height &&
            circles.slice(0,i).every(([a,b,s])=>Math.hypot(x-a,y-b)>=r+s))};
        }''')
        assert geometry=={'count':46,'valid':True},geometry
        circle=offline.locator('#offline-bubble-map circle').first.element_handle()
        offline.locator('#metadata-table thead th button').first.click()
        offline.select_option('#page-size','100')
        assert circle.evaluate('node=>node.isConnected && node===document.querySelector("#offline-bubble-map circle")')
        offline.locator('#offline-bubble-map [role="button"]').first.press('Enter')
        wait_offline(offline,'new URLSearchParams(location.hash.slice(1)).get("view")==="artists"')
        # The address changes before the hashchange handler renders the view.
        offline.wait_for_selector('#navigation [data-view="artists"][aria-current="page"]',state='attached')
        # A page change draws only the new rows, retaining the result header and metrics.
        offline.select_option('#page-size','50')
        head=offline.locator('#metadata-table thead tr').element_handle()
        metric=offline.locator('#metrics article').first.element_handle()
        offline.locator('#next').click()
        assert offline.locator('#metadata-table tbody tr').count()==7
        assert offline.locator('#metadata-table tbody tr').first.locator('td').first.inner_text()=='Synthetic artist 50'
        assert head.evaluate('node=>node===document.querySelector("#metadata-table thead tr")')
        assert metric.evaluate('node=>node===document.querySelector("#metrics article")')
        # Minisite navigation must never interpret a DOM-controlled category as a URL scheme.
        minisite=(Path(output)/'index.html').resolve()
        minisite.write_text(html.replace('data-mode="single"','data-mode="multi"'),encoding='utf-8')
        offline.goto(minisite.as_uri(),wait_until='load')
        offline.evaluate("""() => {
          const key='javascript:window.bubbleNavigationExecuted=1//';
          window.METADATA_SNAPSHOT.aggregates.categories[key]=window.METADATA_SNAPSHOT.aggregates.categories.artists;
          const select=document.querySelector('#offline-bubble-dimension'),option=document.createElement('option');
          option.value=key;option.textContent='Synthetic invalid category';select.append(option);select.value=key;
          select.dispatchEvent(new Event('change'));
        }""")
        offline.locator('#offline-bubble-map [role="button"]').first.click()
        offline.wait_for_url(minisite.as_uri())
        assert offline.evaluate('window.bubbleNavigationExecuted') is None

        assert not errors,errors
    finally:offline.close()

    page.select_option('#share-preset','selected')
    page.wait_for_function('document.querySelector("#quick-generate").disabled')
    page.fill('#share-track-ids','t0, t9')
    page.wait_for_function('document.querySelector("#share-disclosure strong")?.textContent.startsWith("2 tracks") && !document.querySelector("#quick-generate").disabled')
    _,selected,_=generate()
    assert selected['track_count']==2 and len(selected['rows'])==2
    assert 'id' not in selected['columns'] and 'playlists' not in selected['columns']
    assert 'play_count' not in selected['columns'] and 'last_played' not in selected['columns']
    assert selected['rows'][0][selected['columns'].index('title')]=='Unknown'

    page.select_option('#share-preset','private')
    page.locator('#share-field-options summary').click()
    for checkbox in page.locator('[data-share-field]').all():checkbox.set_checked(checkbox.get_attribute('data-share-field')=='genre')
    page.locator('#share-working').check()
    page.wait_for_function('document.querySelector("#share-disclosure").textContent.includes("Metadata state: Working metadata") && !document.querySelector("#quick-generate").disabled')
    _,private,private_html=generate()
    assert private['columns']==['genre'] and private['data_state']=='working'
    assert private['rows']==[['Unknown'] if i%2==0 else ['House'] for i in range(12)]
    assert not private['staged_changes_applied']
    page.screenshot(path=str(Path(output)/'sharing-disclosure.png'))
    offline=page.context.new_page()
    try:
        private_path=(Path(output)/'synthetic-private-bubble.html').resolve()
        payload={**private,'rows':[['Other'],['House']],'track_count':2}
        private_path.write_text(re.sub(r'window\.METADATA_SNAPSHOT=.*?;</script>',lambda _:f'window.METADATA_SNAPSHOT={script_json(payload)};</script>',private_html,count=1,flags=re.S),encoding='utf-8')
        offline.goto(private_path.as_uri(),wait_until='load')
        offline.fill('#search','no matching track')
        offline.wait_for_selector('#offline-bubble-map',state='hidden')
        offline.fill('#search','')
        offline.locator('#offline-bubble-map [aria-label^="Other ·"]').click()
        wait_offline(offline,'new URLSearchParams(location.hash.slice(1)).get("genre")==="v:other"')
        # The address changes before the table is drawn again, so wait for the filtered rows.
        wait_offline(offline,'document.querySelector("#metadata-table tbody").innerText.trim()==="Other"')

        title_path=private_path.with_name('synthetic-title-only.html')
        payload={**private,'columns':['title'],'rows':[[f'Synthetic title {i:02}'] for i in range(62)],'track_count':62}
        title_path.write_text(re.sub(r'window\.METADATA_SNAPSHOT=.*?;</script>',lambda _:f'window.METADATA_SNAPSHOT={script_json(payload)};</script>',private_html,count=1,flags=re.S),encoding='utf-8')
        offline.goto(title_path.as_uri(),wait_until='load')
        assert offline.locator('#offline-bubble-panel').is_hidden()
        offline.locator('#metadata-table thead th button').first.click()
        head=offline.locator('#metadata-table thead tr').element_handle()
        metric=offline.locator('#metrics article').first.element_handle()
        offline.locator('#next').click()
        assert offline.locator('#metadata-table tbody tr').count()==12
        assert offline.locator('#metadata-table tbody tr').first.inner_text()=='Synthetic title 50'
        assert head.evaluate('node=>node===document.querySelector("#metadata-table thead tr")')
        assert metric.evaluate('node=>node===document.querySelector("#metrics article")')
        offline.select_option('#page-size','100')
        assert offline.locator('#metadata-table tbody tr').count()==62
        assert head.evaluate('node=>node===document.querySelector("#metadata-table thead tr")')
    finally:offline.close()

    xml=b'<DJ_PLAYLISTS><PRODUCT Version="7.0"/><COLLECTION Entries="1"><TRACK TrackID="44" Name="XML only private title" Artist="XML artist" Genre="House" AverageBpm="126" TotalTime="300" Location="file://localhost/C:/private-xml/track.mp3"/></COLLECTION><PLAYLISTS><NODE Name="ROOT" Type="0"/></PLAYLISTS></DJ_PLAYLISTS>'
    page.locator('#quick-xml-input').set_input_files({'name':'synthetic-collection.xml','mimeType':'application/xml','buffer':xml})
    page.locator('#quick-xml-form button[type="submit"]').click()
    page.wait_for_function('!busy && /^[a-f0-9]{32}$/.test(document.querySelector("#quick-source").value) && Journeys.context()?.source==="capture:"+document.querySelector("#quick-source").value')
    page.wait_for_selector('#preparation-dialog[open]')
    assert not page.locator('#preparation-scan').is_checked()
    page.locator('#preparation-later').click()
    page.select_option('#share-preset','public');page.locator('#share-working').uncheck()
    page.wait_for_function('document.querySelector("#share-disclosure strong")?.textContent.startsWith("1 track ·") && !document.querySelector("#quick-generate").disabled')
    _,from_xml,xml_html=generate()
    assert from_xml['aggregates']['tracks']==1 and from_xml['rows']==[]
    assert from_xml['aggregates']['categories']['artists'][0]['label']=='XML artist'
    assert 'XML only private title' not in xml_html and 'private-xml' not in xml_html
    # Leave the original shared snapshot selected for the remaining CI journeys.
    page.evaluate('(sid)=>Journeys.selectContext("snapshot:"+sid,true)',sid)
    return {'public_aggregate_only':True,'selected_track_list':True,'private_field_omission':True,
            'working_context_preserved':True,'empty_selection_disabled':True,'xml_only_input':True,
            'public_offline_render':True,'bounded_offline_graph':True,'bounded_offline_paging':True,'data':'synthetic fixture only'}
