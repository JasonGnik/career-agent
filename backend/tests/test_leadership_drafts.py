from test_review_drafts import draft, fact


def role(name, start, end, *bullets):
    return [fact(f'experience.{name}.{key}', value) for key, value in [
        ('start', start), ('end', end), *((f'bullet.{i}', text) for i, text in enumerate(bullets))]]


def test_team_management_uses_related_dates_and_responsibilities():
    question = ('Do you have 1+ years of experience managing, mentoring, or developing team members, '
                'with a track record of creating clarity and accountability?')
    other = role('a', 'Jan 2010', 'Dec 2019', 'Managed a software budget.')
    team = role('b', 'Jan 2020', 'Feb 2021', 'Directed the engineering team and assigned deadlines.')
    result = draft(question, 'tenure', rows=other + team, draft_unverified=True)
    assert result.value == 'Yes' and result.needs_review
    assert {r['id'] for r in result.evidence} == {r['id'] for r in team}
    assert draft(question, 'tenure', rows=other, draft_unverified=True).value != 'Yes'
    assert draft(question.replace('1+', '2+'), 'tenure', rows=team, draft_unverified=True).value == 'No'
    assert draft(question.replace('members', 'members in banking'), 'tenure',
                 rows=team, draft_unverified=True).value != 'Yes'


def test_ai_use_does_not_invent_frequency():
    q = 'Have you integrated AI tools into your daily workflows ?'
    from test_deck_written import profile
    from test_written_responses import answer

    result = answer(q, profile('Trained an AI agent to sort records.', 'Analyst'))
    assert 'sort records' in result and 'daily' not in result
    assert answer(q, profile('Maintained a project plan for the team.', 'Analyst')) is None
