from career_agent.application_verification import matching_code


def test_verification_code_requires_sender_company_timestamp_and_unique_code():
    m={'id':'m','from':'Greenhouse <no-reply@us.greenhouse-mail.io>','subject':'Security code for your application to Phaidra','received_ms':'2000000','snippet':'Your security code is 12345678'}
    assert matching_code([m],'Phaidra',1900)==(2000000,'m','12345678')
    assert matching_code([m],'Other',1900) is None
    assert matching_code([m],'Phaidra',2100) is None
    assert matching_code([{**m,'from':'no-reply@evil.com'}],'Phaidra',1900) is None
    assert matching_code([{**m,'snippet':'12345678 or 87654321'}],'Phaidra',1900) is None
