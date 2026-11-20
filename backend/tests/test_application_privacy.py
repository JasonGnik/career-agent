from career_agent.application_privacy import notice_hash,approved_privacy_answer


def test_privacy_authorization_matches_exact_job_page_and_notice():
    notice='Personal data is processed for recruitment. *'
    a={'job_id':'j','url':'https://employer/jobs/1','notice_sha256':notice_hash(notice),'answer':'Acknowledge/Confirm'}
    assert approved_privacy_answer(a,'j',a['url'],'Personal data\nis processed for recruitment.*')=='Acknowledge/Confirm'
    assert approved_privacy_answer(a,'other',a['url'],notice) is None
    assert approved_privacy_answer(a,'j','https://employer/jobs/2',notice) is None
    assert approved_privacy_answer(a,'j',a['url'],notice+' Also marketing.') is None
    assert approved_privacy_answer(None,'j',a['url'],notice) is None
