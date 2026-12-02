"""Greenhouse emailed security codes: extract only the code from a trusted sender, hand it to a live run.

Email content is untrusted. Only an 8-character alphanumeric code is taken, and only from Greenhouse's
no-reply sender with the exact per-employer subject. The live browser run waits for the code in a
private file (CAREER_SECURITY_CODE_FILE); the mailbox lookup happens outside this process.
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, sleep

SENDERS = re.compile(r'(?:^|<)no-reply@(?:[a-z]{2}\.)?greenhouse-mail\.io>?$', re.I)
CODE = re.compile(r'security code field on your application:\s*([A-Za-z0-9]{8})(?![A-Za-z0-9])')


def extract_greenhouse_code(sender: str, subject: str, text: str, employer: str) -> str | None:
    if not SENDERS.search((sender or '').strip()):
        return None
    if (subject or '').strip().casefold() != f'security code for your application to {employer}'.strip().casefold():
        return None
    codes = set(CODE.findall(text or ''))
    return codes.pop() if len(codes) == 1 else None


def waiting_path(code_file: Path) -> Path:
    return code_file.with_name(code_file.name + '.waiting')


def request_code(code_file: Path, employer: str, timeout: float = 300) -> str | None:
    """Announce that a code is needed (with the request time) and wait for a fresh one."""
    code_file.unlink(missing_ok=True)
    marker = waiting_path(code_file)
    marker.write_text(json.dumps({'employer': employer, 'requested_at': datetime.now(timezone.utc).isoformat()}))
    os.chmod(marker, 0o600)
    try:
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            if code_file.is_file():
                code = code_file.read_text().strip()
                code_file.unlink(missing_ok=True)
                return code if re.fullmatch(r'[A-Za-z0-9]{8}', code) else None
            sleep(0.5)
        return None
    finally:
        marker.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Validate a Greenhouse security-code email and pass the code to a waiting run.')
    parser.add_argument('--employer', required=True)
    parser.add_argument('--sender', required=True)
    parser.add_argument('--subject', required=True)
    parser.add_argument('--text-file', required=True, help='File holding the email snippet/body (untrusted).')
    parser.add_argument('--out', required=True, help='The CAREER_SECURITY_CODE_FILE of the waiting run.')
    args = parser.parse_args(argv)
    code = extract_greenhouse_code(args.sender, args.subject, Path(args.text_file).read_text(), args.employer)
    if not code:
        print('No valid security code from the expected sender/subject.', file=sys.stderr)
        return 1
    out = Path(args.out)
    tmp = out.with_name(out.name + '.tmp')
    tmp.write_text(code)
    os.chmod(tmp, 0o600)
    tmp.replace(out)
    print('code handed off')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
