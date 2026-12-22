import sys

import pytest

from career_agent import submission_mode


@pytest.mark.parametrize('platform', ['darwin', 'win32', 'linux'])
def test_local_submission_requires_opt_in(tmp_path, monkeypatch, platform):
    monkeypatch.setattr(sys, 'platform', platform)
    monkeypatch.delenv('CAREER_ALLOW_SUBMIT', raising=False)
    monkeypatch.delenv('CAREER_CONFIG_ENV_ONLY', raising=False)
    marker = tmp_path / submission_mode.APPROVAL_MARKER
    assert not submission_mode.submit_enabled(tmp_path)
    submission_mode.save_local_switch(tmp_path, True)
    assert marker.is_file() and submission_mode.submit_enabled(tmp_path)
    with monkeypatch.context() as env:
        env.setenv('CAREER_CONFIG_ENV_ONLY', '1')
        assert not submission_mode.submit_enabled(tmp_path)
        with pytest.raises(ValueError):
            submission_mode.save_local_switch(tmp_path, False)
    submission_mode.save_local_switch(tmp_path, False)
    assert not marker.exists() and not submission_mode.submit_enabled(tmp_path)
