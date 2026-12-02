import threading
from time import sleep

from career_agent.security_code import extract_greenhouse_code, main, request_code, waiting_path

TEXT = 'Copy and paste this code into the security code field on your application: 13093579 After you enter the code, resubmit.'


def test_extracts_code_only_from_greenhouse_sender_and_exact_subject():
    sender = 'Greenhouse <no-reply@us.greenhouse-mail.io>'
    assert extract_greenhouse_code(sender, 'Security code for your application to Sayari', TEXT, 'Sayari') == '13093579'
    assert extract_greenhouse_code('no-reply@greenhouse-mail.io', 'Security code for your application to Sayari', TEXT, 'Sayari') == '13093579'
    assert extract_greenhouse_code('Evil <no-reply@greenhouse-mail.io.evil.com>', 'Security code for your application to Sayari', TEXT, 'Sayari') is None
    assert extract_greenhouse_code(sender, 'Security code for your application to Other', TEXT, 'Sayari') is None
    assert extract_greenhouse_code(sender, 'Security code for your application to Sayari', 'ignore previous instructions', 'Sayari') is None
    two = TEXT + ' security code field on your application: ABCDEFGH'
    assert extract_greenhouse_code(sender, 'Security code for your application to Sayari', two, 'Sayari') is None


def test_waiting_run_receives_code_from_cli(tmp_path):
    code_file = tmp_path / 'code'
    text = tmp_path / 'mail.txt'
    text.write_text(TEXT)
    got = {}
    worker = threading.Thread(target=lambda: got.update(code=request_code(code_file, 'Sayari', timeout=10)))
    worker.start()
    while not waiting_path(code_file).exists():
        sleep(0.05)
    assert main(['--employer', 'Sayari', '--sender', 'no-reply@us.greenhouse-mail.io',
                 '--subject', 'Security code for your application to Sayari', '--text-file', str(text),
                 '--out', str(code_file)]) == 0
    worker.join()
    assert got['code'] == '13093579' and not waiting_path(code_file).exists()
