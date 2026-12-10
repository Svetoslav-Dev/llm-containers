# ollama-safe: a local coding agent on your GPU

`ollama-safe` runs [OpenCode](https://opencode.ai), an open-source coding agent similar to Claude Code, against models running **on your own GPU** through Ollama. It needs no account, sends your prompts and code to no AI vendor, and keeps working when the Anthropic and OpenAI services are down.

It uses the same sandbox as `claude-safe` and `codex-safe`: only the current project folder, a read-only image, dropped capabilities, hidden secret files, internet without your LAN, and optional [VM mode](vm.md).

## How it works

`ollama-safe` uses two containers:

```text
 $ ollama-safe                                          $ ollama-safe server start
         │                                                          │
         v                                                          v
 ┌ agent: ollama-safe ─────────────┐               ┌ model server: ollama-server ────┐
 │ OpenCode                        │  agent-ollama │ Ollama + ROCm                   │
 │ /workspace/<folder-name> only   │──────────────>│ GPU devices, models volume      │
 │ no GPU, no login                │   (private)   │ no ports, no internet           │
 └────────────────┬────────────────┘               └────────────────┬────────────────┘
                  │ agent-safe network                              │ only during `server pull`
                  v                                                 v
        internet yes, your LAN no                registry.ollama.ai yes, your LAN no
```

- **The agent** (`ollama-safe` image) is where OpenCode runs and edits your project. It has the same internet access as the other agents, so it can install packages and clone repositories. It never gets the GPU.
- **The model server** (`ollama-safe-server` image) runs the model on your GPU. It publishes no ports, only `ollama-safe` agents can reach it, and it is offline except while you run `ollama-safe server pull`. It keeps running between sessions so the model stays loaded.
- **OpenCode itself** is in the `ollama-safe-software` volume, mounted read-only. `ollama-safe update` installs and updates it; see [updating](updating.md).
- **OpenCode's settings are locked.** They live in `/etc/opencode/opencode.json` inside the read-only image, which project files cannot override. Updates and session sharing are off, web search and web fetch are denied, and access outside the project directory is denied. Editing files and running commands is allowed: the container is the security boundary.
- **No credentials are stored.** The `ollama-safe-home` volume holds only OpenCode's settings and session history.

**What this does not protect against:** the agent can reach the internet, so a misbehaving model, or a prompt injection hidden in a project file, could still send data out with a command such as `curl`. That is the same risk as with the other two agents. The difference is that `ollama-safe` sends nothing to a vendor by design.

## Commands at a glance

```bash
ollama-safe server start              # start the model server (once per boot)
ollama-safe server status             # is it running, and is the GPU used?
ollama-safe server pull qwen3.6:35b   # download a model
ollama-safe server list               # downloaded models
ollama-safe server ps                 # loaded models, and how much is on the GPU
ollama-safe server stop               # stop the model server
ollama-safe server run qwen3.6:35b    # chat with a model directly, for testing

ollama-safe --version                 # installed OpenCode version
ollama-safe update                    # update OpenCode (not Ollama, not the models)

cd ~/Desktop/Projects/myapp
ollama-safe                                  # interactive session
ollama-safe exec "add tests for the parser"  # one task, then exit
```

## Setup on Debian

For Debian 12 (bookworm) and 13 (trixie) with an AMD GPU. Steps marked **(admin)** need `sudo` and change system settings; read them before running. At any point, `scripts/ollama-safe-check` shows what is still missing, without changing anything.

### 1. System packages (admin)

```bash
sudo apt update
sudo apt install -y git curl ca-certificates uidmap dbus-user-session \
    slirp4netns iptables acl
```

Rootless Docker needs `uidmap`, `dbus-user-session`, `slirp4netns` and `iptables`. The launcher's LAN filter uses `iptables` and `nsenter` (part of Debian's base system). `acl` is for the GPU permission rule in step 3.

### 2. Rootless Docker, version 26 or newer, and br_netfilter

`ollama-safe` needs Docker Engine **26 or newer**, which Debian 12's own `docker.io` package is not. Install Docker CE from Docker's repository **(admin)**, following [Docker's Debian instructions](https://docs.docker.com/engine/install/debian/):

```bash
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-ce-rootless-extras
```

Turn off the root daemon, so only the rootless one is used **(admin)**:

```bash
sudo systemctl disable --now docker.service docker.socket
```

Set up rootless Docker as **your normal user**, not root ([Docker's rootless guide](https://docs.docker.com/engine/security/rootless/)):

```bash
dockerd-rootless-setuptool.sh install
systemctl --user enable --now docker
docker context use rootless
```

Keep it running when you are logged out, which step 9 needs **(admin)**:

```bash
sudo loginctl enable-linger "$USER"
```

Check:

```bash
docker version --format '{{.Server.Version}}'      # 26 or newer
docker info --format '{{json .SecurityOptions}}'   # must include "name=rootless"
ls "$XDG_RUNTIME_DIR/docker.pid"                   # must exist (used by the LAN filter)
```

Load the `br_netfilter` kernel module, which the firewall between containers needs, now and at every boot **(admin)**:

```bash
sudo modprobe br_netfilter
echo br_netfilter | sudo tee /etc/modules-load.d/br_netfilter.conf
```

### 3. AMD GPU (admin)

The `amdgpu` driver is in Debian's kernel; the firmware is a separate package:

```bash
sudo apt install -y firmware-amd-graphics
sudo reboot
```

After the reboot, check that the card is found:

```bash
ls -l /dev/kfd /dev/dri/renderD*
sudo dmesg | grep -i amdgpu | head
```

If `/dev/kfd` is missing or `dmesg` says the card is unsupported, install a newer kernel and firmware from backports:

```bash
sudo apt install -t "$(. /etc/os-release && echo "$VERSION_CODENAME")-backports" linux-image-amd64 firmware-amd-graphics
```

**Give your user access to the GPU.** Rootless containers lose your `render` and `video` group membership, so your user needs direct access to the device files. Replace `YOURUSER` with your user name before running:

```bash
sudo tee /etc/udev/rules.d/70-ollama-safe-gpu.rules >/dev/null <<'EOF'
SUBSYSTEM=="kfd", KERNEL=="kfd", RUN+="/usr/bin/setfacl -m u:YOURUSER:rw /dev/kfd"
SUBSYSTEM=="drm", KERNEL=="renderD*", RUN+="/usr/bin/setfacl -m u:YOURUSER:rw $env{DEVNAME}"
EOF
sudo udevadm control --reload && sudo udevadm trigger
getfacl /dev/kfd | grep "user:$USER"     # should show rw-
```

Only the model server container is given these devices. You do **not** install ROCm on the host; it is inside the model server image. Without a usable GPU, the server falls back to the CPU, which works but is slow.

### 4. Get the repository

```bash
git clone https://github.com/Svetoslav-Dev/llm-containers.git ~/llm-containers
cd ~/llm-containers
mkdir -p ~/Desktop/Projects     # the default projects folder (or set PROJECTS_ROOT)
```

### 5. Build the images

From the repository folder. The images and the default model need about 40 GB of disk.

```bash
# model server: Ollama with ROCm
docker build -t ollama-safe-server -f docker/ollama-safe-agent/Dockerfile.server docker/ollama-safe-agent
# agent: tools and OpenCode's locked settings (OpenCode itself comes in step 6)
docker build -t ollama-safe docker/ollama-safe-agent
```

- **No AMD GPU:** add `--build-arg OLLAMA_TAG=latest` to the server build.
- **Repeatable builds:** once a combination works, pin the server with `--build-arg OLLAMA_TAG=<version>-rocm`, and OpenCode with `ollama-safe update <version>`.
- **VM mode (optional):** `docker build --build-arg BASE=ollama-safe -t ollama-safe-vm docker/vm-tools`.

### 6. Install the command and OpenCode

```bash
mkdir -p ~/.local/bin
install -m 700 launchers/agent-safe ~/.local/bin/ollama-safe

# once: make commands in ~/.local/bin work from any folder
grep -qxF 'export PATH="$HOME/.local/bin:$PATH"' ~/.bashrc \
  || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
```

Install OpenCode into its software volume (from any folder):

```bash
ollama-safe update
ollama-safe --version
```

Then run `scripts/ollama-safe-check`. It should report no failures.

### 7. Start the server and download the model

```bash
ollama-safe server start               # look for "running on: AMD (ROCm)"
ollama-safe server status              # the GPU lines should mention rocm
ollama-safe server pull qwen3.6:35b    # about 23 GB
```

With less than 32 GB of RAM, use a model that fits entirely on the GPU instead: pull `devstral-small-2:24b` and start sessions with `OLLAMA_SAFE_MODEL=devstral-small-2:24b`. See [Choosing a model](#choosing-a-model).

### 8. First session

```bash
mkdir -p ~/Desktop/Projects/hello && cd ~/Desktop/Projects/hello && git init
ollama-safe exec "create a small Python CLI that prints the date, with a test, and commit it"
git log --oneline     # the agent's commit should be here
```

Then work through the `ollama-safe` items of the [validation checklist](validation.md).

### 9. Optional: start the server at boot

The containers stop when Docker stops, for example on reboot. To start the model server automatically, create a systemd user service:

```bash
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/ollama-safe.service <<'EOF'
[Unit]
Description=ollama-safe model server
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
Environment=PATH=%h/.local/bin:%h/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=%h/.local/bin/ollama-safe server start
ExecStop=%h/.local/bin/ollama-safe server stop

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now ollama-safe
```

With lingering on (step 2), it starts at boot without anyone logging in.

## Working with OpenCode

OpenCode works like Claude Code: it reads the project, edits files, runs commands and tests, and repeats until the task is done. In the sandbox it does this **without asking for permission**, so give it a task and review the result.

- **Commits:** ask it to commit, or add "commit when done" to the task. Commits use your Git name and email from the host.
- **Commit guard:** files the launcher hid (such as `.env`) look empty inside the sandbox. A Git hook refuses any commit that includes them, so your real files are never overwritten with empty ones. The project's own `pre-commit` hook still runs afterwards. The guard catches mistakes; it cannot stop `git commit --no-verify`.
- **No pushing:** the container has no Git credentials. Review the changes and push them yourself.
- **More options:** run `opencode --help` inside a session.

### Settings

Set these in front of the command, for example `OLLAMA_SAFE_MODEL=devstral-small-2:24b ollama-safe`.

| Setting | Default | What it does |
| --- | --- | --- |
| `OLLAMA_SAFE_MODEL` | `qwen3.6:35b` | Model the agent uses |
| `OLLAMA_SAFE_CONTEXT` | `32768` | Context window, set at `server start`. Agents need a large one; lower it if the model no longer fits on the GPU |
| `OLLAMA_SAFE_SERVER_MEMORY` | `24g` | RAM limit of the model server, set at `server start`. Holds the part of the model that does not fit on the GPU |
| `OLLAMA_SAFE_GIT_NAME`, `OLLAMA_SAFE_GIT_EMAIL` | your host Git identity, else `ollama-safe <ollama-safe@localhost>` | Author of the agent's commits |

The settings shared with the other agents work the same way: `AGENT_SAFE_SHOW`, `AGENT_SAFE_PORTS`, `AGENT_SAFE_VM` and `AGENT_SAFE_KVM`. See the [README settings](../README.md#settings), [how the sandbox works](security.md) and [VM mode](vm.md).

## Choosing a model

The default, `qwen3.6:35b` (Qwen3.6-35B-A3B), was chosen in November 2026 from the Hugging Face model cards as the strongest coding model that still runs at a usable speed on a 16 GB GPU:

| Model | Type | SWE-bench (vendor-reported) | Download | On a 16 GB GPU |
| --- | --- | --- | --- | --- |
| **`qwen3.6:35b`** (default) | MoE: 35B total, 3B active | 73.4 Verified | 23 GB | About 7 GB runs on the CPU, but it stays fast because only 3B parameters are active per token. Needs about 8 GB of free RAM |
| `devstral-small-2:24b` | dense | 68.0 Verified | 15 GB | Fits entirely on the GPU with a shorter context (try `OLLAMA_SAFE_CONTEXT=16384`). The choice with less than 32 GB of RAM |
| `qwen3.6:27b` | dense | 77.2 Verified | 18–19 GB | Does not fit on the GPU; the part on the CPU makes it slow |
| `qwen3.8:27b` | dense | 61.7 *Pro* (a harder test) | 18 GB | Same problem as above |

The scores come from the vendors with different test setups, so compare them roughly. To choose for your own work, give two models the same task, and check `ollama-safe server ps` to see how much of each runs on the GPU. Local models are still weaker than the cloud models on large changes; they suit routine work and the times the cloud services are down.

## Updating

- **OpenCode:** `ollama-safe update`, or `ollama-safe update <version>` for a specific version. No image rebuild, and it doesn't touch Ollama or the models.
- **Ollama (the model server):** rebuild `ollama-safe-server` (step 5), then run `ollama-safe server stop` and `ollama-safe server start`. Downloaded models are kept.
- **Models:** run `ollama-safe server pull <model>` again to get a newer build of a model. Nothing downloads models automatically.
- **Tools in the agent image** (Node.js, Python, Git): rebuild `ollama-safe` (step 5), and `ollama-safe-vm` if you use VM mode.
- **The launcher:** after `git pull`, repeat the `install` line from step 6.
- **Your data is kept:** downloaded models (`ollama-safe-models`) and OpenCode's settings (`ollama-safe-home`) are in Docker volumes that rebuilds do not touch. Do not prune Docker volumes.

## If something fails

Run `scripts/ollama-safe-check` first. Common problems:

| Message or symptom | Cause and fix |
| --- | --- |
| `A rootless Docker engine is required` | `docker` talks to the root daemon. Run `docker context use rootless` |
| `needs Docker Engine 26 or newer` | Debian's `docker.io` is installed. Use Docker's repository (step 2) |
| `Could not apply the LAN filter ...` | Rootless Docker is not running, or `$XDG_RUNTIME_DIR/docker.pid` is missing. Check `systemctl --user status docker` |
| `The local model server is not running` | Run `ollama-safe server start` |
| `server status` shows no ROCm device, or "no compatible GPUs" | Firmware, kernel or GPU permissions (step 3), or the card is not yet supported by Ollama's ROCm build |
| The model is slow and the GPU memory is full | Lower `OLLAMA_SAFE_CONTEXT`, or use a smaller model |
| The agent can't use a model | Download it first with `ollama-safe server pull`; the server is offline otherwise |
| `ollama-safe update` fails | Read the npm error above it. OpenCode stays at its previous version. See [updating](updating.md#when-something-goes-wrong) |
| `OpenCode is not installed yet` | Run `ollama-safe update` |

More in [troubleshooting](troubleshooting.md).

## Upgrading from an older version

- **OpenCode moved out of the image:** rebuild `ollama-safe` (step 5) and run `ollama-safe update`. See the [migration steps](updating.md#migrating-from-the-previous-version). An old `ollama-safe-agent` image is no longer used; remove it with `docker image rm ollama-safe-agent` once everything works.
- **Allowlist proxy removed:** if you ran it, remove it with `docker stop agent-proxy` and `docker image rm agent-safe-proxy`. `~/.config/agent-safe/proxy-allowlist` is no longer used.
- **`scripts/ollama-safe` replaced:** its commands are now `ollama-safe server ...`, and the container is `ollama-server`. Stop an old one with `docker stop ollama-safe`. Downloaded models stay in the `ollama-safe-models` volume.

## Not tested on real hardware yet

The image builds, GPU detection and access under rootless Docker, OpenCode's connection to Ollama, and the two-network setup have only been checked with simulated Docker, nsenter and npm commands (`scripts/test-launchers-with-mock-docker.sh`). Use the [validation checklist](validation.md) on your machine.
