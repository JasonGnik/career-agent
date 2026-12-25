# Generic ATS fixtures

Sanitized HTML captured from public application pages on 2026-12-25. Scripts, tokens, and employer tracking were removed. Step changes are local so the offline test never contacts the employer. No applicant data is stored here.

| Fixture | Public page observed | What the fixture keeps |
| --- | --- | --- |
| `bamboohr.html` | `https://exodus.bamboohr.com/careers/21` after Apply for This Job | First name, last name, email, phone, address, city, state, ZIP, country, resume, LinkedIn, Submit Application |
| `jobvite.html` | `https://jobs.jobvite.com/ipmcinc/job/oHX0AfwY/apply` | First name, last name, email, city, state, phone, NEXT, Send Application |
| `smartrecruiters.html` | CERN SmartRecruiters apply UI, which presented a captcha frame | Public apply labels and a review stop. The live captcha is a handoff, not bypassed |
| `workday.html` | Public Workday apply-manually pages use Save and Continue and end on Review | Those step labels. Account creation stays a handoff |
| `icims.html` | Public iCIMS apply starts at candidate sign-in | Sign-in handoff, then a Next/Submit application page |
| `taleo.html` | Public Taleo jobdetail pages lead to a candidate section | Save and Continue, then Submit |
| `oracle.html` | Public Oracle Candidate Experience apply URLs | Next, then Submit |
| `successfactors.html` | Public SuccessFactors career portals ask for an account | Continue, then Submit |
| `custom.html` | A custom career site with no dedicated adapter | Next, then Submit application |
