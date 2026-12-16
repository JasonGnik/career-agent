# Workday checks on December 15, 2026

Headless Chromium opened each public posting in a fresh context. The probe allowed only GET and HEAD through the Workday guard. It disconnected before entering an example.com email and a random password. A verified input matched its expected value after blur and passed browser validity checks. No credentials went to an employer.

| Public posting | Last screen | Required inputs verified |
| --- | --- | --- |
| [Salesforce JR369931](https://salesforce.wd12.myworkdayjobs.com/en-US/External_Career_Site/job/United-Kingdom---London/Business-Operations-Lead_JR369931) | Create Account, account checkbox untouched | Email, password, confirmation |
| [Shriners Children's JR103021](https://shrinerschildrens.wd12.myworkdayjobs.com/Shriners/job/Atlanta-GA/Recruiter---Generalist---Research-Institute_JR103021) | Create Account | Email, password, confirmation |
| [FactSet R33889](https://factset.wd108.myworkdayjobs.com/FactSetCareers/job/United-States-New-York-111-West-33rd-Street/Implementation-Specialist_R33889) | Create Account, account checkbox untouched | Email, password, confirmation |
| [Hargrove 2026-000702](https://hargroveepc.wd12.myworkdayjobs.com/en-US/Hargrove_Careers/job/Baltimore-MD/Sr-Project-Controls-Engineer_2026-000702) | Sign In with Email | Email, password |
| [Dataminr JR2117](https://dataminr.wd12.myworkdayjobs.com/Dataminr/job/VA---Hybrid/Customer-Success-Manager--US-DOD_JR2117) | Closed, posting details returned HTTP 404 | None |
| [NVIDIA JR2030549](https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/System-Software-Engineer_JR2030549) | Security challenge after Apply Manually | None |

The four authentication pages required registration or a valid account to continue. The probe stopped before either action. No public application fields or attachments were accessible. Challenges varied across visits. NVIDIA also returned HTTP 429 before the posting loaded on an earlier visit.

During discovery, nine more postings stopped before any fields appeared.

| Posting | Last screen or response |
| --- | --- |
| [Visa REF089009W](https://visa.wd5.myworkdayjobs.com/en-US/Visa/job/Software-Engineer_REF089009W) | Posting HTTP 429 |
| [Visa REF090196W](https://visa.wd5.myworkdayjobs.com/Visa/job/Software-Engineer--Agentic-Developer_REF090196W) | Posting HTTP 429 |
| [Barclays JR-0000123791](https://barclays.wd3.myworkdayjobs.com/External_Career_Site_Barclays/job/Chennai-DLF-IT-Park/Senior-Software-Engineer-Full-Stack-Developer_JR-0000123791) | Posting HTTP 429 |
| [Autodesk 26WD96707-1](https://autodesk.wd1.myworkdayjobs.com/en-US/Ext/job/Software-Engineer_26WD96707-1) | Posting HTTP 429 |
| [Intel JR0282062-1](https://intel.wd1.myworkdayjobs.com/en-US/External/job/Software-Application-Development-Engineer_JR0282062-1) | Posting HTTP 429 |
| [Salesforce JR347374](https://salesforce.wd12.myworkdayjobs.com/External_Career_Site/job/Texas---Dallas/Lead-Software-Engineer--Workday-Finance-Integrations_JR347374) | Details HTTP 403 |
| [Salesforce JR367849](https://salesforce.wd12.myworkdayjobs.com/External_Career_Site/job/India---Hyderabad/Contract-Sales-Operations-Associate-Analyst_JR367849) | Details HTTP 403 |
| [Salesforce JR366420](https://salesforce.wd12.myworkdayjobs.com/en-US/External_Career_Site/job/India---Hyderabad/Technical-Business-Analyst--Product---Pricing-Operations_JR366420) | Details HTTP 403 |
| [MiniMed R-802476](https://mdtkangaroo.wd108.myworkdayjobs.com/en-US/MiniMedCareers/job/Virtual-Florida-United-States-of-America/Logistics-Analyst_R-802476) | Closed or unavailable |

From `backend/`, run the probe with submission disabled. It prints one JSON result per posting.

```sh
timeout 120 uv run --locked python scripts/check_workday.py "$url"
```

## Local wizard

The synthetic Workday tenant exercised five pages and Review. Readback covered given name, email, PDF résumé, prior employment, referral source, veteran status, and disability status. The test checks the uploaded bytes against the source PDF and verifies all seven answers at Review. A separate test checks that a lone unrelated dropdown option stays unselected.

```sh
timeout 90 uv run --locked pytest -q 'tests/test_workday.py::test_workday_yes_saves_draft_and_stops_at_review[choices]' tests/test_workday.py::test_workday_never_guesses_a_single_unrelated_source
```
