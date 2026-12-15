# Career interview

Open **Start the interview** on the home page or visit `/interview`.

Run `npm run test:e2e -- tests/e2e/intake.spec.ts tests/e2e/interview.spec.ts` from `web/`. These tests use simulated APIs. The production walkthrough in `backend/scripts/provider_walkthrough.py` uses a simulated provider with real draft storage.

1. Check **Skip to manual** without a key. Upload a synthetic document through **Resume file**. Confirm that the filename appears.
2. With model access, check the opener, paste a résumé and answer one question at a time. Reload and resume. Check the cost after each round and answer any follow-ups.
3. In review, confirm that **Years of experience** is 2 and **Extra years** is 3 for a candidate who will accept postings asking for five years.
4. Edit an answer, reload, and check the saved value. Resolve required fields and conflicts. Verify that Finder has no new profile before confirmation.
5. Choose **Confirm profile & open Apply**. Verify `/apply` opens and the reviewed answers survive reload.
6. Check `/interview#automation` separately. Interview answers must never change submission policy.

Never use a real candidate or include provider credentials in traces.
