# Private profile format

Version 1 uses a ZIP archive with the extension `.careerprofile`. Keep it private. It has checksums for corruption detection and **no encryption or signature**. Transfer it over an authenticated, encrypted channel. Anyone who can read it can see your documents, answers and local history. Only import trusted archives.

## Desktop backup and erase

In the desktop app, open **Settings → Advanced**.

- **Download profile** saves the readable ZIP described above. It excludes Workday passwords.
- To opt in to encrypted cloud backup for this session, choose a separate passphrase of 16–256 characters and select **Back up now**. Confirm replacement of the previous backup. The app encrypts your profile and Workday passwords on this computer before upload. It checks for changes every two minutes and at sign-out.
- To restore on a new computer, sign in to the same account and enter the backup passphrase when prompted. Your sign-in password cannot unlock the backup. Career Agent cannot recover a lost passphrase. Update all installations before switching computers and use one at a time.
- **Delete cloud backup** removes the backup and keeps this computer’s profile. **Erase this computer** removes this account’s local profile, passwords and keys. Neither action closes your account or deletes downloads.

Hosted web backups do not have desktop end-to-end encryption. Use the desktop app to restore an encrypted backup.

## Offline commands

Run these commands from `backend` with the app stopped. For registered users use the [account commands](mac.md).

```sh
uv run --locked python -m career_agent.portable export /path/to/data /private/copy.careerprofile
uv run --locked python -m career_agent.portable import /private/copy.careerprofile /path/to/fresh
uv run --locked python -m career_agent.portable compare /path/to/data /path/to/fresh
```

Export requires one local candidate, both SQLite stores and no queued or running jobs. It writes a new mode-600 file outside the data directory. The manifest contains per-file SHA-256 hashes, logical table hashes and counts. Compare before launching either copy. The app can update projections or memories at startup.

- Includes application and episodic databases, including profile facts, provenance, saved answers, settings, Finder jobs, picks, cards, materialized reviews, submissions, run history and costs. Stored answers and free text travel as entered. Never paste secrets into them.
- Includes `apply-profile.json`, `finder-preferences.json`, `letter-template.md`, `criteria.yaml`, `finder-seed-boards.txt`, current label and label-set CSVs, supported original uploads, private PDF and DOCX documents, PDF card attachments and generated PDFs. Keep a manually configured résumé under `private/`. Missing or mismatched referenced attachments stop the transfer.
- Excludes the credential registry, sessions, browser state, Google tokens, Workday accounts, provider configuration and keys, lock files, backups, screenshots, caches and other files outside that list. Reconnect services and set spending limits on the destination. Old screenshot links have no image there.

Import checks the version, file allowlist, 4 GiB unpacked limit, SHA-256 hashes and SQLite integrity in a staging directory. It rewrites absolute attachment paths for the new machine and compares every table and file after normalizing those paths. It installs the directory only after verification. Repeating an import keeps local edits. To deliberately replace a populated data directory with a different archive, append `--replace`. The old directory remains beside it under a unique backup name.

The API and worker keep open databases, pending tasks and browser state. Transfers stay offline so a running process cannot continue writing to an old copy. Keep one active copy per person. This is a snapshot, with no synchronization between machines.
