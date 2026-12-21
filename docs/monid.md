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

Set `MONID_API_KEY` before starting the local app or connect in **Settings → Monid**. Turn on **Recruiter outreach** in **Review** or **Find jobs**. The switch applies to both pages. Without a key or connected workspace it stays off.

Choose **Yes** on a job. Open **Tracker → Recruiter outreach** and expand the job to see the best match, their LinkedIn profile, why they matched, a short draft and the lookup cost. Check the person and edit the text before choosing **Copy draft**. The original draft survives reloads. Edits stay on the page. Career Agent never sends messages.

By default, Career Agent requests one [free LinkedIn search](https://monid.ai/free-linkedin-scraper) per company per UTC day. It sends the company name and the title “Recruiter” to Monid and ranks up to ten people locally for each role. The draft can use your first name and a skill from your profile that appears in the posting. These stay local. If the results lack a plausible match at that employer, Tracker says so.

Hover over or focus the switch for the local search count. Monid allows 30 searches per workspace each day. Uncached searches wait until 00:00 UTC at the daily limit. Other tools using the same Monid account can exhaust the allowance earlier. Optional work email and shared background checks in Settings use extra free calls. Shared background may send a school or prior employer as a search keyword.

The worker allows only free `sft` tools and sets [the run cap](https://monid.ai/docs/api-reference/runs/start-an-endpoint-run.md) to zero. To replay the synthetic contract tests without a key, run `uv run --locked pytest tests/test_recruiter_lookup.py tests/test_monid_connection.py` from `backend`.
