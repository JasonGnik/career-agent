"""Independent Oracle recruiting wizard controls and non-submitting requests."""

import os
import re
from urllib.parse import urlsplit

from playwright.sync_api import Error

CONTROL = r"""(
    /^https:\/\/[a-z0-9-]+\.fa\.[a-z0-9-]+\.oraclecloud\.com$/.test(location.origin)
    && /^\/hcmUI\/CandidateExperience\/[\w-]+\/sites\/(?:CX(?:_\d+)?|jobsearch)\/job\/\d+\/apply\/[\w-]+(?:\/\d+)?\/?$/.test(location.pathname)
    && !location.search && !location.hash && !/submit|review|final/i.test(location.pathname)
    && ((button.matches('button.apply-flow-pagination__button[aria-label="Next"]') && /^next$/i.test(text(button)))
        || (/\/apply\/email\/?$/.test(location.pathname) && button.matches('button.apply-flow-dialog__button--primary')
          && /^verify$/i.test(text(button)) && button.form?.querySelectorAll('input[id^="pin-code-"]').length === 6))
)"""

RESOURCES = {
    'recruitingCEVerificationTokens', 'recruitingCEUserTrackings', 'recruitingCESourceTrackings',
    'recruitingCECandidates', 'recruitingCECandidateAttachments', 'recruitingCECandidateProfiles',
    'recruitingCEJobApplications', 'recruitingCEJobApplicationDrafts', 'recruitingCECandidateApplications',
    'recruitingCEApplicationDrafts', 'recruitingCEJobRequisitions', 'recruitingCECandidateValidations',
}
FIELDS = {
    'Email', 'Mode', 'SiteNumber', 'RequisitionNumber', 'ShortCode', 'ChallengeFlag', 'Action',
    'CandidateNumber', 'CandidateId', 'SourceTrackingId', 'JobApplicationId', 'JobApplicationNumber',
    'DraftId', 'DraftFlag', 'SubmissionId', 'SubmitFlag', 'FileName', 'AttachmentId', 'FirstName',
    'LastName', 'Phone', 'Resume', 'Attachments', 'Address', 'Status', 'Data', 'Content',
}


def describe(request):
    """Record only static schema names. Never emit a URL, arbitrary key, value or message."""
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return {}
    try:
        target = urlsplit(request.url)
        if (target.scheme != 'https' or urlsplit(request.frame.url).netloc != target.netloc
                or not re.fullmatch(r'[a-z0-9-]+\.fa\.[a-z0-9-]+\.oraclecloud\.com', target.netloc)):
            return {}
        match = re.match(r'/hcmRestApi/resources/latest/([^/]+)', target.path)
        if not match:
            return {}
        data = request.post_data_json if '+json' in request.headers.get('content-type', '') else None
        return dict(oracle_resource=match[1] if match[1] in RESOURCES else 'other',
                    oracle_fields=sorted(FIELDS.intersection(data)) if isinstance(data, dict) else [])
    except (Error, ValueError, TypeError):
        return {}


def write(request, origin):
    posting = urlsplit(origin)
    route = re.fullmatch(
        r'/hcmUI/CandidateExperience/[\w-]+/sites/(CX(?:_\d+)?|jobsearch)/job/(\d+)/?', posting.path, re.ASCII)
    email = os.environ.get('READINESS_EMAIL')
    if (not email or not route or posting.scheme != 'https' or posting.query or posting.fragment
            or not re.fullmatch(r'[a-z0-9-]+\.fa\.[a-z0-9-]+\.oraclecloud\.com', posting.netloc)):
        return False
    host = 'https://' + posting.netloc
    if (request.method != 'POST' or request.is_navigation_request() or request.frame.parent_frame is not None
            or request.url != host + '/hcmRestApi/resources/latest/recruitingCEVerificationTokens'
            or request.frame.url.rstrip('/') != host + posting.path.rstrip('/') + '/apply/email'
            or request.headers.get('content-type', '').split(';')[0] != 'application/vnd.oracle.adf.resourceitem+json'):
        return False
    data = request.post_data_json
    if isinstance(data, dict) and set(data) == {'ShortCode', 'ChallengeFlag', 'Email'}:
        return bool(posting.netloc == 'eeho.fa.us2.oraclecloud.com' and data['Email'] == email
                    and isinstance(data['ChallengeFlag'], bool) and isinstance(data['ShortCode'], str)
                    and re.fullmatch(r'[0-9]{6}', data['ShortCode']))
    if not isinstance(data, dict) or set(data) != {'Mode', 'SiteNumber', 'RequisitionNumber', 'Email'}:
        return False
    site = route[1]
    if site == 'jobsearch':
        if posting.netloc != 'eeho.fa.us2.oraclecloud.com':
            return False
        site = 'CX_45001'
    return (data['Mode'] == 'JOB_APPLY' and data['RequisitionNumber'] == route[2]
            and data['SiteNumber'] == site and data['Email'] == email)
