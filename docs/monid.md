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

## Find recruiters for one job

Turn on **Find recruiter** on a Review card or in Tracker. Opening the contact list, saving a job, and approving an application leave lookup off. Turn the switch off to pause further calls and keep saved results.

Career Agent sends the company name and role to [Monid's free search](https://monid.ai/free-linkedin-scraper). If the recruiter search finds no suitable matches, it tries Talent Acquisition. Every matching recruiter and role-relevant manager appears as unconfirmed while checks run. If the job board provides only a company name, add the employer website or LinkedIn company page from the posting to check profiles. A matching name alone cannot confirm a person.

Career Agent compares current employer details with the posting's domain or LinkedIn company page. It removes conflicting matches. **Why this person** explains each result. Confirmed contacts can have a local draft. Edits stay on the page. Career Agent never sends messages.

Searches and profile checks reuse saved results until midnight UTC. Each endpoint has a separate limit of 30 calls per day. When a limit is reached, saved contacts stay visible and pending checks resume after midnight UTC. Other tools on the same Monid account can use up the allowance earlier.

Employer checks by profile URL can return a work email. Career Agent only saves verified addresses if you enable that option in Settings. Optional shared background checks may send a school or prior employer as a search keyword. Your first name and skills stay local.

The worker allows only free `sft` tools and sets [the run cap](https://monid.ai/docs/api-reference/runs/start-an-endpoint-run.md) to zero. To replay the synthetic contract tests without a key, run `uv run --locked pytest tests/test_recruiter_lookup.py tests/test_monid_connection.py` from `backend`.
