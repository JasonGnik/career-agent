# Career Agent setup

These Tavily development skills belong only in this repository’s `.agents/skills/`.
Do not install user-wide skills or a global Tavily MCP server.

The application already calls Tavily through
`backend/src/career_agent/tavily_search.py`. Its key is loaded from the ignored
project-root `.env` as `TAVILY_API_KEY=your-key`. Never print or copy the real key.
The application and a developer CLI session are separate integrations.

For routine development, use the existing adapters and offline tests. If the
user requests an authorized live CLI check, run it from this checkout using
the existing CLI and consult `tvly <command> --help` as needed.
If authentication or installation is missing, report the missing setup; do not
run `tvly init`, which can install global skills and trigger a live test search.
Do not create global credentials or configure Tavily for another workspace.

A failed authentication or uncertain-charge request should be reported, not
automatically retried through a different credential or tool.
