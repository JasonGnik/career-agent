"""Keep a private X server alive for one Workday browser."""
import os
import select
import signal
import subprocess
from contextlib import contextmanager


@contextmanager
def workday_display(live):
    if not live or os.getenv('CAREER_WORKDAY_XVFB') != '1':
        yield None
        return

    # xvfb-run allocates the display and cookie. Closing stdin releases both.
    command = ['xvfb-run', '-a', 'sh', '-c', 'echo "$DISPLAY $XAUTHORITY"; cat >/dev/null']
    error = 'Could not start the hidden Workday display. Install xvfb-run, Xvfb and xauth or unset CAREER_WORKDAY_XVFB.'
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
