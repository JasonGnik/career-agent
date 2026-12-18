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

## Find recruiters for saved jobs

Connect Monid and turn on **Find recruiters for jobs I say Yes to**. Career Agent looks up jobs you accept in Review or save in Finder. It runs in the background and supports up to 30 jobs per UTC day. Extra calls for a weak match or shared background can use the free search or profile limit sooner. A queued lookup resumes when the limit refreshes.

Open the job's **Recruiter contacts** in Review or Tracker. Each match shows the available LinkedIn profile, confidence, and evidence. A role match means the contact is a plausible person for the job. Work emails appear when Monid marks them verified. **Show people with shared background** adds people who share a school or former employer. Choose **Draft outreach** to edit a message for a match, then **Copy draft**. Edits last until you leave or reload the page. Career Agent never sends the message.
