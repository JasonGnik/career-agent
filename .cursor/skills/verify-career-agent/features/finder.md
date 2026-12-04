# Finder

Finder saves search criteria and finds jobs for browsing or application preparation.

## Sub-features

- `criteria` edits roles, locations, workplace preferences, and sources.
- `browse` shows progress and opens one matching job at a time.
- `applications` sends the search results into application review.

## How to get to it (user POV)

- Choose **Finder** from home, application review, or the labeling screen to open `/finder`.
- Choose **Find jobs** from home or **Search criteria** from application review to open `/finder?view=applications`.
- On `/apply`, choose **Find with saved criteria** to run the saved application search.

## Driving it with Playwright

Preconditions

- For a real run, use a configured source, saved criteria, and a disposable workspace with search enabled. The test supplies search responses locally.

- **Edit criteria and search.** Run `npm run test:e2e -- tests/e2e/finder.spec.ts`. In Finder, fill a role and select a location. Choose **Find jobs**, observe progress, and wait for a posting or an explicit empty result. Reopen the criteria and confirm the saved selections.
- **Review results.** Press **Y** to save the first job. Press **S** on the next job and complete the skip prompt. The card advances each time and the view shows the run outcome when the deck is empty.
- **Find applications.** From home, open **Find jobs**, run the search, and choose **Open application review**. Confirm the browser opens `/apply`. Run `npm run test:e2e -- tests/e2e/apply-deck.spec.ts -g 'find with saved criteria'` to cover the direct search from the deck. The prepared cards become available after search finishes.

## Gotchas

- A disabled **Find jobs** button can mean the workspace has no enabled source. Check the explanation beside the button.
- Browse results and application preparation have different landing states. A successful browse run opens job cards. An application search opens the path to the application deck.
