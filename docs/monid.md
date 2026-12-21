# Connect Monid

Open **Settings → Monid**. When your installation offers **Sign in with Monid**, choose it and approve access in your browser. Choose a workspace if the account has more than one.

If you see **Connect with a code**, open Monid from Settings. On the Monid dashboard, choose **Create API key** and copy the value it shows once. Paste it into **Connection code** and choose **Connect Monid**. Career Agent verifies access by reading the free LinkedIn search endpoint's description. It stores the connection privately in your local data directory. A self-managed local installation can also set `MONID_API_KEY`.

## Enable sign-in for a local installation

Monid provisions OAuth clients for applications. Ask Monid for a native public client with PKCE and request the loopback callback for the web port you distribute. For example, an installation on port 3323 uses `http://127.0.0.1:3323/api/settings/monid/callback`. Set `MONID_OAUTH_CLIENT_ID` and `MONID_OAUTH_REDIRECT_URI` before starting Career Agent. The redirect URI must match the provider registration and the installation's web port. If Monid provisions a confidential client, keep `MONID_OAUTH_CLIENT_SECRET` on the backend.

The integration uses the application's authorization-code flow. Monid publishes a device endpoint in its OAuth metadata, but its application documentation requires provider provisioning. The documented hosted callback still requires a registered client and adds a code transfer. Monid's MCP connector has its own sign-in flow. Career Agent uses Monid's first-party OAuth tokens directly with the selected workspace.

- [Monid application OAuth](https://monid.ai/docs/integrations/oauth.md)
- [Monid native client and PKCE](https://docs.monid.ai/guide/quickstart-oauth.html)
- [Monid OAuth discovery](https://api.monid.ai/.well-known/oauth-authorization-server)
- [Monid dashboard code setup](https://monid.ai/docs/guide/quickstart-api.md)

## Draft recruiter outreach

Choose **Find recruiter** on a Review card or in Tracker. This checks one job without approving the application. To run the same check when you choose **Yes**, turn on **Auto recruiter outreach** in Review or Find jobs.

Career Agent checks the person's current employer against the posting's domain or LinkedIn company page. If the posting lacks a clear employer link, paste one from the posting. Career Agent withholds contacts and drafts when it cannot confirm a match.

Open **Tracker → Recruiter outreach** to see the result and lookup cost. Check **Why this person** and edit the message before choosing **Copy draft**. The original draft survives reloads. Edits stay on the page. Career Agent never sends messages.

Career Agent sends the company name and role to [Monid's free search](https://monid.ai/free-linkedin-scraper). It reuses results for the same company and query until midnight UTC. It checks shortlisted profiles and can request employer domains by LinkedIn profile URL. Employer checks can return a work email. Career Agent only saves verified addresses if you enable that option in Settings. Your first name and skills stay local when drafting.

Hover over or focus the switch to see the local search count. Career Agent limits each endpoint to 30 calls per day. Uncached calls wait until 00:00 UTC at the daily limit. Other tools using the same Monid account can exhaust the allowance earlier. Optional shared background checks may send a school or prior employer as a search keyword.

The worker allows only free `sft` tools and sets [the run cap](https://monid.ai/docs/api-reference/runs/start-an-endpoint-run.md) to zero. To replay the synthetic contract tests without a key, run `uv run --locked pytest tests/test_recruiter_lookup.py tests/test_monid_connection.py` from `backend`.
