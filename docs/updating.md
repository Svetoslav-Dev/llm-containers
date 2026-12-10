# Updating the agents

The agent CLIs (Claude Code, Codex, OpenCode) live in a Docker volume of their own, not in the images. The launcher installs and updates them, so a new agent release never needs `docker build`.

| Agent | Command | npm package | Software volume |
| --- | --- | --- | --- |
| Claude Code | `claude-safe update` | `@anthropic-ai/claude-code` | `claude-safe-software` |
| Codex CLI | `codex-safe update` | `@openai/codex` | `codex-safe-software` |
| OpenCode | `ollama-safe update` | `@opencode/cli` | `ollama-safe-software` |

## Everyday use

```bash
claude-safe --version          # installed version, and the previous one if kept
claude-safe update             # latest release from the npm registry
claude-safe update 2.1.300     # a specific version, or back to an older one
```

These commands work from any folder: they don't need or mount a project. A new or empty software volume is handled the same way: the first `update` installs the agent. Until then, starting the agent prints how to install it instead of starting.

`ollama-safe update` updates OpenCode only. The Ollama server and the downloaded models are separate; see [ollama-safe: updating](ollama.md#updating).

## What an update does

1. Takes a lock, so two updates of the same agent can't run at once. A second one stops with `Another update ... is already running`.
2. Asks the npm registry (`registry.npmjs.org`) for the latest stable release, unless you gave a version. If that version is already active and works, it stops there.
3. Starts a temporary maintenance container (described below).
4. Installs the package into a new staging folder in the software volume:
   - npm installs everything with `--ignore-scripts`, so no dependency runs install scripts.
   - Then only the agent package's own install script runs. Claude Code and OpenCode need it to link their native binary.
5. Runs the new executable with `--version` and checks that it reports the expected version. Only then does the staging folder become `versions/<version>`, and the `current` link switch to it in one atomic rename.
6. Keeps the version you had before as `previous`. Older versions are deleted, but only when no container is using the volume, so a running session never loses its files.
7. Prints `old version -> new version`. The maintenance container is removed automatically.

If any step fails, `current` still points at the old version and the launcher says so. Leftover staging folders are removed by the next update.

**Running sessions are not interrupted.** A session keeps using the version it started with. New sessions use the new version.

### The maintenance container

- It runs from the agent's normal image, with its software volume mounted writable. That is the only place the volume is ever writable.
- It mounts no project, no login volume, no VM disk and nothing from your home folder.
- It uses the LAN-filtered `agent-safe` network, so it can reach the npm registry but not your LAN.
- It has the same restrictions as a session: read-only root filesystem, all capabilities dropped, `no-new-privileges`, 2 GB memory, 512 processes, and a temporary `/tmp`.

What it does **not** protect against: a compromised release of the official package itself. The launcher trusts what npm serves for that package name, and checks it only with npm's integrity hashes and the version check.

### Agent self-updates

The agents can't update themselves, because their software volume is read-only in sessions. To avoid confusing messages:

- **Claude Code:** the image sets `DISABLE_AUTOUPDATER=1`.
- **OpenCode:** updates are off in its locked configuration (`/etc/opencode/opencode.json`).
- **Codex** may still say that an update is available. Run `codex-safe update` instead of following its instructions. To hide the notice, add `check_for_update_on_startup = false` to `~/.codex/config.toml` inside the Codex home volume (you can ask Codex to do it).

## What needs a rebuild

| Change | Rebuild |
| --- | --- |
| New agent release | Nothing: `<agent> update` |
| New PHP, Node.js, Debian packages or other image tools | The agent image, then its `-vm` image if you use VM mode |
| A changed Dockerfile after `git pull` | That image |
| A changed `launchers/agent-safe` after `git pull` | Nothing; run the `install` lines again |
| New Ollama release | `ollama-safe-server` ([details](ollama.md#updating)) |

The software runs in the agent image and in its `-vm` image, which is built on top of it. Both have the same operating system and CPU architecture, so one software volume works for both.

## When something goes wrong

**An update failed.** Nothing changed: the previous version is still active. Read the error above the `Updating ... failed` line, fix the cause (often the network or the registry) and run the update again.

**The new version misbehaves.** Switch back. The previous version is still on disk, so this needs no download:

```bash
claude-safe --version            # shows "previous: <version>"
claude-safe update <version>
```

**The software volume is damaged.** It holds nothing but the agent CLI, so it is safe to recreate. Close the agent's sessions first:

```bash
docker volume rm claude-safe-software
claude-safe update
```

Never remove the home volumes (`claude-safe-php-home`, `chatgpt-safe-shared-home`, `ollama-safe-home`) to fix an update: they hold your logins.

## Migrating from the previous version

The previous version installed the agents inside the images and had a `chatgpt-safe` command. These steps move to the new layout. Run them once, from the repository folder. They delete no volumes, so logins, models and VM disks are kept:

| Volume | What happens to it |
| --- | --- |
| `claude-safe-php-home` | Keeps your Claude login, used as before |
| `chatgpt-safe-shared-home` | Keeps your ChatGPT login, now used by `codex-safe` |
| `ollama-safe-home`, `ollama-safe-models` | Kept, used as before |
| `chatgpt-safe-vm-<project>-<hash>` | Existing Codex VM disks, still used by `codex-safe` for those projects |

**1. Get the new version and check the kernel module.** The LAN filter needs `br_netfilter` (one-time `sudo`):

```bash
git pull
lsmod | grep -q br_netfilter || sudo modprobe br_netfilter
echo br_netfilter | sudo tee /etc/modules-load.d/br_netfilter.conf    # load it at every boot
docker context use rootless
```

**2. Remove the old `chatgpt-safe` command and any aliases for it:**

```bash
rm -f ~/.local/bin/chatgpt-safe
grep -n 'chatgpt-safe' ~/.bashrc ~/.bash_aliases 2>/dev/null    # delete the lines this prints
unalias chatgpt-safe 2>/dev/null; hash -r
```

**3. Rebuild the images.** They no longer contain the agent CLIs. Rebuild them rather than retagging old images:

```bash
docker build -t claude-safe docker/claude-safe-agent
docker build -t codex-safe  docker/codex-safe-agent
# if you use ollama-safe:
docker build -t ollama-safe docker/ollama-safe-agent
# if you use VM mode, for each agent you use:
docker build --build-arg BASE=claude-safe -t claude-safe-vm docker/vm-tools
docker build --build-arg BASE=codex-safe  -t codex-safe-vm  docker/vm-tools
docker build --build-arg BASE=ollama-safe -t ollama-safe-vm docker/vm-tools
```

**4. Install the launchers** under the three names:

```bash
install -m 700 launchers/agent-safe ~/.local/bin/claude-safe
install -m 700 launchers/agent-safe ~/.local/bin/codex-safe
install -m 700 launchers/agent-safe ~/.local/bin/ollama-safe     # if you use it
```

**5. Install the agent software and check it:**

```bash
claude-safe update
codex-safe update
ollama-safe update            # if you use it

claude-safe --version
codex-safe --version
codex-safe status             # should report that you are still signed in
```

**6. Optional: remove old images, once everything works.** List the images first, and remove only the ones you recognise as old:

```bash
docker image ls
docker image rm codex-safe-dev chatgpt-safe-dev claude-safe-php:2 ollama-safe-agent   # those that exist
```

`docker image rm` refuses images that a container still uses, and it never touches volumes. Don't use `docker system prune --volumes` or `docker volume prune`.

**If migration fails,** nothing is lost: the volumes are untouched, and the old images stay until you remove them. Read the error, check [troubleshooting](troubleshooting.md), and run the failed step again. To go back to the old version temporarily, check out the previous commit (`git checkout <commit>`) and run its `install` lines.
