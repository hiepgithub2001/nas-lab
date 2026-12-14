# Claude Code — persistent / headless authentication

How the NAS keeps Claude Code logged in across reboots, and how to use a
long-lived token for headless/automation so sessions never need an interactive
login.

> No secrets live in this file. The token itself is stored only in
> `~/.claude/env` (mode `600`) and is never committed anywhere.

## How login persists by default

- Credentials live in `~/.claude/.credentials.json` (mode `600`): an OAuth login
  tied to the Pro subscription, holding an **access token** + a **refresh token**.
- The access token is short-lived (~hours); Claude Code **auto-refreshes** it
  from the refresh token with no prompt.
- `~/.claude` is under `/home/lehiep`, so it **survives reboots/power-cuts** — you
  stay logged in across NAS restarts with nothing to re-enter.

You only get logged out if: the file is deleted, you run `claude auth logout` /
`/logout`, the account revokes sessions (password change, etc.), or the refresh
token goes stale after a very long offline gap.

**Cheap insurance:** keep a backup of the credential file so a lost `~/.claude`
is an instant restore instead of a re-login:

```bash
cp -a ~/.claude/.credentials.json /mnt/hdd/manual-backups/claude-credentials.json.bak
```

(`manual-backups` is not covered by any offsite backup leg.)

## Headless / automation: a long-lived token

For jobs that must authenticate without any browser (CI, cron, `claude -p`), use a
long-lived token instead of relying on the OAuth file.

> **Never load this token in interactive shells.** It is inference-only and takes
> priority over the normal login, so `/remote-control` (`/rc`) fails with
> "Claude.ai login was rejected". Until 2026-12-13 `~/.bashrc` sourced it into
> every shell, which broke `/rc` in new tmux panes. Interactive sessions use the
> normal `/login`, which already survives reboots.

`~/.claude/env` holds `export CLAUDE_CODE_OAUTH_TOKEN=...` (mode `600`). Load it
only for the job that needs it, in a subshell so it does not leak:

```bash
( . ~/.claude/env && claude -p "your prompt" )
```

### Minting / rotating the token (the only interactive step)

Run these in a **plain terminal or a non-Claude tmux pane** — never with the
Claude Code `!` prefix, which would echo the token into the session transcript.

1. Generate it (opens a browser auth flow; requires the Claude subscription):

   ```bash
   claude setup-token
   ```

2. Store it without echoing it to screen or shell history:

   ```bash
   read -rs TOK && printf 'export CLAUDE_CODE_OAUTH_TOKEN=%s\n' "$TOK" \
     > ~/.claude/env && chmod 600 ~/.claude/env && unset TOK && echo stored.
   ```

3. Verify, in a subshell:

   ```bash
   ( . ~/.claude/env && echo "${CLAUDE_CODE_OAUTH_TOKEN:+token is set}" && claude auth status )
   ```

The token is good for **~1 year**. When it expires, sessions using it fail to
auth until you repeat steps 1–2. Set a calendar reminder to rotate it.

### Undo

```bash
rm ~/.claude/env   # headless jobs fall back to the normal OAuth login
```
