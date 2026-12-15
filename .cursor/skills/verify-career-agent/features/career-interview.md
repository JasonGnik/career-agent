# Career interview

Open **Start the interview** on the home page or visit `/interview`.

Run `npm run test:e2e -- tests/e2e/intake.spec.ts tests/e2e/interview.spec.ts` from `web/`. These tests use a synthetic microphone and simulated APIs. The production walkthrough in `backend/scripts/provider_walkthrough.py` uses a simulated provider with real draft storage.

1. Check the **Voice model** selection and the missing-key message. Upload a synthetic document through **Resume file**. Confirm that the filename appears.
2. Choose **Start call**. Check the incoming caption and saved detail count. Mute, unmute, pause, reload and resume.
3. Choose **End & review**. Confirm that **Years of experience** is 2 and **Extra years** is 3 for a candidate who will accept postings asking for five years.
4. Edit an answer, reload, and check the saved value. Resolve required fields and conflicts. Verify that Finder has no new profile before confirmation.
5. Choose **Confirm profile & open Apply**. Verify `/apply` opens and the reviewed answers survive reload.
6. Check `/interview#automation` separately. Call answers must never change submission policy.

Never record a real candidate or include provider credentials in traces.
