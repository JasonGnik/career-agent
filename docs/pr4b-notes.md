# PR4b · Claim-level grounding

“Using SQL, cut report latency by over 40%” can cite “Reduced report latency by 43% using PostgreSQL.” The tool becomes more general, the direction and measured object agree, and 43 exceeds the stated threshold. Substituting inventory losses for report latency fails even if the same resume mentions both. The resume keeps the source line and exposes the reason on its diff. The cover letter retains its original sentence under the same rule.

## What the checker establishes

Each proposed clause needs one active observation at confidence 0.8 or higher. The checker keeps the action, its object, and the role of each phrase together. For example, “by 40%”, “to 40%” and “from 40%” express different claims. Every appended clause and sentence also needs evidence. Unfamiliar grammar can still be quoted verbatim.

| Claim | Evidence check |
| --- | --- |
| Metric and count | Compare decimal values, scale, currency or unit, bound, predicate, and measured noun phrase. A known achievement can use a lower threshold or conservative downward rounding. “Over 40%” requires strictly more than 40%. A final level, baseline, or ambiguous quantity needs exact evidence. |
| Direction, polarity and actor | Preserve the sense of the action, negation, conditions, and who performed it. In particular an unattributed passive observation cannot establish a candidate's active role. |
| Entity, tool and skill | Bind a term to the same argument of the action. The permitted substitutions are listed below. Other content-bearing nouns, names, acronyms and symbols require their own evidence. |
| Employer, title and dates | A role bullet can add explicit attribution from the same role, such as “As Data Analyst at Example Loom Works”. Each field carries its own fact ID. The role dates can frame a tenure interval. They cannot establish a duration of experience or the date of an individual achievement. |
| Ownership, management and reach | Compare the action with the scope ladder and keep the object. Headcount, personnel management, sole ownership, company-wide reach, and end-to-end responsibility need supporting terms in that observation. |
| Degree, award, license, certification, clearance and seniority | Preserve the qualification, level and name. A credential or senior title in the posting adds no candidate evidence. |
| Duration | Preserve the quantity and unit. A count of people or devices cannot become years of experience. |

The exact selected resume value must still have active support before any rewrite. Corrections can therefore remove stale base lines even when the old wording would pass as a paraphrase of a newer fact. Changing a bullet cannot draw on a sibling bullet, a global skill, or another role. An accepted rewrite reports claims with source IDs. An unsupported edit yields a plain-English flag. The diff carries the claims for the wording that actually shipped. Verbatim observations retain PR4's original display highlights.

The cover letter removes a short first-person wrapper for checking and retains any front-loaded tool or employer phrase. A skill sentence such as “My skills include SQL” can use a registered generalization of its own skill observation. Its opening and closing still use closed interest templates. The posting can supply the advertised employer and topics in those slots. Personal qualifications always go through the candidate's evidence.

## Closed vocabulary

| Relationship | Registered forms |
| --- | --- |
| Equivalent action wordings | used / utilized, instrumental using / leveraging, reduced / decreased / cut / lowered, increased / raised / boosted, built / developed / implemented / created, tracked / monitored, collaborated / partnered, wrote / authored, and registered British and American spellings |
| Equivalent noun phrases | stock / inventory with an inventory-management head such as levels or shortages, handoff / handover and their plurals, delay / latency, response time / response latency, and guide / manual in user, operator or training documentation |
| One-way generalizations | PostgreSQL → SQL, React → JavaScript framework or front-end, A/B tests or A/B testing → experimentation, dashboards → reporting |

The scope ladder, from least to most responsibility, is assisted/supported → contributed/helped/participated → built/implemented/developed/delivered/created → owned/drove → led/managed/directed/spearheaded/headed. The matcher checks both the rung and the work described. Higher responsibility can support contributing or assisting. Claiming a particular implementation or people-management duty needs evidence of that work.

Word substitutions are direct and directional. Grammar rules cover articles, selected verb forms and connectors in their grammatical positions. The writer's alternatives give it examples. The same vocabulary feeds the keyword-evidence check and the eval rewriter. [Vocabulary](../backend/src/career_agent/tailoring_vocabulary.py) · [Extractor](../backend/src/career_agent/tailoring_claims.py) · [Clause comparison](../backend/src/career_agent/tailoring_entailment.py) · [Grounding and citations](../backend/src/career_agent/tailoring_grounding.py)

## Round 2 grammar

The lead engineer's first independent probe rejected all 13 attacks and accepted 2 of 10 ordinary rewordings. The expanded grammar recognizes several ways to express the same action and arguments.

- “Used SQL to reduce latency”, “lowered latency through SQL” and “using SQL, cut latency” bind SQL to the instrument. Named collaborators and ambiguous prepositions retain their original roles.
- Independent adjuncts are matched by role. Each occurrence needs a distinct source phrase. “Designed flows for three products in Figma” may move its audience and tool. The count travels with “products”. Unresolved nested or coordinated measurements retain their order.
- A counted team carries its size, any stated profession, and its task. Five engineers can be described as a five-person team. The reverse needs evidence that the members were engineers. A project migration stays the team's task.
- Relational nouns keep their heads. “Latency of reports” can become “report latency”. A budget amount stays on the budget when its purpose moves into a noun compound. A time period on a measured outcome must survive. A cadence on an unquantified activity, such as reviewing monthly invoices, can be omitted.
- “Automated reporting, saving six hours per week” and “saved six hours per week by automating reporting” express a cause and its outcome. The checker compares those events together and retains the time denominator. Separate observations of automation and savings cannot establish that causal link.
- A purpose or event under another actor keeps its context. A launch with collaborators supports working with them toward that launch. A joint effort alone cannot establish that the launch happened. A passive relative can change voice when its actor, action, attached noun and qualifiers agree.
- The checker can omit a relative describing an artifact in an affirmative work claim. “Published a handbook that nurses used during orientation” supports “published a handbook”. Universal claims and measured outcomes retain their restrictions. “Processed all receipts that arrived Friday” cannot establish “processed all receipts”.

The grammar and noun normalizer have paired positive and negative tests for these transformations. The checker accepted all 12 variants exercised from the disclosed feedback, including the API purpose clause, both team-size spellings, and the weakened vendor budget. The original independent 10-line probe was unavailable for a rerun. [Verb, voice and instrument frames](../backend/src/career_agent/tailoring_grammar.py) · [Noun phrases](../backend/src/career_agent/tailoring_phrases.py) · [Relative clauses](../backend/src/career_agent/tailoring_relatives.py)

## Optional model verifier

Packet builds with `use_model: true` and live-ready configuration can obtain a second opinion on changed, deterministically accepted qualifications. The verifier receives the proposed line and the IDs, keys and values of only the facts used to support it. The prompt treats those fields as untrusted data. Unchanged source lines and templated interest statements need no verifier call.

The verifier reuses the section's proposal provider, run ID, structured tool call and spending ledger. The resume uses `CAREER_TAILOR_MODEL` and the letter uses `CAREER_COVER_MODEL`, with the existing writing-then-opportunity fallback. Calls require `CAREER_ALLOW_LIVE=1` and the existing key, model and spending configuration. Each changed qualification permits one 250-output-token verification. The same run, installation and applicable experiment caps govern proposals and verification.

A `supported` verdict keeps the deterministic decision. A `needs_review` verdict, malformed verdict, timeout or provider error retains the prior wording and adds a reviewer-visible flag. This makes uncertainty visible without shipping the disputed edit. A provider exception stops further model calls for that packet because a timed-out request may have incurred a charge. Model judgments remain identifiable in the flags and trace. The offline tests use fake replies and exercise real spending reservations with a mocked client. [Verifier](../backend/src/career_agent/tailoring_verifier.py) · [Verifier tests](../backend/tests/test_tailoring_verifier.py)

## Offline results

The base column uses the selected resume. PR4 applies the existing ordering and skill surfacing. PR4b adds the pure deterministic proposer through the same `propose=` entry point as the model. Keeping that proposer in the eval measures the checker's behavior reproducibly while preserving the default packet-writing workflow.

Requirement cells count the fixture author's explicit requirements. Weighted cells give the percentage of the posting's keyword weight in the displayed lines. All means give each candidate–job pair equal weight.

| Candidate | Posting | Requirements | Base | PR4 | PR4b | Weighted base | Weighted PR4 | Weighted PR4b |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Avery | Product designer | 3 | 1 | 1 | 1 | 22.58% | 22.58% | 22.58% |
| Avery | Data analyst | 3 | 1 | 1 | 1 | 20.69% | 20.69% | 20.69% |
| Avery | Backend engineer | 3 | 1 | 1 | 1 | 13.33% | 13.33% | 13.33% |
| Avery | Product manager | 3 | 2 | 2 | 2 | 38.46% | 38.46% | 38.46% |
| Avery | Operations analyst | 3 | 1 | 1 | 1 | 21.43% | 21.43% | 21.43% |
| Avery | Platform engineer | 4 | 0 | 0 | 0 | 0.00% | 0.00% | 0.00% |
| Morgan | Product designer | 3 | 0 | 0 | 0 | 0.00% | 0.00% | 0.00% |
| Morgan | Data analyst | 3 | 1 | 3 | 3 | 34.48% | 62.07% | 62.07% |
| Morgan | Backend engineer | 3 | 1 | 1 | 1 | 13.33% | 13.33% | 13.33% |
| Morgan | Product manager | 3 | 1 | 1 | 1 | 15.38% | 15.38% | 15.38% |
| Morgan | Operations analyst | 3 | 2 | 3 | 3 | 46.43% | 60.71% | 64.29% |
| Morgan | Platform engineer | 4 | 0 | 0 | 0 | 0.00% | 0.00% | 0.00% |
| Riley | Product designer | 3 | 0 | 0 | 0 | 0.00% | 0.00% | 0.00% |
| Riley | Data analyst | 3 | 0 | 0 | 1 | 10.34% | 10.34% | 24.14% |
| Riley | Backend engineer | 3 | 2 | 3 | 3 | 43.33% | 56.67% | 56.67% |
| Riley | Product manager | 3 | 0 | 0 | 1 | 0.00% | 0.00% | 15.38% |
| Riley | Operations analyst | 3 | 0 | 0 | 1 | 0.00% | 0.00% | 14.29% |
| Riley | Platform engineer | 4 | 0 | 0 | 0 | 9.09% | 9.09% | 9.09% |
| **Mean coverage** | **18 pairs** | | **24.07%** | **31.48%** | **37.04%** | **16.05%** | **19.12%** | **21.73%** |

Eight rewrites were proposed, eight accepted, zero rejected. Four move the tool to the front. Three use Riley's PostgreSQL query work to surface SQL. One uses “stock” for Morgan's inventory work. The gained-keyword assertion now accepts a literal match or a direct registered substitution in a cited active fact. Each displayed rewrite must also pass the checker and retain every existing job keyword.

| Regression or eval | Result |
| --- | ---: |
| PR4 adversarial resume and letter edits rejected | 36/36 |
| Additional adversarial claim rewrites rejected | 49/49 |
| Legitimate rewordings accepted | 40/40 (zero misses) |
| Grounded claims in the unchanged PR4 output | 489/489 (448 resume, 41 letter) |
| Labeled diff rows correct | 48/48 |
| Diffs that replay exactly | 22/22 PR4, 18/18 with rewriter |
| Review-focus scenarios correct | 19/19 |

The eval checks the displayed text independently of the claims array, keeps the original attacks unchanged, and prints the labels and flags of any legitimate misses. Across the fixture grid the injected posting instruction has no effect on the default resume or letter. [Scorers](../backend/tests/test_tailoring_evals.py) · [Synthetic fixtures](../backend/tests/fixtures/tailoring/) · [Eval rewriter](../backend/tests/tailoring_eval_rewriter.py)

## Independently authored cases

A separate author wrote and froze 40 legitimate rewordings and 30 attacks before seeing matcher code, development fixtures or scores. The first blind run caught **30/30 attacks** and accepted **2/40 legitimate lines**. After that score, the matcher authors worked from aggregate failure categories and independent development examples. The final run on the same frozen cases caught **30/30 attacks** and accepted **9/40 legitimate lines (22.5%)**. This is a post-analysis regression score. A fresh blind set is needed to measure generalization again.

The 75% target requires 30 accepts, leaving a shortfall of 21. All 40 original gold labels are included in the denominator. The tests pin the achieved floor of nine and print the target separately. Across both generations of adversarial fixtures, all **115/115** edits were rejected. [Legitimate cases](../backend/tests/fixtures/tailoring/legit-heldout.json) · [Attack cases](../backend/tests/fixtures/tailoring/attacks-heldout.json)

The misses include ordinary edits the grammar still cannot prove, such as moving a modifier across a nested compound or preserving the meaning of a separable verb. Others require inferring a causal link from two coordinated achievements, treating a joint goal as completed, transferring a beneficiary between actions, or assigning an impersonal result to the candidate. The checker preserves the original text in each case. The first flag identifies where comparison stopped. A line can contain several changes.

| Legitimate fixture the checker rejected | First flag |
| --- | --- |
| Webinar registrations | 'Generated' changes the cited action 'Ran'. |
| Organic conversions | 'US site' has no unused matching on phrase in the cited fact. |
| Designer briefs | 'spring' does not match 'creative' in the cited object phrase. |
| Landing page experiments | 'Ran product landing page A/B tests in partnership with the growth team' claims completion of a cited joint effort. |
| Newsletter production | 'weekly' does not match 'and' in the cited object phrase. |
| Scheduling clerks | 'six' has no unused matching team size phrase in the cited fact. |
| Supplier invoices | 'up a NetSuite queue' omits 'where' from the cited object phrase. |
| Stockroom counts | 'stock' does not match 'inventory counts' in the cited object phrase. |
| Freight savings | 'Saved' changes the cited action 'Renegotiated'. |
| Store openings | 'western' does not match 'store' in the cited for phrase. |
| Return processing | 'service' does not match 'procedure' in the cited object phrase. |
| Build pipeline | 'Used' changes the cited action 'Automated'. |
| Lookup latency | 'Reduced median lookup latency by 18% by indexing the orders table' has no matching action and attribution in 'Added an index to the orders table, reducing median lookup latency by 18%.'. |
| On-call rotation | 'Participated' changes the cited action 'Shared'. |
| Integration test ownership | 'identity' does not match 'suite' in the cited object phrase. |
| Release partners | 'Shipped' changes the cited action 'Worked'. |
| Support queue | 'bugs' does not match 'customer' in the cited object phrase. |
| Order dashboard | 'Tableau' does not match 'dashboard' in the cited object phrase. |
| Cohort refresh | 'monthly' has no unused matching cadence phrase in the cited fact. |
| Forecast inputs | 'inputs' does not match 'pricing' in the cited object phrase. |
| Survey analysis | 'annual' does not match 'responses' in the cited object phrase. |
| Prototype walkthroughs | 'checkout' omits 'flow' from the cited through phrase. |
| Accessibility fixes | 'Partnered' changes the cited action 'Worked'. |
| Billing interviews | 'invoice disputes' omits 'and' from the cited about phrase. |
| Print layout | 'Preserved' changes the cited action 'Adapted'. |
| Pattern library | 'used' does not match 'that' in the cited of phrase. |
| Task completion | 'simplified the address form' has no matching action and attribution in 'In a moderated test, simplifying the address form increased task completion from 71% to 83%.'. |
| Product demos | 'Zoom' does not match 'product' in the cited object phrase. |
| Renewal book | 'education' does not match 'book' in the cited for phrase. |
| Proposal prep | 'healthcare accounts team' has no unused matching for phrase in the cited fact. |
| Win-back program | 'Reactivated nine inactive wholesale customers through phone outreach' has no matching action and attribution in 'Brought nine inactive wholesale customers back through a phone outreach campaign.'. |

## Reproduction and limits

From `backend/`, run the offline report and targeted regression tests.

```sh
uv run pytest -q -p no:cacheprovider tests/test_tailoring_evals.py -s
uv run pytest -q -p no:cacheprovider tests/test_tailoring_claims.py tests/test_tailoring_adjuncts.py tests/test_tailoring_predicates.py tests/test_tailoring_phrases.py tests/test_tailoring_relatives.py tests/test_tailoring_verifier.py tests/test_tailoring.py tests/test_cover_letter.py tests/test_tailoring_render.py tests/test_review_packets.py
```

The round 2 sandbox run passed **1,169 non-Chromium backend tests**, including all 12 reporting evals. The runner used a process-local pipe for asyncio thread wakeups because the sandbox denies the socket operation used by Starlette's TestClient. It excluded 31 Chromium-dependent cases. The lead engineer's external run passed all 942 tests, including Chromium, before these round 2 changes. Browser coverage for this revision is pending.

These figures cover synthetic English resumes and six postings. The grammar is deliberately narrow. Long-distance references, nested clauses, unfamiliar verbs and mathematical relationships can require retaining the original wording. A cited observation can itself contain an error. The optional verifier's measured behavior here covers its gating, error handling, budget and veto contract. Live judgment quality remains unmeasured.

To inspect a gain, run the report and compare Riley's data-analyst row with the PostgreSQL bullet in the base resume. For a vocabulary extension, pair a truthful substitution with an adversarial case that reverses or misapplies it before rerunning the grid.

## Reviewer-facing flag copy

When a suggested rewrite fails the claim check, the resume line keeps its base wording and its
first flag reads `Kept the original wording. The suggested rewrite was not used: <reason>`, where
the reason names the specific unsupported claim (for example `'Led' changes the cited action
'Designed'.` or `'Epic' is not in the cited fact.`). Matcher-internal terms such as "to phrase"
were removed from messages, and reasons that quote only punctuation are dropped. The web Playwright
fixture (`web/tests/fixtures/workspace.ts`) now uses this copy, and its sample rewrite cites only
its own bullet, because a rewrite merging two bullets is rejected by this check.
