"""Greenhouse emailed security codes: extract only the code from a trusted sender, hand it to a live run.

Email content is untrusted. Only an 8-character alphanumeric code is taken, and only from Greenhouse's
no-reply sender with the exact per-employer subject.
"""
import argparse
import os
import re
import sys
from datetime import datetime, timezone
from email.utils import parseaddr
from pathlib import Path
from time import monotonic, sleep

from .private_handoff import waiting_file

SENDERS = re.compile(r'no-reply@(?:[a-z0-9-]+\.)*greenhouse-mail\.io', re.I)
CODE = re.compile(r'security code field on your application:\s*([A-Za-z0-9]{8})(?![A-Za-z0-9])', re.I | re.ASCII)


def extract_greenhouse_code(sender: str, subject: str, text: str, employer: str) -> str | None:
    if not SENDERS.fullmatch(parseaddr(sender or '')[1]):
        return None
    expected = f'security code for your application to {employer}'
    if ' '.join((subject or '').split()).casefold() != ' '.join(expected.split()).casefold():
        return None
    codes = set(CODE.findall(' '.join((text or '').split())))
    return codes.pop() if len(codes) == 1 else None


def waiting_path(code_file: Path) -> Path:
    return code_file.with_name(code_file.name + '.waiting')


def request_code(code_file: Path, employer: str, timeout: float = 300) -> str | None:
    """Announce that a code is needed (with the request time) and wait for a fresh one."""
    with waiting_file(code_file, waiting_path(code_file), {
            'employer': employer, 'requested_at': datetime.now(timezone.utc).isoformat()}) as read:
        if read is None:
            return None
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            if code := read(lambda v: v if re.fullmatch(r'[A-Za-z0-9]{8}', v) else None):
                return code
            sleep(0.5)
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(description='Validate a Greenhouse security-code email and pass the code to a waiting run.')
    parser.add_argument('--employer', required=True)
    parser.add_argument('--sender', required=True)
    parser.add_argument('--subject', required=True)
    parser.add_argument('--text-file', required=True, help='File holding the email snippet/body (untrusted).')
    parser.add_argument('--out', required=True, help='The CAREER_SECURITY_CODE_FILE of the waiting run.')
    args = parser.parse_args(argv)
    code = extract_greenhouse_code(args.sender, args.subject, Path(args.text_file).read_text(encoding='utf-8'), args.employer)
    if not code:
        print('No valid security code from the expected sender/subject.', file=sys.stderr)
        return 1
    out = Path(args.out)
    tmp = out.with_name(out.name + '.tmp')
    tmp.write_text(code, encoding='utf-8')
    os.chmod(tmp, 0o600)
    tmp.replace(out)
    print('code handed off')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
