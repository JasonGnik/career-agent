# Finder labeling deck

Jason wanted a fast yes/no pass over a mixed batch of jobs, with each answer becoming an eval
label, and with no emails or applications started.

## How it works

* Open [http://127.0.0.1:3000/finder/label](http://127.0.0.1:3000/finder/label) (also **Label jobs**
  on the home page). The regular Finder swipe at `/finder` is unchanged: **Yes** there still saves
  a job for apply.
* This page is a separate label mode. **Yes** (Y) or **No** (N) records a label only. It does not
  change the job's Finder status and it does not queue or submit an application. No typing is
  required. An optional reason can be sent in the API, but the deck does not ask for one.
* The batch is the 95 jobs in `$CAREER_DATA_DIR/evals/label-set.csv` (or the same ids in
  `application.db`). They are shuffled once (seed 146) and the order is stored, so a refresh does
  not reshuffle mid-pass. Pre-filled yes labels in that CSV are imported and skipped in the queue.
* The card shows the employer facts (title, company, location, pay, posting link, a short
  description). It hides the Finder score, band, sub-scores, model summary, strengths, gaps and
  criteria checklist so the score cannot bias the label.

## Where labels go

* SQLite `records` rows with `kind=eval_label`, one per job, in the candidate scope.
* After every swipe the same rows are written to `$CAREER_DATA_DIR/evals/labels.csv`.

## Measuring agreement

```
python -m career_agent.finder eval
```

This reports precision of "Finder scored 60 or higher" against his **yes**, recall of his yeses
at that threshold, and every disagreement (Finder said good / he said no, or the reverse).

To reload the batch (for example after a new CSV):

```
python -m career_agent.finder label-load --csv $CAREER_DATA_DIR/evals/label-set.csv
```

## Opening it

From this machine, start the usual stack with `CAREER_DATA_DIR` pointed at the live data
directory, then open the label URL on port 3000. The API stays on port 8000 and is local-only.
