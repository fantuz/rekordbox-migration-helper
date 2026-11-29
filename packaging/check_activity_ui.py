"""CI browser checks for pending work, using held local responses only."""


def check_activity_ui(browser,base,output):
    from playwright.sync_api import expect

    context=browser.new_context(locale='en-US',viewport={'width':1440,'height':1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page=context.new_page();errors=[];held={}
    page.on('pageerror',lambda error:errors.append(str(error)))
    def hold(route):
        held[route.request.url.split('wait-check=')[-1]]=route
    context.route('**/*wait-check=*',hold)
    try:
        page.goto(base,wait_until='networkidle')
        page.wait_for_selector('#request-activity',state='hidden')
        page.select_option('#theme','light')
        # A real navigation stays interactive while its documentation is loading.
        context.route('**/api/docs',lambda route:held.update(docs=route))
        page.locator('.nav[data-view="docs"]').click()
        page.evaluate('window.navigationFocus=document.activeElement')
        page.wait_for_function('!document.querySelector("#request-activity").hidden',timeout=2000)
        assert page.locator('dialog[open]').count()==0
        assert page.evaluate('document.activeElement===window.navigationFocus')
        page.wait_for_function('document.querySelector("#request-activity strong").textContent==="Waiting…"',timeout=2500)
        assert page.locator('#request-activity small').inner_text().startswith('Elapsed: ')
        page.screenshot(path=str(output/'activity-waiting-light.png'))
        # A second in-flight request must survive the first one's completion.
        page.evaluate('''() => {window.waitResults={};void api('/api/status?wait-check=second').then(()=>waitResults.second=true);}''')
        page.wait_for_timeout(300)
        held['docs'].continue_()
        page.wait_for_selector('#docs-content h1')
        context.unroute('**/api/docs')
        assert page.locator('#request-activity').is_visible()
        held['second'].continue_()
        page.wait_for_function('window.waitResults.second && document.querySelector("#request-activity").hidden')
        # Fast responses never flash the indicator; background polling stays quiet.
        page.evaluate('''async () => {window.activityFlashed=false;window.activityObserver=new MutationObserver(()=>{if(!document.querySelector('#request-activity').hidden)window.activityFlashed=true;});activityObserver.observe(document.querySelector('#request-activity'),{attributes:true,attributeFilter:['hidden']});await api('/api/status');}''')
        page.wait_for_timeout(350)
        assert page.evaluate('!window.activityFlashed')
        page.evaluate('activityObserver.disconnect()')
        page.evaluate("() => {void api('/api/status?wait-check=quiet',{feedback:false}).then(()=>waitResults.quiet=true);}")
        page.wait_for_timeout(1200)
        assert page.locator('#request-activity').is_hidden()
        held['quiet'].continue_();page.wait_for_function('window.waitResults.quiet')
        # Failure and abort settle the indicator without hiding another request.
        page.evaluate("() => {void api('/api/status?wait-check=error').catch(()=>waitResults.error=true);}")
        page.wait_for_selector('#request-activity',state='visible')
        held['error'].fulfill(status=503,json={'error':'The action could not be completed'})
        page.wait_for_function('window.waitResults.error && document.querySelector("#request-activity").hidden')
        page.evaluate("() => {window.waitAbort=new AbortController();void api('/api/status?wait-check=abort',{signal:waitAbort.signal}).catch(()=>waitResults.abort=true);}")
        page.wait_for_selector('#request-activity',state='visible')
        page.evaluate('waitAbort.abort()')
        page.wait_for_function('window.waitResults.abort && document.querySelector("#request-activity").hidden')
        # Show a failed non-JSON response inside its owning dialog. The
        # diagnostic clipboard includes no request parameter or response body.
        page.evaluate('''() => {
            Object.defineProperty(navigator,'clipboard',{configurable:true,value:{
                writeText:async text=>{window.copiedActivityDetails=text;}
            }});
            document.querySelector('#sessions-dialog').showModal();
            void wrap(()=>api('/api/status?wait-check=private-diagnostic-filename'))();
        }''')
        page.wait_for_selector('#sessions-dialog #request-activity',state='visible')
        held['private-diagnostic-filename'].fulfill(status=502,content_type='text/html',
                                                    body='<p>secret-upstream-token</p>')
        notification=page.locator('#sessions-dialog #toast')
        expect(notification).to_contain_text('The application returned an unreadable response.')
        expect(notification).not_to_contain_text('secret-upstream-token')
        notification.locator('summary').click()
        notification.get_by_role('button',name='Copy diagnostics').click()
        expect(notification).to_contain_text('Diagnostics copied')
        copied=page.evaluate('window.copiedActivityDetails')
        assert 'GET · HTTP 502' in copied and 'Library Workbench' in copied
        assert 'private-diagnostic-filename' not in copied and 'secret-upstream-token' not in copied
        page.evaluate('document.querySelector("#sessions-dialog").close()')
        notice=page.locator('main > .topbar + #toast')
        expect(notice).to_be_visible()
        assert notice.evaluate('e=>getComputedStyle(e).position==="static"')
        notice.get_by_role('button',name='Dismiss').click()
        expect(notice).to_be_hidden()
        # A failed cancellation leaves the foreground controls available for
        # a retry, without losing progress ownership or unlocking the app.
        page.evaluate('''() => {
            document.querySelector('#theme').focus();
            window.cancelAttempts=0;
            progress(35,'Synthetic cancellable operation',()=>{
                if(++cancelAttempts===1)throw Activity.failure('/api/tasks/synthetic/cancel','POST','response',503);
                finishProgress();
            });
            window.cancelBeforeWait=document.querySelector('#progress-cancel').getBoundingClientRect().top;
        }''')
        assert page.evaluate('document.querySelector("main").inert && document.querySelector(".sidebar").inert')
        page.evaluate('document.querySelector("#theme").focus()')
        assert page.evaluate('document.activeElement.id==="progress-title"')
        background=page.locator('.nav[data-view="start"]').bounding_box()
        assert background
        page.mouse.click(background['x']+background['width']/2,background['y']+background['height']/2)
        assert page.locator('#view-start').is_hidden()
        page.keyboard.press('Escape')
        expect(page.locator('#progress')).to_be_visible()
        page.keyboard.press('Tab')
        assert page.evaluate('document.querySelector("#progress").contains(document.activeElement)')
        cancel=page.locator('#progress-cancel')
        expect(page.locator('#progress #request-activity strong')).to_have_text('Waiting…')
        assert cancel.evaluate('e=>Math.abs(e.getBoundingClientRect().top-window.cancelBeforeWait)<1')
        cancel.click()
        page.wait_for_function('window.cancelAttempts===1')
        failure=page.locator('#progress #toast')
        expect(failure).to_contain_text('Operation failed')
        expect(cancel).to_be_enabled()
        expect(page.locator('#progress-bar')).to_have_attribute('value','35')
        failure.get_by_role('button',name='Dismiss').click()
        cancel.click()
        page.wait_for_function('window.cancelAttempts===2')
        expect(page.locator('#progress')).to_be_hidden()
        assert page.evaluate('!document.querySelector("main").inert && !document.querySelector(".sidebar").inert')
        assert page.evaluate('document.activeElement.id==="theme"')
        # Completing the most recent foreground task restores earlier pending
        # work and releases the busy state only after both tasks have settled.
        context.route('**/api/tasks/activity-older',lambda route:held.update({'activity-older':route}))
        context.route('**/api/tasks/activity-newer',lambda route:route.fulfill(json={'status':'complete','result':{}}))
        page.evaluate('''() => {void poll('activity-older').then(()=>waitResults.older=true);}''')
        page.wait_for_selector('#progress #request-activity',state='visible')
        page.evaluate('''() => {void poll('activity-newer').then(()=>waitResults.newer=true);}''')
        page.wait_for_function('window.waitResults.newer')
        expect(page.locator('#progress')).to_be_visible()
        assert page.evaluate('busy && document.querySelector("main").inert')
        held['activity-older'].fulfill(json={'status':'complete','result':{}})
        page.wait_for_function('window.waitResults.older && !busy')
        expect(page.locator('#progress')).to_be_hidden()
        context.unroute('**/api/tasks/activity-older')
        context.unroute('**/api/tasks/activity-newer')
        # Unchanged backend reports must not restart the waiting clock. A genuine
        # update does, while total elapsed time continues and cancellation works.
        page.evaluate('''() => {window.activityCancelled=false;progress(40,'Synthetic analysis step',()=>{activityCancelled=true;finishProgress();});window.repeatProgress=setInterval(()=>progress(40,'Synthetic analysis step'),300);}''')
        page.wait_for_function('document.querySelector("#progress #request-activity strong")?.textContent==="Waiting…"',timeout=2500)
        assert page.locator('#progress-label').inner_text()=='Synthetic analysis step'
        assert page.locator('#progress-bar').get_attribute('value')=='40'
        page.wait_for_function('document.querySelector("#request-activity p").textContent.startsWith("This is taking longer.")',timeout=35000)
        assert page.locator('#progress-cancel').is_enabled()
        page.screenshot(path=str(output/'activity-long-operation.png'))
        page.evaluate("clearInterval(repeatProgress);progress(60,'Synthetic next step')")
        assert page.locator('#request-activity strong').inner_text()=='Working'
        assert page.locator('#progress-bar').get_attribute('value')=='60'
        page.locator('#progress-cancel').click()
        page.wait_for_function('window.activityCancelled && !document.querySelector("#progress").open && document.querySelector("#request-activity").hidden')
        # Generic modal feedback stays in the top layer, fits mobile/RTL, and
        # honours reduced motion without moving keyboard focus.
        page.set_viewport_size({'width':390,'height':844});page.emulate_media(reduced_motion='reduce')
        page.select_option('#theme','dark');page.select_option('#language','ar')
        page.wait_for_function('document.documentElement.dataset.languageBusy!=="true"')
        page.wait_for_selector('#request-activity',state='hidden')
        page.evaluate('''() => {document.querySelector('#sessions-dialog').showModal();window.activityFocus=document.activeElement;void api('/api/status?wait-check=modal').then(()=>waitResults.modal=true);}''')
        page.wait_for_selector('#sessions-dialog #request-activity',state='visible')
        page.wait_for_function('document.querySelector("#request-activity").dataset.waiting==="true"')
        assert page.locator('#request-activity strong').inner_text()=='جارٍ الانتظار…'
        assert page.evaluate('document.activeElement===window.activityFocus')
        metrics=page.locator('#request-activity').evaluate('e=>({width:e.clientWidth,scroll:e.scrollWidth,animation:getComputedStyle(e.querySelector(".spinner")).animationName})')
        assert metrics['scroll']<=metrics['width']+1 and metrics['animation']=='none',metrics
        page.screenshot(path=str(output/'activity-modal-arabic-mobile.png'))
        held['modal'].continue_();page.wait_for_function('window.waitResults.modal && document.querySelector("#request-activity").hidden')
        page.evaluate('document.querySelector("#sessions-dialog").close()')
        assert not errors,errors
        return {'navigation':True,'concurrent_requests':True,'fast_requests_quiet':True,'background_quiet':True,
                'error_and_abort_cleanup':True,'unchanged_progress_waits':True,'progress_updates_reset_wait':True,
                'long_wait_notice':True,'cancellation':True,'inert_overlay_and_restored_focus':True,
                'cancel_retry':True,'overlapping_progress':True,'safe_diagnostics':True,
                'modal_mobile_rtl':True,'reduced_motion':True,'show_after_ms':200,'wait_after_ms':1000,'synthetic':True}
    finally:
        context.close()
