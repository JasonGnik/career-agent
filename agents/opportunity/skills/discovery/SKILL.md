---
name: discovery
description: Interpret job-source evidence, posting availability, and search filters during opportunity discovery.
---
# Job discovery

Search returns a batch of leads. Read the promising postings in a batch. Continue toward the requested job count until it is met or a harness endpoint is reached; neither the number of requested jobs nor the number of titles
imposes a search count. Use the user's intent to judge relevance.

- For LinkedIn, an issued cursor retrieves another batch from the same observed
  search. Native filters are requested, not guaranteed; inspect posting evidence.
  Its single browser worker brings the dedicated tab forward before card/pagination
  clicks so normal rendering and actionability checks can finish.
- A tool/read/schema failure is not evidence that a role is unsuitable. Repair
  unsupported output or leave the job pending; do not invent an exclusion.
- A search excerpt is a lead, not a verified vacancy. The page reader reports
  closed, unreadable, or page_checked; page_checked does not certify availability.
- Use the main job only, not suggested jobs or people-also-viewed sections.
- If a description identifies a different employer than its header, report
  `source_identity_conflict` with an exact body quote; it stays blocked for review.
  Merely mentioning another company's products, customers or vendors is not a conflict.
- Preserve employer dates, currencies, and pay periods. Index dates aren't posting dates.
- Only conflicts with Must have requirements exclude jobs. Other preferences guide ordering. Unknown-policy applies to missing required evidence.
- Explicit seniority labels in compensation bands count as level evidence; pay
  amounts and required years alone do not. A band that includes the selected level
  is not a seniority conflict merely because other levels are also listed.
- An unnamed hiring employer or contradictory work-location statements require
  review before company research or writing; a listing intermediary is not
  automatically the employer, and occasional onsite visits are not an onsite role.
- Selected workplace types are preferences unless marked Must have. Remote roles may still restrict hiring geography.
- Include missing evidence as flagged unknowns when configured. Entry/associate is not a zero-experience rule.
- Return compact search-match reasons and exact posting quotes, not resume narratives. Matches accumulate across submissions.

For indexed web search details, load the `web-search` reference only when useful.
