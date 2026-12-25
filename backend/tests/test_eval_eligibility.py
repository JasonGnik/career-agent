def test_eligibility_eval_known_controls():
    from pathlib import Path
    from runpy import run_path

    script = Path(__file__).parents[1] / 'scripts' / 'eval_eligibility.py'
    assert run_path(str(script))['main']([]) == 0
