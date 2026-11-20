"""Job- and notice-scoped user authorization for required privacy acknowledgements."""
import hashlib


def notice_hash(text):
    return hashlib.sha256(' '.join(text.split()).rstrip('* ').encode()).hexdigest()


def approved_privacy_answer(approval, job_id, url, notice):
    if not approval or approval.get('job_id') != job_id or approval.get('url') != url:
        return None
    if approval.get('notice_sha256') != notice_hash(notice):
        return None
    return approval.get('answer') or None
