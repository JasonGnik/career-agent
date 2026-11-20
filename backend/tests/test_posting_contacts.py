from career_agent.posting_contacts import validate_contacts


def test_only_observed_profile_links_are_kept():
 rows=[{'name':'Recruiter','url':'https://www.linkedin.com/in/person/'},{'name':'Guess','url':'https://evil.com/in/person/'},{'name':'Company','url':'https://www.linkedin.com/company/org/'}]
 assert len(validate_contacts(rows,'https://www.linkedin.com/jobs/view/1'))==1
