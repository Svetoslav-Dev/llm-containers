# Troubleshooting

## Check launcher syntax

```bash
bash -n ~/.local/bin/chatgpt-safe
bash -n ~/.local/bin/claude-safe
```

## Check installed images

```bash
docker image ls
```

## Missing Codex home directory

If you see `CODEX_HOME points to ... but that path does not exist`, inspect the launcher's `HOME`, `CODEX_HOME` and named volume mount. The configuration directory must exist and be writable by the container user. Avoid deleting or recreating authentication volumes before understanding where credentials are stored.

## Project blocked

The launcher runs only from a subdirectory of the projects root: `~/Desktop/Projects/` by default, or the directory in `PROJECTS_ROOT` if set. It refuses the root itself and anything outside it, including paths reached through a symlink. Linux filenames are case-sensitive; check with `echo "${PROJECTS_ROOT:-$HOME/Desktop/Projects}"` and `ls` that directory.

## Unknown launcher name

The launchers share one script, `launchers/agent-safe`, and choose the image from the name they were started with. Install it as `chatgpt-safe`, `claude-safe` or `opencode-safe` (or the deprecated `ollama-safe`); a copy under any other name, including `agent-safe`, refuses to start.

## Claude Code is out of date

The images disable Claude Code's auto-updater because the container filesystem is read-only. Rebuild the image to update (see the [Linux guide](linux.md)); your sign-in stays in the home volume.

## Network and hidden files

- `Could not apply the LAN filter` or `Cannot read the rootless dockerd PID`: the launcher needs `nsenter` (util-linux) and `iptables` on the host, and `$XDG_RUNTIME_DIR/docker.pid` from a running rootless dockerd. The launcher refuses to start rather than run without the filter.
- `... has IPv6 enabled` or `... exactly one IPv4 subnet`: the `agent-safe` network was created by hand with other options. Remove it while no agent is running (`docker network rm agent-safe`); the launcher recreates it.
- The agent can't reach a database or API on your LAN: this is intended. Run the service inside the container, or use a public or tunnelled endpoint.
- The app fails because `.env` is empty: the launcher printed which paths it hid. Expose one for a session with `AGENT_SAFE_SHOW=.env`, or better, give the project a development-only `.env` without real credentials and keep the real one elsewhere.
- Can't open the dev server from the browser: start with `AGENT_SAFE_PORTS=8000` and make the server listen on `0.0.0.0` inside the container.

## opencode-safe

- `Missing image(s)` or `No local models are installed`: run `opencode-safe --setup` (from the repository, or with `OPENCODE_SAFE_SRC` set). An ordinary launch never downloads.
- `started by an older launcher (without the cloud lock)`: a model server from the old `ollama-safe` is still running. Run `opencode-safe --stop` and start again.
- `opencode-safe --status` shows CPU only, or "no compatible GPUs": check that `/dev/kfd` and `/dev/dri/renderD*` are accessible to **your user** without group membership (see the GPU permissions section of the [opencode-safe guide](ollama.md)), and that the Ollama image's ROCm build supports your card. The server falls back to the CPU automatically when the GPU devices are missing.
- The model is slow and `PROCESSOR` in `--status` shows CPU: lower `OPENCODE_SAFE_CONTEXT`, run `opencode-safe --stop`, and start again; or use a smaller model.
- `opencode-safe needs Docker Engine 26 or newer`: older engines forward outside DNS lookups for containers on private networks, so the launcher refuses them. Upgrade Docker.
- A model is missing from `/models`: download it on the host with `opencode-safe --pull MODEL`. The agent cannot download models and has no internet.
- The proxy refuses a request (`… is not allowed`): `docker logs ollama-proxy` shows each refused method and path. Do not widen the allowlist without understanding why OpenCode needs the endpoint.
- `Cannot connect to the Docker daemon` after logging out or rebooting: enable lingering (`sudo loginctl enable-linger $USER`) so rootless `dockerd` keeps running without a login session.

## VM mode

- `Unable to find image '...-vm'`: build the VM layer for that launcher; see the [VM mode guide](vm.md).
- `AGENT_SAFE_KVM=1 needs /dev/kvm ...`: your user cannot open `/dev/kvm`. Run without `AGENT_SAFE_KVM` (software emulation), or review the device permissions yourself.
- Guest killed or the container exits under load: the guest's `--mem` plus the agent must fit `AGENT_SAFE_VM_MEMORY` (default `12g`).
- `mount: permission denied`: expected. Use `debugfs`, `mtools`, `mkfs.ext4 -d` or `xorriso`, as listed in the VM guide.

## Permission denied when running the launcher

```bash
ls -l ~/.local/bin/chatgpt-safe
chmod 700 ~/.local/bin/chatgpt-safe
```

## Storage review

```bash
docker system df -v
docker volume ls
```

Do not use broad volume cleanup commands without checking whether the volumes hold authentication or other persistent data.
