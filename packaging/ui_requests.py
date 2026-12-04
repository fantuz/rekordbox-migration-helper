"""Let a page's requests finish before a check reloads or leaves the document.

WebKit reports a fetch that document teardown cancels as a page error
("... due to access control checks"), so a check that collects page errors
must not reload while a request is in flight. Playwright's
``wait_for_load_state('networkidle')`` does not wait for that: once a document
has been idle it returns at once for the rest of that document's life.
"""

POLL = 50


class RequestWatch:
    """The requests of one page that have started and have neither finished nor failed."""

    def __init__(self, page):
        self.page = page
        self.pending = set()
        self.started = 0
        self.navigation = None
        page.on('request', self._start)
        page.on('requestfinished', self._end)
        page.on('requestfailed', self._fail)
        page.on('framenavigated', self._navigated)

    def _start(self, request):
        self.started += 1
        self.pending.add(request)
        if request.is_navigation_request() and request.frame == self.page.main_frame:
            self.navigation = request

    def _end(self, request):
        self.pending.discard(request)

    def _fail(self, request):
        self._end(request)
        # A navigation that fails or becomes a download leaves the document in place.
        if request is self.navigation:
            self.navigation = None

    def _navigated(self, frame):
        # A request the earlier document sent while it was torn down may never report its end.
        # A change of address within the document (history.pushState, a fragment) sends no
        # navigation request and keeps the document and its requests.
        if frame == self.page.main_frame and self.navigation is not None:
            self.navigation = None
            self.pending.clear()

    def settle(self, quiet=500, limit=15000):
        """Return once no request has started or been in flight for ``quiet`` milliseconds.

        The quiet time also covers a request that the page is about to send
        from a timer or an observer callback.
        """
        waited = calm = 0
        seen = self.started
        while calm < quiet:
            if waited >= limit:
                urls = ', '.join(sorted(request.url for request in self.pending))
                raise AssertionError('The page did not become quiet: ' + (urls or 'it kept sending requests'))
            self.page.wait_for_timeout(POLL)
            waited += POLL
            if self.pending or self.started != seen:
                seen = self.started
                calm = 0
            else:
                calm += POLL


def check_request_settling(browser, base, settle=RequestWatch.settle):
    """A slow request that starts after the wait began has finished when the wait returns.

    So has a slow request that was in flight when the page changed its address
    with history.pushState. Then a reload cancels nothing. This runs in every
    browser, because the checks that reload rely on it and only WebKit reports
    the cancelled fetch.
    """
    context = browser.new_context()
    page = context.new_page()
    errors, finished = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('requestfinished', lambda request: finished.append(request.url))
    watch = RequestWatch(page)
    probe = base + '/api/status?settling'

    def slow(route):
        page.wait_for_timeout(600)
        route.continue_()

    def held(route):
        page.wait_for_timeout(1500)
        route.continue_()

    try:
        page.goto(base, wait_until='networkidle')
        page.route(lambda url: url == probe, slow)
        page.evaluate('url=>{setTimeout(()=>fetch(url),150)}', probe)
        settle(watch)
        assert probe in finished, 'The wait returned while a request was still in flight'
        assert not watch.pending, [request.url for request in watch.pending]
        # Workbench writes the view into the address with history.pushState. The document and its requests stay.
        address = probe + '&address'
        page.route(lambda url: url == address, held)
        page.evaluate("url=>{fetch(url);setTimeout(()=>history.pushState({},'','#settling'),100)}", address)
        settle(watch)
        assert address in finished, (
            'The wait returned while a request was in flight across a change of address within the page'
        )
        page.reload(wait_until='networkidle')
        assert not errors, errors
        return {
            'late_slow_request_finished': True,
            'request_kept_across_address_change': True,
            'reload_without_page_error': True,
        }
    finally:
        page.unroute_all(behavior='ignoreErrors')
        context.close()
