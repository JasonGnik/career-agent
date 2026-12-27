# Connect Gmail

Open **Settings → Gmail** or **Career interview → Model and search → Gmail**. Choose **Connect Gmail**, then approve read-only access on the sign-in page. Career Agent verifies the connection and updates Settings automatically. Keep Career Agent running to pick up recent confirmations, views, interview invitations and rejections in **Tracker**. The app checks a direct connection every two minutes and a Composio connection every hour. Use **Sync Gmail** to check immediately.

Tracker matches mail to a submitted job by company and role. If several jobs match, it leaves them alone. **Confirmed** and **Viewed** stay under **Applied**. An interview invitation moves the job to **Interview** and a rejection moves it to **Rejected**.

Under **Recruiter outreach**, expand a job to see who connected and when. Use **Copy draft** to take the message to LinkedIn. You send it yourself. Tracker matches an accepted invitation to a saved LinkedIn profile or a unique name and company. **Sync Gmail** checks up to 50 matching LinkedIn notifications from the past 90 days, even before your first submission.

Google grants permission to read the mailbox. Career Agent searches for application updates, accepted LinkedIn invitations, Greenhouse verification codes, and Workday activation links. The direct connection processes messages on the computer running Career Agent. The Tracker keeps status labels, receipt times, and message IDs. For connections it stores the saved profile URL and the notification time. Career Agent uses read-only Gmail calls.

## Verify an employer account

On desktop, approving a candidate account card lets Career Agent create an account or reuse the email and generated password saved for that employer. The app can save an employer draft. Keep the app open during verification.

When the employer requests a code or Workday activation link, Career Agent checks for a matching email. If Gmail is disconnected or the message is delayed, paste the code or link in **Application review** within five minutes. A Workday link must match the employer site.

For a CAPTCHA, choose **Show security check**, solve it in the open employer window and leave the window open. Filling resumes automatically.

The app encrypts credentials in `private/workday-accounts.json` under the current user's data directory. On macOS and Windows, Keychain or Credential Manager holds the vault key, Gmail tokens, Monid credentials and provider API keys. Opening a workspace moves legacy credentials into the system store and removes plaintext copies after readback. Older backups may still contain them. Keep the system credentials and local workspace together. A [desktop backup](portable.md#desktop-backup-and-erase) can carry Workday passwords to a new computer. Downloaded profiles exclude them. If you lose access to both the vault and its encrypted backup, reset your passwords with the employers.

Linux installations keep the key in `.secrets/candidate-accounts.key`. Anyone who can read both files can decrypt the vault.

## What ships in the installer

Treat the installed Google OAuth client as a **public client**. Anyone with the installer can extract its client ID and the value Google calls a client secret. Use only a Desktop app client for packaging. Never put a web server’s OAuth secret, a user token or a service account key in the installer.

Career Agent opens the system browser and checks the sign-in session on the loopback callback. PKCE ties the authorization code to a verifier generated for that attempt. Keep access tokens, refresh tokens and the verifier private. Exclude them from screenshots, logs and support reports.

## Setting up Google for a local install

If Settings asks for a Google setup file, select the Desktop OAuth JSON from your Google Cloud project. An installer or workspace administrator can provision that file at `google/client_secret.json` in the Career Agent data directory before setup. Users with a provisioned client can go straight to **Connect Gmail**. The client file stays outside the repository with owner-only permissions.

### Make Jason’s client available to other people

1. In Jason’s Google Cloud project, enable the Gmail API and use a **Desktop app** OAuth client. Test through the external browser on the same computer running Career Agent. Google supports a loopback redirect and PKCE for Desktop apps. This app requests `https://www.googleapis.com/auth/gmail.readonly`, which Google classifies as restricted. This scope lets Tracker search messages and read matches. [Desktop OAuth](https://developers.google.com/identity/protocols/oauth2/native-app), [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes).
2. For a pilot, set an **External** audience in **Testing** and add each tester's Google account. Google allows up to 100 listed test users. Gmail authorizations and refresh tokens expire after seven days in Testing. Some Workspace administrators require explicit approval for restricted apps. [Google app audience](https://support.google.com/cloud/answer/15549945).
3. For general availability, configure **External → In production** and complete Google’s brand and restricted-scope verification. Prepare an app homepage on a verified domain, a privacy policy linked from the homepage and consent screen, support and developer contact details, a scope justification, and a demo video showing consent and the use of Gmail in Tracker. Explain data storage, refresh tokens and removal of access. The unverified app warning and lifetime new-user cap can apply until verification. [Google verification requirements](https://support.google.com/cloud/answer/13464321), [Restricted-scope verification](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification).
4. In the review, document that direct local installs process Gmail data on the user's device. Google requires an annual independent security assessment when an app can access restricted data from or through a third-party server. A hosted backend that reads Gmail and a Composio-backed configuration both involve a third-party server. Keep the local-only configuration distinct, confirm the applicability with Google during review, and address the applicable data and credential security requirements before wider distribution. [Google restricted-scope verification](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification), [Workspace data policy](https://developers.google.com/workspace/workspace-api-user-data-developer-policy).

The optional Drive and Google Docs tools have their own consent path. The [local Google integration](google-integration.md) covers command-line setup for headless servers.

## Composio

When your workspace already has Composio configured, use **Connection options → Composio → Connect Gmail**. Approve only read-only Gmail access. Career Agent waits for Composio’s connection to become active and verifies the mailbox before activating it. Composio stores and refreshes the OAuth tokens. Gmail searches and full matching messages, including verification codes and links, pass through Composio and may be retained in execution logs. [Composio token custody](https://docs.composio.dev/docs/security/token-custody).

An administrator needs a dedicated Gmail OAuth 2.0 auth config with only `https://www.googleapis.com/auth/gmail.readonly` and a project key with Connected accounts read and write and Proxy execute access. Confirm that the managed OAuth app supports that scope. A customer-owned OAuth app uses Composio’s registered web callback and is subject to Google’s verification requirements. [Composio scopes](https://docs.composio.dev/docs/authentication/controlling-scopes), [Custom auth configs](https://docs.composio.dev/docs/auth-configuration/custom-auth-configs).

Set `COMPOSIO_API_KEY`, `COMPOSIO_GMAIL_AUTH_CONFIG_ID`, and a stable, distinct `COMPOSIO_USER_ID` for each workspace in the API and worker environment. Gmail calls may count toward the Composio project’s plan and billing. [Composio pricing](https://composio.dev/pricing/platform).

To switch connections, choose the other provider and finish signing in. To revoke access, remove the grant in your Google Account and, for Composio, remove the connected account there.
