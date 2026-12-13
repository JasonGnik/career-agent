# Connect Gmail

Gmail is optional. Both connection methods let Career Agent find Greenhouse verification codes, check Workday activation links, and match application outcomes and recruiter replies to submissions. The app searches messages, reads matches and classifies them locally. Google grants read access to the mailbox, including messages outside those searches.

## Direct OAuth

Choose **Direct OAuth** to keep mail off Composio's servers.

1. In Google Cloud, enable the Gmail API and create a Desktop OAuth client. Add your account as a test user if your app is in testing.
2. Download the client JSON to `google/client_secret.json` under your Career Agent data directory.
3. Open **Settings** or **Career interview → Model and search**. Under **Gmail**, choose **Direct OAuth**, then **Connect Gmail**.
4. Follow **Continue to Google** on the machine running the backend. Accept read-only access, return to Career Agent and choose **Check connection**.

The local token stays in `google/token.json`. If you already connected directly, keep using it as before. The optional Google Docs and Drive tools still use direct OAuth.

## Composio

Composio stores OAuth tokens and handles refresh. Gmail queries and full matching messages, including verification codes and links, pass through Composio. Execution logs can retain them for up to one year. [Review token custody and retention](https://docs.composio.dev/docs/security/token-custody) before connecting.

### Set up the backend once

1. In a [Composio Platform](https://dashboard.composio.dev/) project in the default region, open **Auth Configs → Create Auth Config**. Choose Gmail, OAuth 2.0 and Composio-managed authentication. Create a dedicated config. Replace the broad default scopes with only `https://www.googleapis.com/auth/gmail.readonly`. Copy the auth config ID.
2. [Confirm managed scope support](https://docs.composio.dev/docs/authentication/controlling-scopes) with Composio before rollout. Google can block unapproved scope combinations. If the managed app cannot request this scope, use **Direct OAuth** or [supply your own verified OAuth app](https://docs.composio.dev/toolkits/gmail) in the Composio config.
3. Create a project API key with Connected accounts write and Proxy execute (Legacy) write permissions. Choose a stable, distinct user ID per workspace. Export these variables to both the API and worker. For the local launcher, use the same shell before starting the stack.

```sh
export COMPOSIO_API_KEY='your-project-key'
export COMPOSIO_GMAIL_AUTH_CONFIG_ID='ac_your-config-id'
export COMPOSIO_USER_ID='your-stable-workspace-id'
python3 scripts/dev.py
```

The [Hobby plan](https://composio.dev/pricing/platform) caps proxy requests at 1,000 per month. Each profile check, message search, and message fetch consumes a request. Composio charges are separate from Career Agent's model budgets.

### Connect your account

1. Open **Settings** or **Career interview → Model and search**. Under **Gmail**, choose **Composio**, then **Connect Gmail**.
2. Follow **Continue to Composio**. Sign in with Google. Check that the consent screen requests read-only Gmail access. Cancel if it asks to send, edit, or delete mail.
3. Return to Career Agent and choose **Check connection**. A successful mailbox check activates the account for the API and worker. The local `google/gmail.json` stores the provider and account identifiers. It contains no API key or Google tokens.

To switch back, select **Direct OAuth** and check the connection. Connect first if you have no direct token. Switching providers leaves the previous grant intact. Revoke unwanted access in Google and remove the connected account in Composio. If you change auth scopes, reconnect with the new config.
