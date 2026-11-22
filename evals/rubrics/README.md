# CA-12 document rubrics

In `rubric.v3`, **FIT** ranks jobs by the fraction of skill must-haves backed by active profile facts. It counts answered and missing logistics questions separately. **DOCUMENT** grades the writing. Only backed-up posting criteria add possible points. Both resumes and cover letters exclude logistics such as travel, work authorization and licenses. Calibration uses synthetic machine labels. Agreement with them makes no claim about hiring validity.

The resume and cover files define the fixed lines. The posting file defines templates for must-haves, preferences and literal terms. All use the JSON subset of YAML 1.2. The v1 and v2 files preserve earlier definitions.

Each item has a stable ID, a title, its allowed raw levels, the meaning of each level in ascending order, a weight, a positive and negative example, an evidence instruction, and a source. The method selects code or model grading. A model item marked `requires_facts` needs at least one valid qualification fact ID to earn points. Inspect the source quotes to assess whether the verdict follows from them.

Multiply the chosen level by the weight, then sum across the document. A must-have earns 0, 2 or 4 weighted points. Fixed items contribute up to 28 points for a resume and 22 for a letter. Each backed preference or key term adds one possible point. A backed requirement omitted by the writer still counts. With no backed posting items the fixed lines supply the entire denominator. An omitted document has no document score. A document with two invalid format responses is marked incomplete. Both attempts count toward grading spend.

Sources describe the behavior being measured. Weights and thresholds are design choices. Items without direct evidence carry weight 1 and the source `best-practice (unverified)`. Introduce a new version when changing definitions, scales, weights, posting extraction or measurement rules. The comparison checks a digest of the expanded item definitions as well as the posting text.

The synthetic set in `calibration/set.json` includes the source profile, preferred voice, two postings with frozen quoted criteria, and independently authored labels with a reason for every level. Private labels use the same format and declare the scoring version at the top level. The operator guide explains the labels, spending gates and outputs. [Rubric evaluations](../../docs/rubric-evals.md)
