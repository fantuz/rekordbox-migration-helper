"""Run the unit suite like `python -m unittest`, but print every thread's stack if it stops making progress.

Usage, from the repository root: `python packaging/run_unit_suite.py -v` (the same arguments as
`python -m unittest`; with no test names it discovers the whole suite). Under coverage:
`python -m coverage run packaging/run_unit_suite.py -v`.

A watchdog is re-armed whenever a test starts or stops. If one test, or the class and module fixtures
between two tests, runs longer than the limit, `faulthandler` writes the stack of every thread to
standard error and the process exits with status 1. It is armed once more when the run ends, so a
process that does not exit within the limit, such as one waiting for a thread a test left running, is
reported the same way. The limit is 120 seconds; set
LIBRARY_WORKBENCH_TEST_TIMEOUT to another number of seconds, or to 0 to turn the watchdog off.
Otherwise the output and exit status are those of `python -m unittest`.
"""

import faulthandler
import math
import os
from pathlib import Path
import sys
import unittest

TIMEOUT_VARIABLE = 'LIBRARY_WORKBENCH_TEST_TIMEOUT'
DEFAULT_TIMEOUT = 120.0


def watchdog_seconds(environ=os.environ):
    value = environ.get(TIMEOUT_VARIABLE, '').strip()
    if not value:
        return DEFAULT_TIMEOUT
    try:
        seconds = float(value)
    except ValueError:
        raise SystemExit(f'{TIMEOUT_VARIABLE} must be a number of seconds, not {value!r}') from None
    if not math.isfinite(seconds) or seconds < 0:
        raise SystemExit(f'{TIMEOUT_VARIABLE} must be zero or a positive number of seconds, not {value!r}')
    return seconds


class Watchdog:
    def __init__(self, seconds, stream=None):
        self.seconds = seconds
        # The original stream: a test that replaces sys.stderr must not redirect or break the dump.
        self.stream = stream or sys.__stderr__

    def arm(self):
        if self.seconds:
            # Replaces any earlier timer. The dump runs on faulthandler's own thread, without the GIL.
            # faulthandler cancels it only late in interpreter shutdown, after the wait for other threads.
            faulthandler.dump_traceback_later(self.seconds, exit=True, file=self.stream)


def runner_class(watchdog):
    class WatchdogResult(unittest.TextTestResult):
        def startTest(self, test):
            # The verbose line names the test before the timer starts, so a dump follows its name.
            super().startTest(test)
            watchdog.arm()

        def stopTest(self, test):
            super().stopTest(test)
            # Keep watching class and module fixtures between tests.
            watchdog.arm()

        def stopTestRun(self):
            # The last limit: the report, coverage's save and the interpreter's wait for non-daemon threads
            # must finish within it. A normal exit cancels it at once.
            watchdog.arm()
            super().stopTestRun()

    class WatchdogRunner(unittest.TextTestRunner):
        resultclass = WatchdogResult

    return WatchdogRunner


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    # Import tests from the working directory, as `python -m unittest` does, not from packaging/.
    here = str(Path(__file__).resolve().parent)
    if sys.path and sys.path[0] and Path(sys.path[0]).resolve() == Path(here):
        sys.path[0] = os.getcwd()
    watchdog = Watchdog(watchdog_seconds())
    # Discovery imports every test module; a hang there is reported too.
    watchdog.arm()
    try:
        unittest.main(module=None, argv=['python -m unittest', *argv], testRunner=runner_class(watchdog))
    finally:
        # Not disarmed: the exit itself is watched (see stopTestRun).
        watchdog.arm()


if __name__ == '__main__':
    main()
