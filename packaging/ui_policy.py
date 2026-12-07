"""Fail a browser check when a page breaks its Content-Security-Policy.

The app serves every page with a strict policy (app.py, ``CONTENT_SECURITY_POLICY``): only its
own script files run. A browser refuses whatever breaks it, such as an inline handler or a
script from another origin, and the page simply loses that feature. ``PolicyWatch`` records
each ``securitypolicyviolation`` event of every page that a browser's contexts open, so a
check can fail on the first one instead of passing over a silently broken control.

The policy has no ``'unsafe-eval'``. Playwright's ``wait_for_function`` compiles its predicate
with ``eval`` inside the page, which the policy refuses, so ``PolicyWatch`` replaces it with
``wait_for_function`` below. That one sends the predicate as the source of an evaluated
function, which a page's policy does not govern, and polls it inside the page. Like Playwright's,
it calls a predicate that evaluates to a function with ``arg``, and without a ``timeout`` it waits
for the default set with ``set_default_timeout`` on the page or its context, else 30 seconds.
"""

import time

from playwright.sync_api import Error, Frame, Page, TimeoutError

BINDING = '__workbenchPolicyViolation'
LISTENER = (
    """addEventListener('securitypolicyviolation', event => {
    const report = window.%s;
    if (typeof report === 'function') report({
        page: location.href, directive: event.effectiveDirective || event.violatedDirective,
        blocked: event.blockedURI, source: event.sourceFile, line: event.lineNumber, sample: event.sample,
    });
}, true);"""
    % BINDING
)

# Playwright's own default for a page without set_default_timeout.
DEFAULT_TIMEOUT = 30000
EXPIRED = '__workbench_wait_expired__'
# The names start with __workbench so that a predicate's own free names still mean the page's globals.
WAIT = """async (__workbench) => {
    const __workbenchRead = () => (
%s
    );
    const __workbenchStarted = performance.now();
    for (;;) {
        let __workbenchValue = __workbenchRead();
        if (typeof __workbenchValue === 'function') __workbenchValue = __workbenchValue(__workbench.arg);
        if (__workbenchValue) return __workbenchValue;
        if (__workbench.timeout && performance.now() - __workbenchStarted >= __workbench.timeout) throw new Error('%s');
        await new Promise(resolve => __workbench.polling === 'raf' ? requestAnimationFrame(resolve) : setTimeout(resolve, __workbench.polling));
    }
}"""
# A navigation ends the evaluation; Playwright's wait_for_function then tries again in the new document.
NAVIGATED = ('Execution context was destroyed', 'navigation', 'Cannot find context with specified id')


def default_timeout(target):
    """The timeout set with set_default_timeout on the page or its context, else Playwright's default."""
    frame = getattr(target, 'main_frame', target)
    try:
        return frame._impl_obj._timeout(None)
    except AttributeError:
        return DEFAULT_TIMEOUT


def wait_for_function(target, expression, *, arg=None, timeout=None, polling=None):
    """Page.wait_for_function and Frame.wait_for_function without eval inside the page."""
    timeout = default_timeout(target) if timeout is None else timeout
    deadline = time.monotonic() + timeout / 1000 if timeout else None
    source = WAIT % (expression, EXPIRED)
    while True:
        left = max(1, round((deadline - time.monotonic()) * 1000)) if deadline else 0
        try:
            return target.evaluate_handle(source, {'arg': arg, 'timeout': left, 'polling': polling or 'raf'})
        except Error as error:
            if EXPIRED in error.message:
                raise TimeoutError(
                    '%s.wait_for_function: Timeout %sms exceeded.' % (type(target).__name__, timeout)
                ) from None
            if not any(text in error.message for text in NAVIGATED) or (deadline and time.monotonic() >= deadline):
                raise


class PolicyWatch:
    """The policy violations of every page opened from ``browser`` once this is created."""

    def __init__(self, browser):
        self.violations = []
        self.browser = browser
        new_context = browser.new_context

        def watched_context(*args, **kwargs):
            context = new_context(*args, **kwargs)
            self.watch(context)
            return context

        # The checks open every page from a context of their own. Browser.new_page makes its context
        # without this method, so a page opened that way would not be watched.
        browser.new_context = watched_context
        Page.wait_for_function = Frame.wait_for_function = wait_for_function

    def watch(self, context):
        context.expose_binding(BINDING, lambda _source, detail: self.violations.append(detail))
        context.add_init_script(LISTENER)

    def check(self):
        assert not self.violations, 'Content-Security-Policy violations: %r' % (self.violations,)
