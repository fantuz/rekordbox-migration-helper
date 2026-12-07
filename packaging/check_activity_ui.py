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
        context.route('**/api/workspace',lambda route:held.update(startup=route))
        with page.expect_request('**/api/workspace'):
            page.goto(base,wait_until='domcontentloaded')
        startup=page.locator('#view-start')
        expect(startup.locator('.view-load-status')).to_have_text('Loading')
        assert startup.locator('.workflow-hero').evaluate('node=>node.inert')
        assert not page.locator('.sidebar').evaluate('node=>node.inert')
        expect(page.locator('#request-activity')).to_be_hidden()
        held['startup'].continue_()
        context.unroute('**/api/workspace')
        page.wait_for_function('location.hash==="#start" && !document.querySelector("#view-start [inert]")')
        expect(startup.locator('.view-load-status')).to_have_count(0)
        page.select_option('#theme','light')
        context.route('**/api/analyzer',lambda route:held.update(view=route))
        with page.expect_request('**/api/analyzer'):
            page.locator('.nav[data-view="analyzer"]').click()
        analyzer=page.locator('#view-analyzer')
        expect(analyzer.locator('.view-load-status')).to_have_text('Loading')
        assert analyzer.locator('.analyzer-layout').evaluate('node=>node.inert')
        expect(page.locator('#request-activity')).to_be_hidden()
        page.locator('.nav[data-view="start"]').click()
        expect(startup).to_be_visible()
        held['view'].fulfill(status=503,json={'error':'The action could not be completed'})
        page.wait_for_function('!document.querySelector("#view-analyzer [inert]")')
        context.unroute('**/api/analyzer')
        expect(page.locator('#toast [role=alert]')).to_be_visible()
        page.locator('#toast').get_by_role('button',name='Dismiss').click()
        # An error stays until dismissed, or until the reader chooses another page.
        page.evaluate("Activity.notify(new Error('Synthetic page failure'),true)")
        expect(page.locator('#toast [role=alert]')).to_be_visible()
        page.locator('.nav[data-view="start"]').click()
        expect(page.locator('#toast [role=alert]')).to_be_visible()
        page.locator('.nav[data-view="files"]').click()
        expect(page.locator('#toast')).to_be_hidden()
        page.locator('.nav[data-view="start"]').click()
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
        # A pending standalone request must hide its feedback while locked
        # progress is open, then resume its own feedback when the dialog closes.
        page.evaluate("() => {void api('/api/status?wait-check=while-locked').then(()=>waitResults.unlocked=true);}")
        expect(page.locator('#request-activity')).to_be_visible()
        expect(page.locator('#request-activity strong')).to_have_text('Waiting…')
        page.evaluate('''() => {
            const banner=document.querySelector('#request-activity');
            const dialog=document.querySelector('#progress');
            window.duplicateProgressNotice=false;
            window.progressNoticeObserver=new MutationObserver(()=>{
                if(dialog.open && !banner.hidden)window.duplicateProgressNotice=true;
            });
            progressNoticeObserver.observe(banner,{attributes:true,attributeFilter:['hidden']});
            progressNoticeObserver.observe(dialog,{attributes:true,attributeFilter:['open']});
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
        # Leave the dialog and regular request pending beyond the wait threshold.
        page.wait_for_timeout(1250)
        expect(page.locator('#request-activity')).to_be_hidden()
        assert page.evaluate('!window.duplicateProgressNotice')
        assert page.locator('#progress-label').inner_text()=='Synthetic cancellable operation'
        assert cancel.evaluate('e=>Math.abs(e.getBoundingClientRect().top-window.cancelBeforeWait)<1')
        # A failed cancellation stays in the active dialog and permits a retry.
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
        expect(page.locator('body > #request-activity')).to_be_visible()
        expect(page.locator('#request-activity strong')).to_have_text('Waiting…')
        held['while-locked'].continue_()
        page.wait_for_function('window.waitResults.unlocked && document.querySelector("#request-activity").hidden')
        # Completing the most recent foreground task restores earlier pending
        # work and releases the busy state only after both tasks have settled.
        context.route('**/api/tasks/activity-older',lambda route:held.update({'activity-older':route}))
        context.route('**/api/tasks/activity-newer',lambda route:route.fulfill(json={'status':'complete','result':{}}))
        page.evaluate('''() => {void poll('activity-older').then(()=>waitResults.older=true);}''')
        expect(page.locator('#progress')).to_be_visible()
        expect(page.locator('#request-activity')).to_be_hidden()
        page.evaluate('''() => {void poll('activity-newer').then(()=>waitResults.newer=true);}''')
        page.wait_for_function('window.waitResults.newer')
        expect(page.locator('#progress')).to_be_visible()
        assert page.evaluate('busy && document.querySelector("main").inert')
        held['activity-older'].fulfill(json={'status':'complete','result':{}})
        page.wait_for_function('window.waitResults.older && !busy')
        expect(page.locator('#progress')).to_be_hidden()
        context.unroute('**/api/tasks/activity-older')
        context.unroute('**/api/tasks/activity-newer')
        # A lost status request and a server error do not end the wait: the dialog stays open,
        # says it is reconnecting, and the job is followed to its result.
        flaky={'count':0}
        def flaky_status(route):
            flaky['count']+=1
            if flaky['count']==1:route.fulfill(json={'status':'running','progress':20,'message':'Synthetic long operation'})
            elif flaky['count']==2:route.abort()
            elif flaky['count']==3:held['flaky']=route
            elif flaky['count']==4:route.fulfill(status=502,json={'error':'Bad gateway'})
            else:route.fulfill(json={'status':'complete','progress':100,'result':{'kept':True}})
        context.route('**/api/tasks/activity-flaky',flaky_status)
        page.evaluate("() => {void poll('activity-flaky').then(result=>waitResults.flaky=result,error=>waitResults.flakyError=error.message);}")
        expect(page.locator('#progress-label')).to_have_text('Synthetic long operation')
        expect(page.locator('#progress-label')).to_have_text('Reconnecting…')
        expect(page.locator('#progress')).to_be_visible()
        expect(page.locator('#progress-bar')).to_have_attribute('value','20')
        expect(page.locator('#progress-cancel')).to_be_enabled()
        expect(page.locator('#toast')).to_be_hidden()
        assert page.evaluate('busy && document.querySelector("main").inert')
        while 'flaky' not in held:page.wait_for_timeout(100)
        held.pop('flaky').fulfill(json={'status':'running','progress':60,'message':'Synthetic long operation'})
        expect(page.locator('#progress-label')).to_have_text('Synthetic long operation')
        expect(page.locator('#progress-bar')).to_have_attribute('value','60')
        page.wait_for_function('window.waitResults.flaky?.kept===true || window.waitResults.flakyError',timeout=15000)
        assert page.evaluate('window.waitResults.flaky?.kept===true && !window.waitResults.flakyError && !busy')
        assert flaky['count']==5,flaky
        expect(page.locator('#progress')).to_be_hidden()
        expect(page.locator('#toast')).to_be_hidden()
        context.unroute('**/api/tasks/activity-flaky')
        # A missing job (404) still ends the wait at once.
        context.route('**/api/tasks/activity-missing',lambda route:route.fulfill(status=404,json={'error':'Task not found or expired; completed reports and exports remain saved'}))
        page.evaluate("() => {void poll('activity-missing').then(()=>waitResults.missing='resolved',()=>waitResults.missing='rejected');}")
        page.wait_for_function('window.waitResults.missing==="rejected"',timeout=3000)
        expect(page.locator('#progress')).to_be_hidden()
        context.unroute('**/api/tasks/activity-missing')
        # A quiet Dropbox checkpoint keeps its exact status and stable controls
        # without adding a second waiting indicator to the shared dialog.
        page.evaluate('''() => {
            window.activityCancelled=false;
            window.cloudCheckpoint={provider:'Dropbox',phase:'Downloading audio',unit:'bytes',
                completed:40,total:100,item:'Synthetic.mp3'};
            const cancel=()=>{activityCancelled=true;finishProgress();};
            progress(null,'',cancel,cloudCheckpoint);
            window.cloudCancelTop=document.querySelector('#progress-cancel').getBoundingClientRect().top;
            window.repeatProgress=setInterval(()=>progress(null,'',cancel,cloudCheckpoint),300);
        }''')
        page.wait_for_timeout(1250)
        expect(page.locator('#progress')).to_be_visible()
        expect(page.locator('#request-activity')).to_be_hidden()
        assert page.evaluate('!window.duplicateProgressNotice')
        expect(page.locator('#progress-label')).to_have_text('Dropbox · Downloading audio')
        expect(page.locator('#progress-counts')).to_have_text('Bytes 40 / 100')
        expect(page.locator('#progress-item')).to_have_text('Synthetic.mp3')
        expect(page.locator('#progress-bar')).to_have_attribute('value','40')
        expect(page.locator('#progress-cancel')).to_be_enabled()
        assert page.locator('#progress-cancel').evaluate('e=>Math.abs(e.getBoundingClientRect().top-window.cloudCancelTop)<1')
        page.screenshot(path=str(output/'activity-cloud-progress.png'))
        page.evaluate("clearInterval(repeatProgress);progress(null,'',null,{...cloudCheckpoint,completed:60})")
        expect(page.locator('#progress-bar')).to_have_attribute('value','60')
        expect(page.locator('#request-activity')).to_be_hidden()
        page.locator('#progress-cancel').click()
        page.wait_for_function('window.activityCancelled && !document.querySelector("#progress").open && document.querySelector("#request-activity").hidden')
        assert page.evaluate('!window.duplicateProgressNotice')
        page.evaluate('progressNoticeObserver.disconnect()')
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
        # After a reload the page follows again the job it was following, if that job still runs.
        page.evaluate("sessionStorage.setItem('library-workbench.jobs.v1',JSON.stringify(['activity-resumed','activity-finished']))")
        context.route(lambda url:url.endswith('/api/tasks?active=1'),lambda route:route.fulfill(
            json={'tasks':[{'id':'activity-resumed','status':'running','progress':50,'cancel_requested':False}]}))
        resumed={'count':0}
        def resumed_status(route):
            resumed['count']+=1
            if resumed['count']==1:route.fulfill(json={'status':'running','progress':50,'message':'Synthetic resumed operation'})
            else:held['resumed']=route
        context.route('**/api/tasks/activity-resumed',resumed_status)
        page.reload(wait_until='domcontentloaded')
        expect(page.locator('#progress-label')).to_have_text('Synthetic resumed operation')
        expect(page.locator('#progress-cancel')).to_be_enabled()
        assert page.evaluate("JSON.parse(sessionStorage.getItem('library-workbench.jobs.v1'))")==['activity-resumed']
        while 'resumed' not in held:page.wait_for_timeout(100)
        held.pop('resumed').fulfill(json={'status':'complete','progress':100,'result':{}})
        expect(page.locator('#progress')).to_be_hidden()
        expect(page.locator('#toast')).to_have_text('The operation that was running when the page reloaded has finished.')
        assert page.evaluate("sessionStorage.getItem('library-workbench.jobs.v1')") is None
        assert not errors,errors
        return {'navigation':True,'scoped_initial_loading':True,'scoped_navigation_failure_releases_controls':True,'concurrent_requests':True,'fast_requests_quiet':True,'background_quiet':True,
                'error_and_abort_cleanup':True,'locked_progress_single_status':True,'pending_feedback_resumes':True,
                'dropbox_progress_counts':True,'cancellation':True,'inert_overlay_and_restored_focus':True,
                'cancel_retry':True,'overlapping_progress':True,'poll_reconnects':True,'reload_resumes_job':True,'safe_diagnostics':True,
                'modal_mobile_rtl':True,'reduced_motion':True,'show_after_ms':200,'wait_after_ms':1000,'synthetic':True}
    finally:
        context.close()
