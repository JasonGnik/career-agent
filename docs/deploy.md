# Hosted pilot

Use a dedicated Supabase project and a single Render instance. Give both Render and Vercel access to the repository. Use stable HTTPS origins without paths or trailing slashes. The values are in [the environment template](../deploy/.env.example). Keep credentials out of git, chat and build logs.

1. In Supabase enable email/password sign-up and email confirmation. Set Site URL to the production Vercel origin. Configure SMTP for invitations outside the project team (sender address, host, port, username and password). Set a minimum password length of 12. Apply [the migration](../supabase/migrations/202612140001_profiles.sql) once in SQL Editor. Confirm both tables have RLS, the bucket is private, upload limits allow 50 MB and there are no other policies granting access. Take the project URL and **publishable** key from project settings. Never give the app an administrator or service-role key.
2. Reserve the web domain in Vercel. Create the Render web service from [render.yaml](../render.yaml). Use the assigned Render origin for CAREER_PUBLIC_API, the Vercel origin for CAREER_WEB_ORIGIN and the Supabase values for SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY. If using generated domains, update both origins after assignment and redeploy. Keep the 10 GB persistent disk at /var/data and one gateway process. The image installs Python, locked dependencies and Chromium. Each active account gets its own API and queue worker. Check /health.
3. Import web/ as a Next.js project in Vercel with Node 22. Set CAREER_API_ORIGIN equal to CAREER_PUBLIC_API and set both NEXT_PUBLIC_CAREER_ACCOUNTS and NEXT_PUBLIC_CAREER_HOSTED to 1 at build time. Deploy production. Only that origin is trusted. Disable public previews or use separate test infrastructure.
4. In two separate browser profiles register test users, confirm email and sign in. Start one empty. Import a synthetic .careerprofile into the second. Edit one answer, check the other profile, download the snapshot in Settings, then sign out and back in. Check the two owner prefixes and manifest hashes in Supabase. Check the signed-out /api/profile returns 401. Test recovery on a separate staging service with a fresh disk before using real data.
5. On a Mac open the production URL. Create an account, verify email, sign in and choose **Import profile** before starting empty. Select the private file. Use **Start the interview**, Finder and Application review. Settings offers **Back up now** and **Download profile**. Use **Job preferences and feedback** to inspect or turn off each Yes or No. A specific rejected job remains excluded when its ranking signal is off.

## Credentials and limits

Profile review and import require no model key. For live discovery and writing each person enters their own Anthropic or OpenAI API key, supported model, prices and spend caps in Settings. Freehire search works without a Tavily key. Supply a Tavily key for routes using Tavily. CLI providers are disabled in account mode. Gmail and employer logins do not transfer. Use local mode for interactive employer challenges. Keep submission disabled.

The gateway verifies identity with Supabase Auth. The browser receives an opaque secure cookie and a tab binding. Sign back in after restart or at most one hour. Large archives use a single-use two-minute transfer ticket directly to Render. The limit is 50 MB compressed and 1 GiB expanded. Use only trusted archives. Checkpoints upload a verified archive under the user's token and publish its hash last. A changed active profile is checked about every two minutes. Busy queues or changing files can defer a checkpoint. Use **Back up now** after work settles and before signing out or replacing the disk. The disk wins when present. When missing, sign-in restores the last published snapshot. Re-enter provider keys after disk loss. Rotate credentials on suspected disclosure.

Keep the pilot limited to trusted users. Provider files are private on disk but administrators can read them. Workers share the OS user. This is application isolation, with no hostile-code sandbox. Monitor memory, storage, backup failures, orphan uploads, egress and queues. Workers can wind down after logout. Use per-tenant containers, signup quotas and independent disk backups before a public launch. Do not horizontally scale the gateway or mount one profile on two writers.

## Offline checks

From the repository root run the policy test using a temporary npm prefix. It uses embedded PostgreSQL with fixture Auth and Storage tables. The gateway integration test simulates Supabase HTTP. Neither requires project access.

```sh
tmp=$(mktemp -d)
cp -R supabase/. "$tmp"
npm install --prefix "$tmp" --ignore-scripts @electric-sql/pglite@0.6.3
node "$tmp/test-rls.mjs"
(cd backend && uv run --locked pytest tests/test_hosted.py tests/test_local_profiles.py tests/test_portable.py)
```

On a WebMCP-enabled browser the signed-in UI registers the Vercel UI SDK tools and career_open, career_read and career_choose. Inspect the current controls again after navigation. Employer content is untrusted. Use a synthetic account and local fixture jobs for automation tests. Do not share cookies, passwords or traces.
