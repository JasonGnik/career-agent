# Run Career Agent on a Mac

Install Git and [Homebrew](https://brew.sh) if needed. Follow Homebrew's instructions to add it to your PATH. Setup installs missing uv and Node with Homebrew. It uses uv for Python 3.12, installs the locked dependencies and Chromium, then starts the local app.

## Create an account or bring one over

Copy your private archive to Downloads over a secure channel. Only restore archives you trust. **Anyone with this file can read your profile.**

```sh
git clone https://github.com/JasonGnik/career-agent.git
cd career-agent
bash scripts/setup-mac.sh --profile personal "$HOME/Downloads/personal.careerprofile"
```

Use your archive's actual filename. Choose a password of at least 12 characters when prompted. Save it in your password manager. Open <http://127.0.0.1:3000> and sign in as `personal`. Choose **Start the interview** to see remaining questions.

For an empty installation or any subsequent launch, run `bash scripts/setup-mac.sh`. Choose **Create account** for each new person. Usernames start with a lowercase ASCII letter or digit and can also contain hyphens and underscores. To switch accounts, sign out and sign back in. Separate browser profiles can stay signed in at the same time.

Each account has its own directory under `~/.career-agent/accounts`. Sessions expire after 12 hours or a server restart. Keep this loopback installation on a trusted computer. Use separate OS users for people who should have no access to each other's files. The OS user who runs the server can read all its data. There is no password recovery service.

On the interview page, paste or upload your résumé. Type answers to the interview questions or choose **Skip to manual**. In **Settings**, connect your drafting provider and review rates and spending limits before saving. Freehire and direct employer boards need no search key. Connect [Gmail](gmail.md) and sign back into employer accounts when needed. The launcher ignores shared provider settings from the environment.

## Apply to employers

Real applications are off by default on Mac, Windows, and Linux from source. You approve each application separately.

1. Open **Settings → Real applications**.
2. Choose **Enable real applications** and confirm.
3. Open **Review**. On the card you want to send, choose **Yes — Apply**. Tracker records the application after the employer confirms it.

For an approved Workday application, Career Agent can create a candidate account with your profile email. It saves a generated password in the local vault and reuses it on the same employer host. Connect [Gmail](gmail.md) for activation links. If you already have an account outside the vault or Workday shows a security check, you may need to continue on the employer site.

Use **Turn off real applications** in the same settings panel to return to draft mode. Keep Career Agent open for daily discovery and Gmail receipt checks.

## Transfer one account

Finish pending runs and press Control-C in the launch terminal. Keep the app stopped during transfers. Each command asks for the account password.

```sh
bash scripts/setup-mac.sh --profile personal --export "$HOME/personal-copy.careerprofile"
bash scripts/setup-mac.sh --profile restored "$HOME/personal-copy.careerprofile"
```

A repeat import of the same archive preserves later edits. A different archive needs a fresh account. The offline [profile commands](portable.md) also work with an older single-user data directory.

Set `CAREER_WEB_PORT` and `CAREER_API_PORT` to override ports 3000 and 8000. To choose a different accounts directory set `CAREER_ACCOUNTS_DIR` to an absolute path. Use Node 20.9 or newer with npm. The Linux smoke test covers the common installation path. The macOS Homebrew branch received shell checks only.
