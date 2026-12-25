from test_deck_written import profile
from test_written_responses import answer


def test_name_the_product_and_distinguish_plans_from_observed_results():
    candidate = profile('Built dashboards to track tickets.', 'Developer')
    prompt = 'Pick one of our products. What would you change?'
    posting = 'You will own our Maps API and help improve the research platform.'
    assert 'Maps API' in answer(prompt, candidate, description=posting)
    candidate = profile('Trained an AI agent to group support requests.', 'Developer')
    prompt = 'Describe a project where you owned the data and evals for an AI system.'
    assert 'I don’t have a case' in answer(prompt, candidate)
    prompt = 'Have you built an agentic system? Describe how it decided when to act.'
    assert 'first-hand example' in answer(prompt, candidate)
    prompt = 'Tell us what you find compelling about the concept of civic imagination.'
    assert 'civic imagination' in answer(prompt, candidate)
