# Local Google integration

Implemented: `backend/src/career_agent/google_tools.py` and `scripts/google_connect.py`.
Direct Gmail, Drive and Docs APIs use a Desktop OAuth client. No Codex plugin tokens
or Waku credentials are reused. OAuth opens a browser only on explicit `connect`;
normal tool calls refresh tokens without opening a window. On macOS and Windows, Career Agent saves tokens in Keychain or Credential Manager. Linux servers use an owner-only file at `$CAREER_DATA_DIR/google/token.json`.
Choose the Desktop OAuth client JSON in Settings → Gmail or place it at
`$CAREER_DATA_DIR/google/client_secret.json`.

From `backend`:

```
uv run python ../scripts/google_connect.py connect
uv run python ../scripts/google_connect.py status
uv run python ../scripts/google_connect.py check
```

For a headless server, run this with a new response file in a private directory:

```bash
uv run python ../scripts/google_connect.py connect --manual --response-file /path/to/private/google-response
```

Open the printed consent URL in your browser. After consenting, the browser will try
`127.0.0.1:8765` and may show a connection error. Copy the **entire address-bar URL**
into the response file on the server (write to a private temporary file and rename it
into place). Do not paste the redirect into logs or chat. The command checks the
loopback URL and OAuth state, exchanges the code with PKCE, and consumes the file.
The default wait is five minutes; use `--timeout` to change it.

`status` reports local Gmail authorization; `check` confirms it by reading the Gmail
profile. The workspace `/state` API includes `gmail_connected`. Connect requests only
`gmail.readonly` by default. Add `--with-drive` to also grant `drive.file` for the
letter tools. Files created by this application can be edited/exported. The tracking
reader returns only a message ID, receipt time and status label. No mailbox writes,
attachment downloads or sending tools are exposed.

During an approved application, the verification inbox checks for a recent Greenhouse
code from the expected sender and subject, or a Workday verification email with a
link on the exact tenant origin. Messages and verification values are not stored in
application history. Each Gmail check records its attempt, elapsed time, outcome
and message counts as a `verification_poll` run event.

Greenhouse keeps checking Gmail while the approved challenge is visible and
submission stays enabled. Close the challenge or disable submission to stop.
Other live fills that share the Chromium profile wait for that session to end.
Preparation can continue. Workday checks Gmail for five minutes, then allows
manual verification. `CAREER_SECURITY_CODE_FILE` enables the Greenhouse
file handoff. Set `CAREER_WORKDAY_LINK_FILE` to enable a twenty-minute Workday handoff;
for `workday-link.txt`, wait for `workday-link.waiting` before delivering the link.
Only the waiting marker contains the request time and tenant host. The reply file is
consumed after reading. In Workday draft-only mode, set `CAREER_WORKDAY_CREATE_HOSTS`
to a comma-separated list of exact tenant hosts to allow new accounts. Existing vault
accounts can still sign in with draft-only mode enabled.

`GoogleTools` accepts store/scope/run_id to write redacted tool metadata into traces.
`execute_google_tool` enforces writing and tracking tool ownership. PDF export
returns bytes to the workflow, not base64 tokens to the model. Document writes check
the Google revision and read back exact text. Defaults are Arial 11pt, 54pt margins;
visual PDF inspection remains required. Failed creation/edit can leave a draft Doc;
do not retry creation blindly. The created ID is recorded when a trace sink is supplied.

Integration boundary: callable tools and local sign-in are implemented. Drafting does
not call Google automatically. Scheduled inbox-to-tracker updates remain planned. No background inbox polling is
started. [Gmail setup in Settings](gmail.md) opens browser consent and detects success automatically.

For a public service, use a Web OAuth client, server-side state/PKCE callback handling,
per-user encrypted refresh-token storage, account disconnect/revocation, and applicable
Google consent verification. Users sign in; they do not download client JSON files.
Desktop credentials in this prototype belong to the developer, not each end user.

Reference: https://developers.google.com/workspace/gmail/api/quickstart/python
Reference: https://developers.google.com/workspace/docs/api/auth
Reference: https://developers.google.com/workspace/docs/api/how-tos/batch
Reference: https://developers.google.com/workspace/drive/api/reference/rest/v3/files/export
