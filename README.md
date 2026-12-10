# LLM-Containers

**Run AI coding agents in a sandbox, so they can work on one project and nothing else.**

LLM-Containers starts **Claude Code**, **OpenAI Codex CLI** or **OpenCode with a local model on your own GPU** inside a locked-down rootless Docker container. The agent can read and edit the project folder you start it in, and use the internet. It cannot see your home directory, SSH keys, other projects, `.env` files or your local network.

It works on Debian, Ubuntu and Linux Mint, and on Windows 11 through WSL2. The repository contains only Dockerfiles, one launcher script, tests and documentation.

## Why use it

Coding agents run commands, install packages and execute your tests. Running them directly on your machine gives them everything your user account can reach. Here, the worst a misbehaving agent can do is damage the one project it was started in.

| The agent **can** | The agent **cannot** |
| --- | --- |
| Read and edit the current project | See your home folder, `~/.ssh`, browser data or other projects |
| Use the internet (APIs, npm, Composer, Git hosts) | Reach your router, NAS, printer, Tailscale or host services |
| Run servers, databases and VMs inside its container | Read `.env` files, private keys and credential files (they appear empty) |
| Keep its own login between sessions | Change its own executable, control Docker, or get root on your machine |

## The agents

| Command | Agent | Tools in the image |
| --- | --- | --- |
| `claude-safe` | Claude Code | PHP 8.3, Composer, Node.js 22 |
| `codex-safe` | OpenAI Codex CLI, signed in with ChatGPT | Node.js 22, Git, ripgrep |
| `ollama-safe` | [OpenCode](https://opencode.ai) with a local model through Ollama (no account, nothing sent to an AI vendor) | Node.js 22, Python, Git |

All three commands are the same script, `launchers/agent-safe`, installed under different names. The name you run it as selects the agent.

## How it is put together

Each agent is made of three separate parts, so each can change without touching the others:

| Part | Holds | Changes when | Writable in a session? |
| --- | --- | --- | --- |
| **Docker image** (`claude-safe`, `codex-safe`, `ollama-safe`) | Operating system, language runtimes, dev tools | You run `docker build` (rarely) | No |
| **Software volume** (`<agent>-software`) | The agent CLI itself | You run `<agent> update` | **No**, read-only |
| **Home volume** (`claude-safe-php-home`, `chatgpt-safe-shared-home`, `ollama-safe-home`) | Login, settings, session history | The agent uses it | Yes |

Updating an agent never rebuilds an image, and the agent can't modify or replace its own executable.

## Quick start

You need **rootless Docker** and the `br_netfilter` kernel module. If you don't have them yet, follow the [Linux guide](docs/linux.md) or the [Windows (WSL2) guide](docs/windows.md) first.

**1. Build the images** you want, from the repository folder:

```bash
docker build -t claude-safe docker/claude-safe-agent
docker build -t codex-safe  docker/codex-safe-agent
```

**2. Install the commands** into `~/.local/bin`, and put that folder on your `PATH` (once):

```bash
mkdir -p ~/.local/bin
install -m 700 launchers/agent-safe ~/.local/bin/claude-safe
install -m 700 launchers/agent-safe ~/.local/bin/codex-safe

grep -qxF 'export PATH="$HOME/.local/bin:$PATH"' ~/.bashrc \
  || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
```

**3. Install the agent software** (from any folder):

```bash
claude-safe update
codex-safe update
```

**4. Start an agent from a project folder.** Projects must be inside `~/Desktop/Projects` (or set `PROJECTS_ROOT`):

```bash
mkdir -p ~/Desktop/Projects/my-app && cd ~/Desktop/Projects/my-app

claude-safe            # Claude Code: sign in the first time
codex-safe login       # ChatGPT: one-time sign-in with a device code
codex-safe             # Codex
```

The project opens inside the container at `/workspace/my-app`. Logins are kept in the home volumes, so you sign in only once.

For the local GPU agent, follow the [ollama-safe guide](docs/ollama.md).

**Upgrading from an earlier version of this repository?** Follow the one-time [migration steps](docs/updating.md#migrating-from-the-previous-version). Your logins, models and VM disks are kept.

## Everyday commands

```bash
# Start an agent in the current project
claude-safe
codex-safe
ollama-safe

# Agent software (works from any folder)
claude-safe --version                   # installed version (and the previous one)
claude-safe update                      # update to the latest release
claude-safe update 2.1.300              # install or switch back to a specific version

# Codex sign-in (works from any folder)
codex-safe login
codex-safe status

# Open a dev server from your browser (http://localhost:8000)
AGENT_SAFE_PORTS=8000,5173 claude-safe

# Let the agent see one hidden file for this session
AGENT_SAFE_SHOW=.env.testing claude-safe

# VM mode: QEMU inside the sandbox, with KVM acceleration
AGENT_SAFE_VM=1 AGENT_SAFE_KVM=1 claude-safe

# Local model server (ollama-safe only)
ollama-safe server start | status | stop | list | ps
ollama-safe server pull qwen3.6:35b
```

Anything else you type after the command is passed to the agent, for example `claude-safe --help`.

## Settings

Put settings in front of the command, for example `AGENT_SAFE_PORTS=8000 claude-safe`.

| Setting | Default | What it does |
| --- | --- | --- |
| `PROJECTS_ROOT` | `~/Desktop/Projects` | The only folder whose subfolders can be opened |
| `AGENT_SAFE_PORTS` | none | Comma-separated ports to open on `127.0.0.1` for your browser. The server in the container must listen on `0.0.0.0` |
| `AGENT_SAFE_SHOW` | none | Colon-separated paths of hidden files to show for this session, for example `.env.testing` |
| `AGENT_SAFE_VM` | `0` | `1` turns on [VM mode](docs/vm.md) |
| `AGENT_SAFE_KVM` | `0` | `1` passes `/dev/kvm` through in VM mode |
| `AGENT_SAFE_VM_MEMORY` | `12g` | Memory limit in VM mode |
| `OLLAMA_SAFE_MODEL` | `qwen3.6:35b` | Model used by `ollama-safe` ([more settings](docs/ollama.md#settings)) |

To hide more files or folders from the agent, list them, one per line, in a `.agent-safe-hide` file in the project.

## How the sandbox works

```text
  ~/Desktop/Projects/my-app ──────────> /workspace/my-app   (read/write, secrets look empty)
  home volume (login) ────────────────> /home/<agent>       (read/write)
  software volume (agent CLI) ────────> /opt/agent-safe     (read-only)
                                         │
                       ┌─────────────────┴─────────────────┐
                       │ container                         │
                       │  read-only image, no capabilities │
                       │  4 GB RAM, 512 processes, no IPv6 │
                       │  no Docker socket, no devices     │
                       └─────────────────┬─────────────────┘
                                         │
                    internet: yes ◄──────┴──────► your LAN and host: no
```

1. **Rootless Docker:** "root" inside the container is your ordinary user on the host.
2. **A restricted container:** read-only image, all Linux capabilities dropped, `no-new-privileges`, Docker's default seccomp profile, memory and process limits.
3. **Minimal mounts:** only the project folder, the agent's login volume and its read-only software volume. Secret files in the project are covered by empty read-only files.
4. **No local network:** firewall rules in rootless Docker's network namespace block private, loopback, link-local and VPN address ranges, and traffic between containers. If the rules can't be applied, the launcher refuses to start.

The details, including updates and the limits of each protection, are in [How the sandbox works](docs/security.md).

## What it does not protect against

- **The project itself:** the agent can change or delete anything in the project that isn't hidden. Commit or back up first.
- **Secrets in other places:** files are hidden by name. Secrets inside source files, in Git history, in files created during the session, or in `node_modules`, `vendor`, `.git` and `target` are visible.
- **Uploading your code:** any agent with internet access can send project contents to a public server, including `ollama-safe`.
- **Shared logins:** each agent's login volume is shared by all projects you use it with, so code running in one project can read that login.
- **Kernel bugs:** a container escape through a kernel or runtime vulnerability is still possible. Rootless mode limits it to your user account. `AGENT_SAFE_KVM=1` and the GPU in `ollama-safe` add kernel attack surface.

## Updating

| What changed | What to run | Rebuild an image? |
| --- | --- | --- |
| A new agent release | `claude-safe update` (or `codex-safe`, `ollama-safe`) | No |
| This repository (`git pull`) | The `install` lines again: installed commands are copies | Only if a Dockerfile changed |
| Tools in the image (PHP, Node.js, system packages) | `docker build ...`, then the `-vm` image if you use VM mode | Yes |
| The Ollama model server | See [ollama-safe: updating](docs/ollama.md#updating) | Yes, `ollama-safe-server` |

Updates install into a staging folder, check that the new executable runs and reports the right version, and only then switch to it. If anything fails, the old version stays active. See [updating](docs/updating.md) for versions, switching back and recovery.

Never run `docker volume prune` or `docker system prune --volumes`: they delete logins, agent software, models and VM disks.

## Documentation

| Guide | What it covers |
| --- | --- |
| [Linux setup](docs/linux.md) | Rootless Docker on Debian/Ubuntu/Mint, kernel requirements, building and installing |
| [Windows 11 (WSL2)](docs/windows.md) | Running the launchers inside WSL2 |
| [Updating](docs/updating.md) | Agent updates, versions, switching back, migration from the previous version |
| [How the sandbox works](docs/security.md) | Isolation layers, network filter, hidden files, limits |
| [Logins](docs/authentication.md) | Where logins are kept, sharing between projects, login problems |
| [ollama-safe](docs/ollama.md) | Local agent on your GPU: setup, models, settings |
| [VM mode](docs/vm.md) | QEMU, `vmctl`, disk images, KVM |
| [Troubleshooting](docs/troubleshooting.md) | Error messages and fixes |
| [Validation](docs/validation.md) | Checklist for testing on a real machine |

## Project status

`bash scripts/test-launchers-with-mock-docker.sh` tests the launcher against simulated `docker`, `nsenter` and `npm` commands. That covers the arguments given to Docker and the update logic, but no real container. Building the images and running them on a real rootless Docker host, including the LAN filter, GPU and VM mode, still needs the [validation checklist](docs/validation.md). Treat this as a reviewed configuration, not a guarantee.

## Contributing

- **Never commit secrets:** no Docker volumes, `.env` files, Claude or ChatGPT login files, SSH keys or session logs. Check `git diff --cached` before every commit.
- **Keep the protections:** changes must not weaken [the sandbox](docs/security.md). Run `bash scripts/test-launchers-with-mock-docker.sh` before sending them.
- **CI:** GitHub Actions runs hadolint on the Dockerfiles, ShellCheck on the scripts, and the launcher tests on every push and pull request.
- **Your commit email is public:** use your GitHub `noreply` address if you don't want it published.

## License

[MIT](LICENSE)
