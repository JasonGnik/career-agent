"""Keep a private X server alive for one Workday browser."""
import os
import select
import shutil
import signal
import subprocess
import sys
from contextlib import contextmanager


@contextmanager
def workday_display(live):
    setting = os.getenv('CAREER_WORKDAY_XVFB')
    automatic = (live and setting is None and sys.platform == 'linux'
                 and not (os.getenv('DISPLAY') or os.getenv('WAYLAND_DISPLAY'))
                 and all(shutil.which(tool) for tool in ('xvfb-run', 'Xvfb', 'xauth')))
    if not live or (setting != '1' and not automatic):
        yield None
        return

    # xvfb-run allocates the display and cookie. Closing stdin releases both.
    command = ['xvfb-run', '-a', 'sh', '-c', 'echo "$DISPLAY $XAUTHORITY"; cat >/dev/null']
    error = 'Could not start the hidden Workday display. Install xvfb-run, Xvfb and xauth or set CAREER_WORKDAY_XVFB=0.'
    try:
        server = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, start_new_session=True)
    except OSError:
        raise ValueError(error) from None
    try:
        if not select.select([server.stdout], [], [], 10)[0]:
            raise ValueError(error)
        display, _, authority = server.stdout.readline().strip().partition(' ')
        if not display.startswith(':') or not authority:
            raise ValueError(error)
        env = dict(os.environ, DISPLAY=display, XAUTHORITY=authority, XDG_SESSION_TYPE='x11')
        env.pop('WAYLAND_DISPLAY', None)
        yield env
    finally:
        try:
            server.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(server.pid, signal.SIGKILL)
            server.wait(timeout=5)
