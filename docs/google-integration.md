# Local Google integration

Implemented: `backend/src/career_agent/google_tools.py` and `scripts/google_connect.py`.
Direct Gmail, Drive and Docs APIs use a Desktop OAuth client. No Codex plugin tokens
or Waku credentials are reused. OAuth opens a browser only on explicit `connect`;
normal tool calls refresh tokens without opening a window. Tokens are atomically
written owner-only to ignored `.data/google/token.json`.

From `backend`:

```
uv run python ../scripts/google_connect.py connect
uv run python ../scripts/google_connect.py status
uv run python ../scripts/google_connect.py check
```

`check` reads Gmail profile and one accessible Drive file ID; it doesn't read messages
or create documents. OAuth requests `gmail.readonly` and `drive.file`. Files created
by this application can be edited/exported. No arbitrary existing documents, mailbox
writes, attachment downloads, or sending tools are exposed. Mail reads require a
sender/domain and timestamp. The tracking reader decodes plain text and classifies
untrusted subjects, bodies and snippets locally. Its result contains the message
ID, receipt time and one status label. Instructions, links and codes stay out of
the result. Mail cannot trigger clicks, visits, submissions or account changes.
Applying has no Gmail access. Verification is a user handoff.

`GoogleTools` accepts store/scope/run_id to write redacted tool metadata into traces.
`execute_google_tool` enforces writing and tracking tool ownership. PDF export
returns bytes to the workflow, not base64 tokens to the model. Document writes check
the Google revision and read back exact text. Defaults are Arial 11pt, 54pt margins;
visual PDF inspection remains required. Failed creation/edit can leave a draft Doc;
do not retry creation blindly. The created ID is recorded when a trace sink is supplied.

Integration boundary: callable tools and local sign-in are implemented. Drafting does
not call Google automatically. Scheduled inbox-to-tracker updates remain planned. No background inbox polling is
started. The production Connect Google UI is not implemented.

For a public service, use a Web OAuth client, server-side state/PKCE callback handling,
per-user encrypted refresh-token storage, account disconnect/revocation, and applicable
Google consent verification. Users sign in; they do not download client JSON files.
Desktop credentials in this prototype belong to the developer, not each end user.

Reference: https://developers.google.com/workspace/gmail/api/quickstart/python
Reference: https://developers.google.com/workspace/docs/api/auth
Reference: https://developers.google.com/workspace/docs/api/how-tos/batch
Reference: https://developers.google.com/workspace/drive/api/reference/rest/v3/files/export
