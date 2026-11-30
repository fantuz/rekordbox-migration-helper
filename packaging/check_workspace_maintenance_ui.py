"""Maintenance confirmations and long path layout using invented evidence only."""


def check_workspace_maintenance_ui(browser,base,output):
    context=browser.new_context(locale='en-US',viewport={'width':1366,'height':900})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page=context.new_page();errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    synthetic=r'C:\Users\Example\AppData\Local\LibraryWorkbench\.temporary\0123456789abcdef0123456789abcdef'
    try:
        page.goto(base,wait_until='networkidle')
        guide=page.locator('#workflow-update-guide')
        assert guide.locator('[data-open-sessions]').is_hidden()
        guide.locator('summary').click()
        guide.locator('[data-open-sessions]').click()
        page.wait_for_selector('#sessions-dialog[open]')
        page.locator('#sessions-dialog .close-dialog').click()
        inventory_requests=[]
        page.route('**/api/investigations',lambda route:inventory_requests.append(route))
        with page.expect_request('**/api/investigations'):
            guide.locator('[data-view=investigations]').click()
        status=page.locator('#investigations-status')
        assert status.is_visible() and status.inner_text()=='Loading'
        assert page.locator('#investigations-content').get_attribute('aria-busy')=='true'
        assert len(inventory_requests)==1
        inventory_requests.pop().continue_()
        page.unroute('**/api/investigations')
        page.wait_for_selector('#workspace-maintenance')
        status.wait_for(state='hidden')
        previous=page.locator('#workspace-maintenance').element_handle();pending=[]
        page.route('**/api/investigations/cache/clear',lambda route:pending.append(route))
        with page.expect_request('**/api/investigations/cache/clear'):
            page.locator('#maintenance-cache').click()
        assert status.is_visible() and status.inner_text()=='Working'
        assert page.locator('#maintenance-fresh').is_disabled()
        assert page.locator('#maintenance-purge').is_disabled()
        assert page.locator('#investigations-preview').is_disabled()
        assert page.locator('#investigations-refresh').is_disabled()
        page.locator('#maintenance-cache').evaluate('(button)=>button.click()')
        assert len(pending)==1
        pending.pop().continue_()
        page.wait_for_function('(element)=>!element.isConnected',arg=previous)
        page.unroute('**/api/investigations/cache/clear')
        page.wait_for_selector('#maintenance-fresh')
        status.wait_for(state='hidden')
        assert page.locator('#investigations-refresh').is_enabled()
        page.route('**/api/investigations/preview',lambda route:pending.append(route))
        with page.expect_request('**/api/investigations/preview'):
            page.locator('#maintenance-fresh').click()
        assert status.is_visible() and status.inner_text()=='Loading'
        assert page.locator('#investigations-preview').is_disabled()
        assert len(pending)==1
        pending.pop().continue_()
        page.unroute('**/api/investigations/preview')
        page.wait_for_selector('#maintenance-ack')
        status.wait_for(state='hidden')
        assert page.locator('#maintenance-confirm').is_disabled()
        page.locator('#maintenance-ack').check()
        assert page.locator('#maintenance-confirm').is_enabled()
        # Preview only: this browser check must not erase other synthetic test evidence.
        page.screenshot(path=str(output/'workspace-maintenance-preview.png'))
        for theme in ('light','dark'):
            page.select_option('#theme',theme)
            for width in (1366,768,390):
                page.set_viewport_size({'width':width,'height':900})
                page.evaluate('(value)=>{document.querySelector("#cleanup-path").textContent=value;document.querySelector("#cleanup-dialog").showModal();}',synthetic)
                page.wait_for_selector('#cleanup-path wbr',state='attached')
                result=page.locator('#cleanup-path').evaluate('''e=>({text:e.textContent,font:parseFloat(getComputedStyle(e).fontSize),width:e.clientWidth,scroll:e.scrollWidth,padding:parseFloat(getComputedStyle(e).paddingLeft)})''')
                assert result['text']==synthetic, result
                assert result['font']<=12 and result['padding']>=10, result
                assert result['scroll']<=result['width']+1, result
                assert page.locator('#cleanup-confirm').is_disabled()
                page.screenshot(path=str(output/f'cleanup-path-{theme}-{width}.png'))
                page.locator('#cleanup-cancel').click()
        assert not errors,errors
        return {'update_guide':True,'cache_clear':True,'cache_clear_blocks_competing_actions':True,'inventory_loading_feedback':True,'cleanup_preview_loading_feedback':True,'fresh_preview_acknowledgment':True,'path_wrap':True,'copy_text_unchanged':True,'themes':['light','dark'],'widths':[1366,768,390],'synthetic':True}
    finally:
        context.close()
