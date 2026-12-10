# Linux setup: Debian, Ubuntu and Linux Mint

This guide takes you from a fresh system to a running `claude-safe` or `codex-safe`. For the local GPU agent, follow the [ollama-safe guide](ollama.md) instead: it includes Debian-specific steps for Docker 26+ and AMD GPUs.

## 1. Install rootless Docker

Install Docker Engine for [Debian](https://docs.docker.com/engine/install/debian/) or [Ubuntu](https://docs.docker.com/engine/install/ubuntu/). Linux Mint is based on Ubuntu: use the instructions for its Ubuntu base release. Then set up [rootless mode](https://docs.docker.com/engine/security/rootless/) as your normal user.

The launcher also needs `iptables`, plus `nsenter` and `flock` (both from `util-linux`, already installed on Debian, Ubuntu and Mint).

**Kernel module `br_netfilter`.** The firewall between containers needs it, and rootless Docker can't load it itself. Load it once, and at every boot (one-time `sudo`):

```bash
sudo modprobe br_netfilter
echo br_netfilter | sudo tee /etc/modules-load.d/br_netfilter.conf
```

Don't set `DOCKER_IGNORE_BR_NETFILTER_ERROR=1` to get around it: containers on the same network could then reach each other.

Check that your user talks to the rootless engine:

```bash
docker version
docker info --format '{{json .SecurityOptions}}'   # must include "name=rootless"
ls "$XDG_RUNTIME_DIR/docker.pid"                   # must exist (used by the LAN filter)
```

The launchers refuse to start without `name=rootless`. They also refuse when `docker` uses another daemon, for example `DOCKER_HOST` pointing elsewhere or the `default` context of a rootful Docker. Run `docker context use rootless`. If Docker can't connect, see Docker's rootless documentation; don't work around the check.

## 2. Get the repository

```bash
git clone https://github.com/Svetoslav-Dev/llm-containers.git ~/llm-containers
cd ~/llm-containers
```

Read the Dockerfiles and `launchers/agent-safe` before you build or run them.

## 3. Build the images

From the repository folder, build the agents you want. The tags must be exactly these, because the launcher looks for them:

```bash
docker build -t claude-safe docker/claude-safe-agent     # Claude Code
docker build -t codex-safe  docker/codex-safe-agent      # Codex (ChatGPT)
docker image ls
```

For VM mode, also build the `-vm` images from the [VM mode guide](vm.md).

The images contain the tools (PHP, Node.js, Git ...), not the agents: the agents go into a separate software volume in step 5. Rebuild an image only when you want newer tools; see [updating](updating.md#what-needs-a-rebuild).

## 4. Install the commands

All commands are one script, `launchers/agent-safe`, installed under different names. The name decides which agent starts.

```bash
mkdir -p ~/.local/bin
install -m 700 launchers/agent-safe ~/.local/bin/claude-safe
install -m 700 launchers/agent-safe ~/.local/bin/codex-safe
```

`install` overwrites an existing file with the same name. Use exactly the names `claude-safe`, `codex-safe` and `ollama-safe`; any other name refuses to start.

Add `~/.local/bin` to your `PATH`, once. The `grep` stops the line from being added twice:

```bash
grep -qxF 'export PATH="$HOME/.local/bin:$PATH"' ~/.bashrc \
  || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
type -a claude-safe codex-safe       # both should be found
```

No aliases are needed. After every `git pull`, run the `install` lines again: the installed commands are copies.

## 5. Install the agents

The agent CLIs are installed into Docker volumes by the launcher, not by `docker build`. This works from any folder:

```bash
claude-safe update
codex-safe update
claude-safe --version
```

Run the same commands later to update. See [updating](updating.md).

## 6. Start a session

Projects must be in a subfolder of `~/Desktop/Projects`. To use another folder, set `PROJECTS_ROOT`, for example in `~/.bashrc`: `export PROJECTS_ROOT="$HOME/code"`.

```bash
mkdir -p ~/Desktop/Projects/example && cd ~/Desktop/Projects/example

claude-safe            # follow Claude's sign-in prompts the first time

codex-safe login       # one-time ChatGPT sign-in with a device code
codex-safe status      # check the login
codex-safe             # start Codex
```

Logins are kept in Docker volumes and shared by all your projects that use the same command. See [logins](authentication.md) for the trade-off.

## Next steps

- [How the sandbox works](security.md): what the agent can and cannot reach.
- [Validation checklist](validation.md): confirm the sandbox behaves as expected on your machine.
- [Troubleshooting](troubleshooting.md): error messages and fixes.

## Modern RootlessKit (detached network namespace)

Current Docker releases start RootlessKit with `--detach-netns`, often with the `gvisor-tap-vsock` network driver and `--disable-host-loopback`. The containers' network namespace is then not dockerd's own, but a file in RootlessKit's state directory (usually `$XDG_RUNTIME_DIR/dockerd-rootless/netns`). That file is only visible inside RootlessKit's mount namespace.

The launcher handles this. It enters dockerd's user and mount namespaces, uses the detached namespace when it exists, and refuses if that turns out to be the host's namespace. The state directory comes from RootlessKit's `--state-dir` argument, so a custom one works too. Older setups without a detached namespace still work.

Check your setup with:

```bash
docker info --format '{{.ServerVersion}} {{json .SecurityOptions}}'
systemctl --user status docker | grep -o -- '--detach-netns\|--state-dir=[^ ]*'
```
