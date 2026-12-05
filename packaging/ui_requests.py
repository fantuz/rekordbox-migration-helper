"""Let a page's requests finish before a check reloads or leaves the document.

WebKit reports a fetch that document teardown cancels as a page error
("... due to access control checks"), so a check that collects page errors
must not reload while a request is in flight. Playwright's
``wait_for_load_state('networkidle')`` does not wait for that: once a document
has been idle it returns at once for the rest of that document's life.

Every Workbench page also polls in the background. A poll that its timer starts
after a reload has begun cannot be waited for, so a check reloads just after a
poll: with ``RequestWatch.reload()``, or ``RequestWatch.between_polls()`` before
it leaves the page in another way.
"""

import time
from urllib.parse import urlsplit

POLL = 50
# static/enrichment.js asks for this four seconds after its previous request for it has ended.
BACKGROUND_POLL = '/api/lab/musicbrainz/batches'
POLL_INTERVAL = 4000


def background_poll(request):
    return request.method == 'GET' and urlsplit(request.url).path == BACKGROUND_POLL


def wait_until(page, condition, limit, message):
    """Wait for a state that the page's events record, ``limit`` milliseconds at most."""
    waited = 0
    while not condition():
        if waited >= limit:
            raise AssertionError(message)
        page.wait_for_timeout(POLL)
        waited += POLL


class RequestWatch:
    """The requests of one page that have started and have neither finished nor failed."""

    def __init__(self, page):
        self.page = page
        self.pending = set()
        self.started = 0
        self.navigation = None
        # The place of the latest background poll among the requests started, and when a poll last ended.
        self.poll_started = None
        self.polled = None
        page.on('request', self._start)
        page.on('requestfinished', self._end)
        page.on('requestfailed', self._fail)
        page.on('download', self._download)
        page.on('framenavigated', self._navigated)

    def _start(self, request):
        self.started += 1
        if background_poll(request):
            self.poll_started = self.started
        self.pending.add(request)
        if request.is_navigation_request() and request.frame == self.page.main_frame:
            self.navigation = request

    def _end(self, request):
        self.pending.discard(request)
        if background_poll(request):
            self.polled = time.monotonic()

    def _fail(self, request):
        self._end(request)
        # A navigation that fails leaves the document in place.
        if request is self.navigation:
            self.navigation = None

    def _download(self, download):
        # So does a navigation that becomes a download. Chromium reports its request as failed, but
        # Firefox reports it as finished. WebKit 26.6 (Playwright 1.63) downloads no text, JSON, XML or HTML
        # attachment: it shows the file as a new document, and _navigated ends that navigation. WebKit 27.2
        # (Playwright 1.65.2, as requirements-browser.txt pins it) downloads such a file from a server, then
        # reports the request as failed ("Frame load interrupted"); a fulfilled one it only reports as failed,
        # and _fail ends that navigation.
        if self.navigation is not None and download.url == self.navigation.url:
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

    def between_polls(self, quiet=500, limit=15000):
        """Return when no request is in flight and the next background poll is at least 2 seconds away.

        The poll timer keeps running while a reload or another navigation begins. If it fires
        then, WebKit reports the cancelled fetch as a page error, and Playwright reports no
        request for it, so settle() cannot wait for it. In a quiet page the next request is that
        poll: this waits for it, and then for quiet again.
        """
        for _attempt in range(5):
            self.settle(quiet, limit)
            started = self.started
            # The interval is 15 seconds while the page is hidden.
            wait_until(self.page, lambda seen=started: self.started != seen, 20000, 'The page sent no background poll')
            if self.poll_started != started + 1:
                continue  # Another request came first: the page had not finished its own work.
            self.settle(quiet, limit)
            if self.polled is not None and (time.monotonic() - self.polled) * 1000 <= POLL_INTERVAL / 2:
                return
        raise AssertionError('The page was not quiet just after any of five background polls')

    def reload(self, **options):
        """Reload the page once its requests have finished, just after a background poll."""
        self.between_polls()
        return self.page.reload(**options)


def check_request_settling(browser, base, settle=RequestWatch.settle, reload=RequestWatch.reload):
    """A slow request that starts after the wait began has finished when the wait returns.

    So has a slow request that was in flight when the page changed its address
    with history.pushState, also after a link that downloads a file. A reload
    begins at most 2 seconds after a background poll, also when the page's own
    requests end late in the poll interval, and it cancels nothing. This runs in
    every browser, because the checks that reload rely on it and only WebKit
    reports the cancelled fetch.
    """
    context = browser.new_context()
    page = context.new_page()
    errors, ended, polled, navigations = [], [], [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('requestfinished', lambda request: ended.append(request.url))
    page.on('requestfailed', lambda request: ended.append(request.url))
    page.on('requestfinished', lambda request: polled.append(time.monotonic()) if background_poll(request) else None)

    def navigation(request):
        if request.is_navigation_request() and request.frame == page.main_frame:
            navigations.append(time.monotonic())

    page.on('request', navigation)
    watch = RequestWatch(page)
    probe = base + '/api/status?settling'

    def hold(milliseconds):
        def held(route):
            page.wait_for_timeout(milliseconds)
            route.continue_()

        return held

    def kept_across_address_change(name):
        """A request in flight when the page calls history.pushState has finished when the wait returns."""
        address = probe + '&' + name
        page.route(lambda url: url == address, hold(1500))
        page.evaluate(
            "([url,name])=>{fetch(url);setTimeout(()=>history.pushState({},'','#'+name),100)}", [address, name]
        )
        settle(watch)
        return address in ended

    try:
        page.goto(base, wait_until='networkidle')
        page.route(lambda url: url == probe, hold(600))
        page.evaluate('url=>{setTimeout(()=>fetch(url),150)}', probe)
        settle(watch)
        assert probe in ended, 'The wait returned while a request was still in flight'
        assert not watch.pending, [request.url for request in watch.pending]
        # Workbench writes the view into the address with history.pushState. The document and its requests stay.
        assert kept_across_address_change('address'), (
            'The wait returned while a request was in flight across a change of address within the page'
        )
        # The background poll runs four seconds after the previous one ended. A request that ends late
        # in that interval must not let the reload begin when the next poll starts.
        polls = len(polled)
        wait_until(page, lambda: len(polled) > polls, 20000, 'The page sent no background poll')
        late = probe + '&late'
        page.route(lambda url: url == late, hold(2200))
        page.evaluate('url=>{fetch(url)}', late)
        reloaded = len(navigations)
        reload(watch, wait_until='networkidle')
        began = navigations[reloaded]
        since = began - max(at for at in polled if at <= began)
        assert since <= POLL_INTERVAL / 2000, 'The reload began %.1f s after the background poll' % since
        # Prepare export and other pages link to files that download. The document and its requests stay too.
        # WebKit 26.6 (Playwright 1.63) shows a text attachment such as this one as a new document instead of
        # downloading it, so this step comes last and begins between two background polls. WebKit 27.2
        # (Playwright 1.65.2, as pinned) keeps the document and reports this fulfilled attachment as a failed
        # request ("Frame load interrupted").
        attachment = probe + '&attachment'
        page.route(
            lambda url: url == attachment,
            lambda route: route.fulfill(
                body='synthetic',
                content_type='text/plain',
                headers={'Content-Disposition': 'attachment; filename="settling.txt"'},
            ),
        )
        watch.between_polls()
        page.evaluate(
            "url=>{const link=document.createElement('a');link.href=url;document.body.append(link);link.click();link.remove()}",
            attachment,
        )
        wait_until(page, lambda: attachment in ended, 10000, 'The download did not end')
        settle(watch)
        assert kept_across_address_change('after-download'), (
            'The wait returned while a request was in flight across a change of address after a download'
        )
        assert not errors, errors
        return {
            'late_slow_request_finished': True,
            'request_kept_across_address_change': True,
            'request_kept_after_download': True,
            'reload_just_after_background_poll': True,
            'seconds_from_poll_to_reload': round(since, 2),
            'reload_without_page_error': True,
        }
    finally:
        page.unroute_all(behavior='ignoreErrors')
        context.close()
