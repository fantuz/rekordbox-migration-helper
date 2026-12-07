"""Fail a browser check when a page breaks its Content-Security-Policy.

The app serves every page with a strict policy (app.py, ``CONTENT_SECURITY_POLICY``): only its
own script files run. A browser refuses whatever breaks it, such as an inline handler or a
script from another origin, and the page simply loses that feature. ``PolicyWatch`` records
each ``securitypolicyviolation`` event of every page that a browser's contexts open, so a
check can fail on the first one instead of passing over a silently broken control.
"""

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

    def watch(self, context):
        context.expose_binding(BINDING, lambda _source, detail: self.violations.append(detail))
        context.add_init_script(LISTENER)

    def check(self):
        assert not self.violations, 'Content-Security-Policy violations: %r' % (self.violations,)
