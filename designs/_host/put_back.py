"""For the host test scripts that change the Pi's pins: put them back also when the script is stopped.

systemd stops the boot check with SIGTERM, which without a handler ends a script before any `finally`. A line of the
Pi's header keeps its direction when a program lets go of it, so a pin left driven fights whatever the FPGA runs next.
"""

import signal


class Stopped(Exception):
    """SIGTERM or Ctrl-C arrived while the Pi's pins were changed."""


def then_put_back(body, put_back):
    """body(), then put_back(), also when SIGTERM (the check is being stopped) or Ctrl-C ends body: that is raised
    in it once, as Stopped, and put_back is not cut short by another."""
    stops = (signal.SIGTERM, signal.SIGINT)

    def ignore():
        for sig in stops:
            signal.signal(sig, signal.SIG_IGN)

    def stop(signum, frame):
        ignore()
        raise Stopped(f"signal {signum}")

    before = {sig: signal.signal(sig, stop) for sig in stops}
    try:
        try:
            return body()
        finally:
            ignore()
    finally:  # its own: a stop that lands before ignore() has ended the block above
        try:
            put_back()
        finally:
            for sig, handler in before.items():
                signal.signal(sig, handler)
