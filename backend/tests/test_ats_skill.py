from career_agent.ats_skill import KNOWN, load, propose


def test_each_non_adapter_ats_has_a_short_skill_file():
    for ats in KNOWN:
        skill = load(ats)
        assert skill['ats'] == ats
        assert skill['next']
        assert skill['upload']
        assert skill['review']
        assert 'password' not in skill['notes'].casefold() or ats in ('workday', 'custom')
        assert '@' not in skill['notes']


def test_unknown_ats_uses_the_custom_skill():
    assert load('rippling')['ats'] == 'custom'


def test_a_new_next_label_is_proposed_and_a_known_label_is_not():
    assert propose('workday', 'Next') is None
    proposal = propose('workday', 'Continue')
    assert proposal and 'next: Next, Save and Continue, Continue' in proposal
