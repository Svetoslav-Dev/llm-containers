# Troubleshooting

Every launcher error starts with `agent-safe:`. Search this page for the rest of the message.

## Starting an agent

- `... is not installed yet. Install it with: claude-safe update`: the software volume is empty (first use, or after removing it). Run the command it names. See [updating](updating.md).
- `Run from a project folder inside ...`: the launcher runs only from a subfolder of the projects root (`~/Desktop/Projects` by default, or `PROJECTS_ROOT`). It refuses the root itself and anything outside it, including paths reached through a symlink. Linux filenames are case-sensitive; check with `echo "${PROJECTS_ROOT:-$HOME/Desktop/Projects}"`. `--version`, `update`, `codex-safe login` and `codex-safe status` work from any folder.
- `Project paths cannot contain a comma, colon, double quote or newline`: Docker's mount syntax can't carry these characters safely. Rename the folder, or the folder above it.
- `Unknown launcher name ...`: the launcher picks the agent from its file name. Install it as `claude-safe`, `codex-safe` or `ollama-safe`. `chatgpt-safe` is no longer supported; use `codex-safe` (it keeps the same login). Remove the old command with `rm ~/.local/bin/chatgpt-safe`.
- `Unable to find image 'claude-safe'` (or another image): build it; see the [Linux guide](linux.md#3-build-the-images). Images built under older names (`claude-safe-php:2`, `chatgpt-safe-dev`, `codex-safe-dev`, `ollama-safe-agent`) don't work with this version, because they still contain the agent CLIs. Build the new ones; don't retag old ones. The launcher never pulls images from the internet (`--pull never`).
- `Permission denied` when running the command: `chmod 700 ~/.local/bin/claude-safe`, or run its `install` line again.

## Updates

- `Another update of ... is already running`: wait for the other update to finish. The lock is released automatically when it ends, even after a crash.
- `Could not get the latest version ... from the npm registry`: the maintenance container can't reach registry.npmjs.org. Check your internet connection, and that `curl -sI https://example.com` works inside a session.
- `Updating ... failed. The previously installed version is still active.`: nothing changed. The lines above it show the npm or verification error. Run the update again; to stay on a known version, give it explicitly (`claude-safe update 2.1.300`).
- `VERSION must be a release number such as 1.2.3`: give a plain version such as `2.1.300` or `2.2.0-beta.1`, not `latest` or a range.
- The agent says an update is available: ignore its instructions and run `<agent> update`. The agents can't update themselves, because their software is read-only. See [agent self-updates](updating.md#agent-self-updates).
- Recovery and switching back: see [when something goes wrong](updating.md#when-something-goes-wrong).

## Rootless Docker and the LAN filter

- `A rootless Docker engine is required`: `docker` talks to a root daemon. Run `docker context use rootless` and check `docker info --format '{{json .SecurityOptions}}'`.
- `Docker uses '...', not the rootless socket ...`: `DOCKER_HOST` or the Docker context points at another daemon. The firewall must go into the namespace of the daemon that starts the containers, so the launcher refuses. Unset `DOCKER_HOST`, or run `docker context use rootless`.
- `Cannot read .../docker.pid` or `... does not name a running rootless dockerd`: rootless Docker is not running, or `XDG_RUNTIME_DIR` is wrong. Check `systemctl --user status docker`.
- `br_netfilter is not loaded`, or `creating the Docker network ... failed` with a message about br_netfilter: load the module on the host with `sudo modprobe br_netfilter`. To load it at every boot, run `echo br_netfilter | sudo tee /etc/modules-load.d/br_netfilter.conf`. Don't set `DOCKER_IGNORE_BR_NETFILTER_ERROR=1`.
- `Could not apply the LAN filter in rootless Docker's network namespace`: the launcher needs `nsenter` (util-linux) and `iptables` on the host. The lines above it give the cause. `Docker network namespace is the host namespace` means RootlessKit doesn't isolate the network (for example `--net=host`), which this sandbox doesn't support. The launcher refuses to start rather than run without the filter.
- `nsenter: reassociate to namespace 'ns/net' failed: Operation not permitted`: an old launcher version on modern RootlessKit (`--detach-netns`). Install the current launcher; see [Modern RootlessKit](linux.md#modern-rootlesskit-detached-network-namespace).
- `unsafe or unsupported Docker network 'agent-safe'` (or `agent-ollama`): the network exists with other settings, for example IPv6 enabled or created by hand. Remove it while no agent is running (`docker network rm agent-safe`); the launcher recreates it.

## Inside a session

- The agent can't reach a database or API on your LAN: this is intended. Run the service inside the container, or use a public or tunnelled endpoint.
- The app fails because `.env` is empty: the launcher printed which paths it hid. Show one for a session with `AGENT_SAFE_SHOW=.env`, or better, give the project a development-only `.env` without real credentials.
- `Cannot hide '...' (comma, colon, double quote or newline in its name)`: rename the file, or show it with `AGENT_SAFE_SHOW` if it isn't secret.
- `Could not search ... for secret files; refusing to start`: a folder in the project is unreadable. Fix its permissions; the launcher won't start without checking every folder.
- Can't open the dev server from the browser: start with `AGENT_SAFE_PORTS=8000`, and make the server listen on `0.0.0.0` inside the container.
- Something fails on `::1` or IPv6: IPv6 is off in the containers. Use `127.0.0.1` or `0.0.0.0` instead of `::1` or `[::]`.

## Missing Codex home directory

If Codex reports `CODEX_HOME points to ... but that path does not exist`, the `.codex` folder in `chatgpt-safe-shared-home` is missing or not writable. Check the volume with `docker volume inspect chatgpt-safe-shared-home`. Don't delete it: it holds your login.

## ollama-safe

- `The local model server is not running`: run `ollama-safe server start`.
- `ollama-safe server status` shows CPU only, or "no compatible GPUs": check that `/dev/kfd` and `/dev/dri/renderD*` are accessible to **your user** without group membership (see the GPU permissions section of the [ollama-safe guide](ollama.md)), and that the Ollama image's ROCm build supports your card. The server falls back to the CPU automatically when the GPU devices are missing.
- The model is slow and VRAM is full: lower `OLLAMA_SAFE_CONTEXT` (for example `16384`) or choose a smaller model.
- `ollama-safe needs Docker Engine 26 or newer`: older engines forward outside DNS lookups for containers on internal networks, so the launcher refuses them. Upgrade Docker.
- The agent can't use a model: the server is offline except during `ollama-safe server pull`, so pull it first.
- `Cannot connect to the Docker daemon` after logging out or rebooting: enable lingering (`sudo loginctl enable-linger $USER`) so rootless `dockerd` keeps running without a login session.

## VM mode

- `Unable to find image '...-vm'`: build the VM layer for that launcher; see the [VM mode guide](vm.md).
- `AGENT_SAFE_KVM=1 needs /dev/kvm ...`: your user can't open `/dev/kvm`. Run without `AGENT_SAFE_KVM` (software emulation), or review the device permissions yourself.
- Guest killed or the container exits under load: the guest's `--mem` plus the agent must fit `AGENT_SAFE_VM_MEMORY` (default `12g`).
- `mount: permission denied`: expected. Use `debugfs`, `mtools`, `mkfs.ext4 -d` or `xorriso`, as listed in the VM guide.

## Storage

```bash
docker system df -v
docker volume ls
```

Don't use `docker volume prune` or `docker system prune --volumes`: they delete logins, agent software, models and VM disks. Remove a single volume by name only when you know what it holds.
