# CA-12 document rubrics

The active edition is `rubric.v2`. The v1 files preserve the definitions used for the first live calibration. The resume and cover files define fixed items. The posting file defines three templates that expand against quoted criteria from one job description. All three files use the JSON subset of YAML 1.2 so the offline loader needs only the Python standard library.

Each item has a stable ID, a title, its allowed raw levels, the meaning of each level in ascending order, a weight, a positive and negative example, an evidence instruction, and a source. The method selects code or model grading. A model item marked `requires_facts` needs at least one valid qualification fact ID to earn points. Inspect the source quotes to assess whether the verdict follows from them.

Multiply the chosen level by the weight, then sum across the document. A must-have earns 0, 2 or 4 weighted points. Fixed items contribute up to 28 points for a resume and 22 for a letter. Each preferred criterion and each key term adds one point possible. Both document types receive the posting items. Missing evidence stays in the denominator. An omitted document has no document score. A document with two invalid format responses is marked incomplete. Both attempts count toward grading spend.

Sources describe the behavior being measured. Weights and thresholds are design choices. Items without direct evidence carry weight 1 and the source `best-practice (unverified)`. Introduce a new version when changing definitions, scales, weights, posting extraction or measurement rules. The comparison checks a digest of the expanded item definitions as well as the posting text.

The synthetic set in `calibration/set.json` includes the source profile, preferred voice, two postings with frozen quoted criteria, and independently authored labels with a reason for every level. Private labels use the same format and declare the scoring version at the top level. The operator guide explains the labels, spending gates and outputs. [Rubric evaluations](../../docs/rubric-evals.md)
