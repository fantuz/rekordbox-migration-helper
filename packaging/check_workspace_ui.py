"""Synthetic CI interactions: source readiness, progress, preferences and layout."""
from ui_navigation import select_collection, open_collection_picker
import json
import urllib.request

from check_duplicate_review_ui import check_duplicate_review_ui
from ui_requests import RequestWatch
from check_track_details_ui import check_track_details_ui


def check_workspace_contrast(button):
    return button.evaluate('''button=>{
        const canvas = document.createElement('canvas');
        canvas.width = canvas.height = 1;
        const context = canvas.getContext('2d');
        function luminance(color){
            context.clearRect(0,0,1,1);
            context.fillStyle = color;
            context.fillRect(0,0,1,1);
            const [r,g,b] = [...context.getImageData(0,0,1,1).data].slice(0,3).map(channel=>{
                const value = channel / 255;
                return value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4;
            });
            return .2126*r + .7152*g + .0722*b;
        }
        const style = getComputedStyle(button);
        const a = luminance(style.color);
        const b = luminance(style.backgroundColor);
        return {ratio:(Math.max(a,b) + .05) / (Math.min(a,b) + .05),
                foreground:style.color, background:style.backgroundColor};
    }''')


def check_sidebar_keyboard(page):
    """Exercise the same buttons people use. The arrow keys only move focus."""
    navigation=page.get_by_role('navigation',name='Workspace navigation')
    groups={
        'Sources':['start','investigations','files','journeys','analyzer'],
        'Files':['inventory','file-health','reference','storage','cloud-connect','google-drive','dropbox'],
        'Insights':['statistics','history','library-history','insights','bubbles','intelligence','tonality'],
        'Enrich':['musicbrainz','onetagger'],
        'Cleanup':['review','collection-cleanup','lab'],
        'Migration':['exports','quick'],
        'Help':['activity','docs'],
    }
    assert navigation.get_by_role('group').count()==len(groups)
    assert navigation.locator('.nav[data-view]').count()==sum(map(len,groups.values()))
    assert navigation.locator('button').evaluate_all(
        'buttons=>buttons.filter(b=>b.tabIndex===0 && b.getClientRects().length).length'
    )==2*len(groups)
    current=navigation.locator('[aria-current="page"]').get_attribute('data-view')
    for name,views in groups.items():
        group=navigation.get_by_role('group',name=name,exact=True)
        title=group.get_by_role('button',name=name,exact=True)
        toolbar=group.get_by_role('toolbar',name=name,exact=True)
        assert title.get_attribute('aria-expanded')=='true'
        assert title.get_attribute('aria-controls')==toolbar.get_attribute('id')
        assert toolbar.get_attribute('aria-orientation')=='vertical'
        buttons=toolbar.get_by_role('button')
        assert buttons.evaluate_all('nodes=>nodes.map(node=>node.dataset.view)')==views
        assert toolbar.locator('[tabindex="0"]').count()==1
        assert group.locator('button').evaluate_all('nodes=>nodes.every(n=>parseFloat(getComputedStyle(n).fontSize)>=12)')
    title=page.locator('#nav-title-sources')
    title.focus()
    page.keyboard.press('Tab')
    page.keyboard.press('Home')
    for key,view in [('ArrowUp','analyzer'),('ArrowDown','start'),('End','analyzer'),('Home','start'),
                     ('ArrowDown','investigations'),('ArrowDown','files')]:
        page.keyboard.press(key)
        assert navigation.locator('.nav:focus').get_attribute('data-view')==view
    assert navigation.locator('[aria-current="page"]').get_attribute('data-view')==current
    page.keyboard.press('Tab')
    files=page.locator('#nav-title-files')
    assert files.evaluate('button=>button===document.activeElement')
    page.keyboard.press('Space')
    assert files.get_attribute('aria-expanded')=='false'
    assert page.locator('#nav-links-files').is_hidden()
    page.keyboard.press('Tab')
    assert page.locator('#nav-title-insights').evaluate('button=>button===document.activeElement')
    page.keyboard.press('Shift+Tab')
    page.keyboard.press('Enter')
    assert files.get_attribute('aria-expanded')=='true'
    page.keyboard.press('Tab')
    page.keyboard.press('End')
    assert navigation.locator('.nav:focus').get_attribute('data-view')=='dropbox'
    page.keyboard.press('Home')
    page.keyboard.press('Enter')
    page.wait_for_selector('#view-inventory')
    assert page.locator('#page-title').evaluate('el=>el===document.activeElement')
    assert page.locator('#inventory-search').get_attribute('aria-label')=='Search the media inventory'
    page.locator('.nav[data-view="exports"]').click()


def check_workspace_ui(browser,page,base,sid,output,offline,watch):
    with urllib.request.urlopen(base+'/api/lab') as response:lab=json.load(response)
    page.select_option('#language','en');page.wait_for_function('document.documentElement.dataset.languageBusy!=="true"')
    page.locator('.nav[data-view="files"]').click()
    entry=page.locator('.local-library-entry');assert entry.is_visible()
    local=entry.locator('[data-view="analyzer"]')
    assert local.inner_text()=='Use local library'
    for theme in ('light','dark'):
        page.select_option('#theme',theme)
        page.wait_for_function('theme => document.documentElement.dataset.theme === theme', arg=theme)
        contrast=check_workspace_contrast(local)
        assert contrast['ratio']>=4.5,(theme,contrast)
        assert page.locator('.sidebar').evaluate('(el)=>getComputedStyle(el).backgroundColor!==getComputedStyle(document.body).backgroundColor')
        assert local.evaluate('(el)=>getComputedStyle(el).backgroundColor!==getComputedStyle(document.body).backgroundColor')
        page.screenshot(path=str(output/('local-library-entry-'+theme+'.png')))
    local.click();assert page.locator('#view-analyzer').is_visible()
    assert page.locator('#analyzer-directory').is_visible()
    assert page.locator('#progress').is_visible() is False
    page.locator('.nav[data-view="files"]').click()
    guide=page.locator('.file-preparation-guide');assert guide.is_visible()
    assert 'File → Library → Backup Library' in guide.inner_text()
    assert 'File → Export Collection in xml format' in guide.inner_text()
    assert guide.locator('p').evaluate_all('(els)=>els.every(el=>parseFloat(getComputedStyle(el).fontSize)>=13)')
    page.screenshot(path=str(output/'input-file-guide.png'))
    page.locator('#view-files [data-open-import]').click();page.wait_for_selector('#import-dialog[open]')
    assert page.locator('#import-dialog .import-file-guide').is_visible()
    page.screenshot(path=str(output/'import-file-guide.png'))
    page.locator('#import-dialog [data-help-doc="inputs-and-restore"]').click()
    page.wait_for_selector('#import-dialog',state='hidden')
    page.wait_for_function('document.querySelector("#docs-source").textContent.startsWith("docs/INPUTS-AND-RESTORE.md")')
    assert page.locator('#docs-content h2').first.inner_text()=='Create your input files and restore an edited copy'
    page.locator('.nav[data-view="exports"]').click()
    restore=page.locator('.restore-file-guide');restore.scroll_into_view_if_needed()
    assert 'File → Library → Restore Library' in restore.inner_text()
    assert 'Do not import it after restoring the ZIP.' in restore.inner_text()
    page.screenshot(path=str(output/'restore-file-guide.png'))
    check_sidebar_keyboard(page)
    for size in ('compact','standard','wide'):
        page.select_option('#sidebar-size',size)
        bounds=page.locator('.sidebar').bounding_box()
        assert round(bounds['width'])=={'compact':200,'standard':240,'wide':300}[size]
    page.locator('#nav-title-sources').click()
    page.locator('#nav-title-help').click()
    watch.reload(wait_until='networkidle');assert page.locator('#sidebar-size').input_value()=='wide'
    assert page.locator('#nav-links-sources').is_hidden()
    # An obsolete bookmark must not change the selected view or reopen a group.
    page.evaluate("WorkspaceNavigation.enter('retired-view')")
    assert page.locator('#nav-links-sources').is_hidden()
    page.locator('#nav-title-sources').click()
    assert page.locator('#nav-links-help').is_hidden()
    page.evaluate("location.hash='#docs'")
    page.wait_for_selector('#view-docs')
    assert page.locator('#nav-title-help').get_attribute('aria-expanded')=='true'
    assert page.locator('#nav-links-help .nav[aria-current="page"][tabindex="0"]').get_attribute('data-view')=='docs'
    # Restore the expanded preference for subsequent interactions in this same context.
    page.locator('#nav-title-help').click()
    page.locator('#nav-title-help').click()
    page.select_option('#sidebar-size','standard')
    # Saved investigations must not retain a selection-like edge after navigation.
    for theme in ('light','dark'):
        page.select_option('#theme',theme)
        for view in ('investigations','bubbles','files'):
            page.locator('.nav[data-view="'+view+'"]').click()
            assert page.locator('.sidebar .nav.active').count()==1
            assert page.locator('.sidebar .nav[aria-current="page"]').get_attribute('data-view')==view
            assert page.locator('.sidebar .nav:not(.active)').evaluate_all('''els=>els.every(el=>{
                const style=getComputedStyle(el),edge=style.direction==='rtl'?'borderRightColor':'borderLeftColor';
                return style[edge]==='rgba(0, 0, 0, 0)' && style.backgroundColor==='rgba(0, 0, 0, 0)';
            })''')
            if view=='bubbles':page.screenshot(path=str(output/('sidebar-selection-'+theme+'.png')))
    page.select_option('#theme','light')
    page.locator('.nav[data-view="investigations"]').focus();page.keyboard.press('ArrowDown')
    assert page.locator('.nav[data-view="files"]').evaluate('e=>e.matches(":focus-visible") && parseFloat(getComputedStyle(e).outlineWidth)>=2')
    page.locator('.nav[data-view="exports"]').click();page.wait_for_selector('#collection-metrics',state='visible')
    assert page.locator('#collection-metrics small').evaluate_all('(els)=>els.every(el=>parseFloat(getComputedStyle(el).fontSize)>=13)')
    assert page.locator('#collection-metrics article>span').evaluate_all('(els)=>els.every(el=>parseFloat(getComputedStyle(el).fontSize)>=12)')
    page.screenshot(path=str(output/'summary-cards.png'))
    # No metadata snapshot yet, despite an XML/ZIP workspace being available.
    ready=False;done=False
    select_collection(page,'#journey-context-source','snapshot:'+sid)
    page.wait_for_function('(id)=>Journeys.context()?.snapshot===id',arg=sid)
    scope=page.evaluate('Journeys.context().scope_key')
    def library(route):route.fulfill(json={**lab,'workspace':'synthetic-loaded-library','snapshots':lab['snapshots'] if ready else []})
    def capture(route):
        if route.request.method=='GET':
            route.fulfill(json={'source':'snapshot:'+sid,'scope':scope,'label':'Synthetic capture',
                'snapshot':{'id':sid} if ready else None,'file_health':{'state':'not_started','done':0}})
        else:
            assert route.request.post_data_json['source']=='snapshot:'+sid
            route.fulfill(json={'job':'synthetic-capture'})
    def task(route):route.fulfill(json={'status':'complete','result':{'id':sid,'scope':scope},'progress':100,'message':'Synthetic capture complete'} if done else {'status':'running','progress':35,'message':'Preparing synthetic metadata'})
    page.route('**/api/lab',library);page.route('**/api/library-preparation*',capture);page.route('**/api/tasks/synthetic-capture',task)
    page.locator('.nav[data-view="bubbles"]').click();page.wait_for_selector('#bubble-empty',state='visible')
    assert page.locator('#bubble-dimension option').count()>10
    assert page.locator('#bubble-dimension').is_disabled()
    assert page.locator('#bubble-empty [data-insight-capture]').is_enabled()
    page.locator('#bubble-expand').click();page.wait_for_selector('#bubble-expanded[open]')
    open_collection_picker(page,'#bubble-snapshot')
    page.locator('#bubble-expanded [data-view="lab"]').click()
    page.wait_for_selector('#bubble-expanded',state='hidden')
    assert page.locator('#view-lab').is_visible()
    assert page.locator('#view-bubbles').is_hidden()
    page.locator('.nav[data-view="bubbles"]').click();page.wait_for_selector('#bubble-empty',state='visible')
    page.locator('#bubble-empty [data-insight-capture]').click()
    page.wait_for_selector('#preparation-dialog[open]')
    page.locator('#preparation-form button[type="submit"]').click();page.wait_for_selector('#progress[open]')
    box=page.locator('#progress').evaluate('''node=>{
        const {x,y,width,height} = node.getBoundingClientRect();
        const feedback = node.querySelector('#request-activity:not([hidden])');
        const added = feedback ? feedback.getBoundingClientRect().height +
            parseFloat(getComputedStyle(feedback).marginBlockStart) : 0;
        return {x,y,width,height:height-added};
    }''')
    viewport=page.evaluate('({width:document.documentElement.clientWidth,height:document.documentElement.clientHeight,left:document.documentElement.getBoundingClientRect().left})')
    assert abs(box['x']+box['width']/2-viewport['left']-viewport['width']/2)<3
    assert abs(box['y']+box['height']/2-viewport['height']/2)<3
    page.keyboard.press('Escape');assert page.locator('#progress').is_visible()
    page.keyboard.press('Tab');assert page.locator('#progress').evaluate('(el)=>el.contains(document.activeElement)')
    page.screenshot(path=str(output/'centered-progress.png'))
    ready=True;done=True;page.wait_for_selector('#progress',state='hidden');page.wait_for_selector('#library-bubbles[data-state="ready"] circle')
    page.locator('#bubble-colour-cloud').click();page.wait_for_function('document.querySelector("#bubble-dimension").value==="colour" && document.querySelector("#library-bubbles").dataset.state==="ready"')
    assert page.locator('#bubble-metric').input_value()=='tracks'
    assert page.locator('#library-bubbles circle').count()==2
    assert page.locator('#library-bubbles').evaluate('(el)=>el.viewBox.baseVal.width>0 && el.viewBox.baseVal.height>0')
    assert page.locator('#library-bubbles').evaluate('''el=>{const circles=[...el.querySelectorAll('circle')].map(c=>{const g=c.parentNode.transform.baseVal.consolidate().matrix;return {x:g.e,y:g.f,r:Number(c.getAttribute('r'))}}),v=el.viewBox.baseVal;return circles.every((a,i)=>a.x-a.r>=v.x && a.y-a.r>=v.y && a.x+a.r<=v.x+v.width && a.y+a.r<=v.y+v.height && circles.slice(i+1).every(b=>Math.hypot(a.x-b.x,a.y-b.y)>=a.r+b.r))}''')
    assert page.locator('#bubble-empty').is_hidden()
    assert page.locator('#library-bubbles circle').evaluate_all('(els)=>els.every(el=>Number(el.getAttribute("r"))>0)')
    def inspector_bounds():
        return page.locator('#bubble-selected').evaluate('''el=>{const r=el.getBoundingClientRect(),s=document.querySelector('#library-bubbles').getBoundingClientRect(),w=el.closest('.bubble-workspace').getBoundingClientRect();return {x:r.x-w.x,y:r.y-w.y,width:r.width,height:r.height,bottom:r.bottom-w.y,svgTop:s.y-w.y,workspaceCenter:w.width/2}}''')
    def check_inspector():
        assert page.locator('#bubble-selected').is_visible()
        baseline=inspector_bounds()
        assert baseline['bottom']<=baseline['svgTop']+1
        assert abs(baseline['x']+baseline['width']/2-baseline['workspaceCenter'])<2
        assert page.locator('#library-bubbles title').count()==0
        assert page.locator('#bubble-selected p, #bubble-selected li, #bubble-selected>small').evaluate_all('(els)=>els.every(el=>parseFloat(getComputedStyle(el).fontSize)>=12)')
        group=page.locator('#bubble-groups .bubble-group-button').nth(1)
        expected=group.locator('span').inner_text();group.hover()
        page.wait_for_function('(expected)=>document.querySelector("#bubble-selected h4").textContent===expected',arg=expected)
        after_hover=inspector_bounds()
        for field in ('x','y','width','height','svgTop'):assert abs(after_hover[field]-baseline[field])<1.5,(field,baseline,after_hover)
        node=page.locator('#library-bubbles g.bubble-node').first;label=node.get_attribute('aria-label');node.focus()
        page.wait_for_function('(label)=>label.startsWith(document.querySelector("#bubble-selected h4").textContent+", ")',arg=label)
        after_focus=inspector_bounds()
        for field in ('x','y','width','height','svgTop'):assert abs(after_focus[field]-baseline[field])<1.5,(field,baseline,after_focus)
    check_inspector()
    page.locator('#library-bubbles').scroll_into_view_if_needed()
    page.locator('#bubble-expand').click();page.wait_for_selector('#bubble-expanded[open]')
    assert page.locator('#bubble-expanded').bounding_box()['width']>page.viewport_size['width']*.9
    page.wait_for_selector('#bubble-expanded #library-bubbles',state='visible')
    assert page.locator('#bubble-expanded #library-bubbles').bounding_box()['height']>=320
    assert page.locator('#bubble-expanded #library-bubbles circle').first.is_visible()
    assert page.locator('#bubble-expanded #bubble-dimension').is_visible()
    check_inspector()
    page.locator('#bubble-selected').scroll_into_view_if_needed()
    page.screenshot(path=str(output/'colour-cloud.png'))
    page.keyboard.press('Escape');page.wait_for_selector('#bubble-expanded',state='hidden')
    page.locator('#library-bubbles g.bubble-node').first.click();page.wait_for_function('document.querySelector("#library-bubbles").dataset.state==="ready" && document.querySelectorAll("#bubble-breadcrumbs button").length===2')
    page.locator('#bubble-reset').click();page.wait_for_function('document.querySelectorAll("#bubble-breadcrumbs button").length===1 && document.querySelector("#library-bubbles").dataset.state==="ready"')
    page.unroute('**/api/lab',library);page.unroute('**/api/library-preparation*',capture);page.unroute('**/api/tasks/synthetic-capture',task)
    duplicate_review=check_duplicate_review_ui(browser,base,output)
    quick_edits=check_track_details_ui(browser,base,output)
    # Browser locale fallback, persistence and blocked local storage must not stop startup.
    for locale,blocked in [('pl-PL',False),('nl-NL',False),('fr-FR',True)]:
        context=browser.new_context(locale=locale,viewport={'width':390,'height':844})
        if blocked:context.add_init_script("Object.defineProperty(window,'localStorage',{get(){throw new DOMException('Disabled for synthetic check','SecurityError')}})")
        else:context.add_init_script("if(!sessionStorage.getItem('seeded')){localStorage.setItem('library-workbench.language.v1','unsupported');localStorage.setItem('library-workbench.sidebar-size.v1','invalid');sessionStorage.setItem('seeded','1')}")
        other=context.new_page();errors=[];other.on('pageerror',lambda e:errors.append(str(e)));other_watch=RequestWatch(other)
        other.goto(base,wait_until='networkidle');expected='fr' if blocked else 'pl' if locale=='pl-PL' else 'en'
        assert other.locator('html').get_attribute('lang')==expected
        assert other.locator('#sidebar-size').input_value()=='standard'
        other.select_option('#language','de');other.wait_for_function('document.documentElement.lang==="de" && document.documentElement.dataset.languageBusy!=="true"')
        assert other.evaluate('document.documentElement.scrollWidth<=window.innerWidth+1')
        assert other.locator('.sidebar .nav-group').evaluate_all(
            'nodes=>nodes.every(node=>node.scrollWidth<=node.clientWidth+1)'
        )
        other.screenshot(path=str(output/('narrow-'+locale+'.png')))
        # The stacked navigation fills the first screen: a chosen view is brought into sight and its heading takes focus.
        assert other.evaluate('window.scrollY')==0
        other.locator('button.nav[data-view="docs"]').click()
        other.wait_for_function('(()=>{const box=document.querySelector("#page-title").getBoundingClientRect();return document.activeElement?.id==="page-title" && box.top>=0 && box.bottom<=innerHeight})()')
        assert not other.locator('#view-docs').is_hidden()
        if not blocked:other_watch.reload(wait_until='networkidle');assert other.locator('html').get_attribute('lang')=='de'
        assert not errors,errors
        context.close()
    return {'grouped_navigation':True,'narrow_navigation_reveals_view':True,'sidebar_preference':True,'loaded_workspace_capture_ui':True,'centered_modal_progress':True,'colour_cloud_and_drilldown':True,'stable_horizontal_inspector':True,'summary_card_readability':True,'locale_fallback_and_blocked_storage':True,'narrow_layout':True,'capture_transport':'synthetic stub; no personal input files','duplicate_review':duplicate_review,'quick_edits':quick_edits}
