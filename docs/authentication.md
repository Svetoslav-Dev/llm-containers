# Logins

Each agent keeps its login in a **Docker named volume**, mounted as the agent's home folder. Volumes survive container restarts and image rebuilds, so you sign in once per agent, not once per session or project.

| Command | Login volume | Mounted at | How to sign in |
| --- | --- | --- | --- |
| `claude-safe` | `claude-safe-php-home` | `/home/claude` | Run `claude-safe` and follow the prompts |
| `codex-safe` | `chatgpt-safe-shared-home` | `/home/codex` | `codex-safe login` (device code) |
| `ollama-safe` | `ollama-safe-home` | `/home/opencode` | No account; holds OpenCode's settings only |

Your host's `~/.claude`, `~/.codex` and home folder are never mounted, and volumes are never shared between different agents. The home volumes hold logins and settings only; the agent programs are in separate, read-only [software volumes](updating.md).

## ChatGPT (Codex)

```bash
cd ~/Desktop/Projects/project-a
codex-safe login        # first sign-in, with a device code (works from any folder)
codex-safe status       # shows whether you are signed in
codex-safe              # normal start

cd ~/Desktop/Projects/project-b
codex-safe              # same login, no new sign-in
```

`codex-safe login` uses Codex's device-code sign-in (`codex login --device-auth`) because the container can't receive a browser callback on `localhost`.

The volume is still called `chatgpt-safe-shared-home` because the command used to be `chatgpt-safe`. Keeping the name keeps your login: `codex-safe` uses it without a new sign-in.

## Claude

Run `claude-safe` and follow Claude Code's sign-in prompts. The login is stored in `/home/claude`, inside the volume, and reused by every project.

## The trade-off of a shared login

A login volume is shared by **every project** you open with that command. Code that runs in one project, such as a malicious `npm install` script, can read the login and use it. For a project you don't trust, either use a separate account, or remove the login afterwards and sign in again.

## You have to sign in again

- **After upgrading from a much older version:** before `chatgpt-safe-shared-home`, the ChatGPT volume was called `codex-safe-shared-home`. If `codex-safe status` says you are signed out, sign in once with `codex-safe login`. When it works, you can remove the old volume with `docker volume rm codex-safe-shared-home`.
- **The session expired or was revoked:** sign in again. This is normal.
- **Every launch asks again:** check that the volume exists and is reused: `docker volume ls`. If it is recreated each time, something is removing it (for example a `docker volume prune`).

## Checking login problems safely

```bash
docker volume ls
docker volume inspect chatgpt-safe-shared-home
bash -n ~/.local/bin/codex-safe            # launcher syntax check
```

Look at volume metadata, not the files inside the volumes. Never paste sign-in codes, tokens or session logs into GitHub issues or chats.

If Codex reports `CODEX_HOME ... path does not exist`, the volume is missing its `.codex` folder or is not writable. Don't delete the volume to fix it: see [troubleshooting](troubleshooting.md#missing-codex-home-directory).

**Never run `docker volume prune` or `docker system prune --volumes`** to fix a login problem: they delete every login and VM disk.
