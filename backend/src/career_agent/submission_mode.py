import os
import sys
from pathlib import Path

from .config import ROOT


APPROVAL_MARKER = 'approve-employer-submission'


def mac_switch_available():
    return (sys.platform == 'darwin' and 'CAREER_ALLOW_SUBMIT' not in os.environ
            and os.getenv('CAREER_CONFIG_ENV_ONLY') != '1')


def submit_enabled(root=None):
    if 'CAREER_ALLOW_SUBMIT' in os.environ:
        return os.environ['CAREER_ALLOW_SUBMIT'] == '1'
    if not mac_switch_available():
        return False
    root = root or Path(os.getenv('CAREER_DATA_DIR', ROOT / '.data'))
    marker = root / APPROVAL_MARKER
    return not marker.is_symlink() and marker.is_file()


def save_mac_switch(root, enabled):
    if not mac_switch_available():
        raise ValueError('This switch is available on a local Mac.')
    marker = root / APPROVAL_MARKER
    if enabled:
        try:
            fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            if not submit_enabled(root):
                raise ValueError('The local submission setting could not be saved.') from None
        else:
            os.close(fd)
    else:
        marker.unlink(missing_ok=True)
