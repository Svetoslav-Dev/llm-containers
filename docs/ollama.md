# opencode-safe: an offline coding agent on your GPU

`opencode-safe` runs [OpenCode](https://opencode.ai), an open-source coding agent similar to Claude Code, against models running **on your own GPU** through Ollama. It needs no account, sends your prompts and code to no AI vendor, and keeps working when the Anthropic and OpenAI services are down. At runtime neither the agent nor the model server has internet access.

It uses the same sandbox as `claude-safe` and `chatgpt-safe` (only the current project folder, a read-only image, dropped capabilities, hidden secret files, optional [VM mode](vm.md)), but with **no network access except to the inference proxy**.

`ollama-safe` is the old name of this command. It still works, prints a deprecation note, and uses the same images, models, sessions and settings.

## How it works

```text
 Host launcher (trusted; management only on the host)
   opencode-safe --setup / --pull / --remove / --models / --status / --stop
      │
      ├── agent container (OpenCode)              project folder + ollama-safe-home volume
      │        │                                  no GPU, no login, no internet
      │        │ agent-opencode (private network: no internet, LAN, host, Tailscale)
      │        v
      ├── ollama-proxy (inference proxy)          exact allowlist, local models only
      │        │                                  no ports, runs as nobody
      │        │ agent-ollama (private network)
      │        v
      ├── ollama-server (Ollama)                  ollama-safe-models volume + AMD GPU
      │                                           OLLAMA_NO_CLOUD=1, no ports
      │
      └── ollama-download (only during --setup / --pull)
               same models volume, model server stopped meanwhile
               agent-safe network: internet yes, LAN no; the agent never joins it
```

- **The agent** (image `ollama-safe`) runs OpenCode in `/workspace/<folder-name>`. Its only network is `agent-opencode`, where the only service is the proxy. It cannot reach the model server directly, the internet, your LAN, Tailscale, the host or Docker's gateway. It never gets the GPU.
- **The inference proxy** (image `ollama-safe-proxy`, container `ollama-proxy`) is a small Python program using only the standard library ([`docker/ollama-safe-agent/proxy/inference-proxy.py`](../docker/ollama-safe-agent/proxy/inference-proxy.py)). It is the only container on both private networks, it runs as `nobody` with a read-only filesystem and IP forwarding off, and it forwards only these requests:

  | Method | Path | Why OpenCode 2.6.1 needs it |
  | --- | --- | --- |
  | `GET` | `/api/tags` | Model discovery (cloud and remote models are removed from the list) |
  | `POST` | `/api/show` | Capabilities (completion, tools) and context length (rewritten to the server's real context) |
  | `GET` | `/v1/models` | OpenAI-compatible discovery (filtered to local models) |
  | `POST` | `/v1/chat/completions` | Inference, streamed through |

  Everything else is refused before it reaches Ollama: model pull, push, create, copy and delete, `/api/chat`, `/api/generate`, other methods, query strings, percent-encoded or doubled slashes, absolute URLs, method-override headers, chunked or oversized bodies, and any model that is not installed locally or is a cloud model (`…-cloud`, `…:cloud`, or listed with a remote host). Requests name the model; the upstream is fixed. Two inference requests run at a time.
- **The model server** (image `ollama-safe-server`, container `ollama-server`) is the only container with the GPU. It is only on `agent-ollama`, runs with `OLLAMA_NO_CLOUD=1` (Ollama's documented switch for cloud models and web search), keeps at most one model loaded, and publishes no ports. It keeps running between sessions so the model stays loaded.
- **Downloads** run in a separate, short-lived container (`ollama-download`) with the same models volume. The launcher stops the model server and the proxy first, so only one Ollama writes to the volume, and removes the download container afterwards, also when the download fails or is interrupted. The model server itself is never connected to the internet.
- **OpenCode's settings are locked.** They live in `/etc/opencode/opencode.json`, OpenCode's system configuration, which outranks user and project files. It points the `ollama` provider at the proxy and uses OpenCode's `policies` to deny every other provider, `/connect` integrations, web search, MCP servers and remote pairing. Updates and sharing are off. Editing files and running commands is allowed; a few destructive shell commands (`rm -r…`, `rm -f…`, `git reset --hard`, `git clean`, `git checkout --`, `git push`) ask first. These are conveniences: **the containers and networks are the security boundary**, not OpenCode's permissions.
- **No credentials are stored.** The `ollama-safe-home` volume holds OpenCode's settings, logs and its session database (`~/.local/share/opencode/opencode.db`).

**What this does not protect against:** a misbehaving model or a prompt injection in a project file can still damage the project itself (the agent may edit and delete files there), and code the agent runs has the agent's access. Model output and project contents are untrusted. See also [residual risks](#residual-risks).

## Commands at a glance

```bash
opencode-safe --setup                     # once: build missing images, download mimo-v2.6:9b
opencode-safe --setup --model gemma4:12b  # the same with another model instead

cd ~/Desktop/Projects/myapp
opencode-safe                             # interactive OpenCode session (offline)
opencode-safe exec "add tests for the parser"  # one task, then exit
opencode-safe --continue                  # any other arguments go to OpenCode

opencode-safe --pull qwen3:14b            # download another model (temporarily online)
opencode-safe --models                    # installed models, with IDs (digests)
opencode-safe --remove qwen3:14b          # delete a model (asks; --yes to skip the question)
opencode-safe --status                    # server, proxy, GPU detection, loaded models
opencode-safe --stop                      # stop the proxy and the model server
opencode-safe --safe-help                 # this list
```

Management options are recognized only as the **first** argument; everything else, including `--help` and `--model`, is passed to OpenCode. An ordinary launch never downloads anything: if setup is missing it stops and tells you to run `opencode-safe --setup`. It starts the model server and proxy if they are not running.

Inside OpenCode, `/models` lists every downloaded model with the completion capability and switches the current session to it. Ollama loads the new model on demand; nothing restarts. New sessions start with the default model (`mimo-v2.6:9b`, or `OPENCODE_SAFE_MODEL`) when it is installed, otherwise OpenCode picks an installed one. A session keeps the model you selected for it.

## Setup on Debian

For Debian 12 (bookworm) and 13 (trixie) with an AMD GPU; it also works without a GPU (slowly, on the CPU). Steps marked **(admin)** need `sudo` and change system settings; read them before running. At any point, `scripts/opencode-safe-check` shows what is still missing, without changing anything.

### 1. System packages (admin)

```bash
sudo apt update
sudo apt install -y git curl ca-certificates uidmap dbus-user-session \
    slirp4netns iptables acl
```

Rootless Docker needs `uidmap`, `dbus-user-session`, `slirp4netns` and `iptables`. The launcher's network filter uses `iptables` and `nsenter` (part of Debian's base system). `acl` is for the GPU permission rule in step 3.

### 2. Rootless Docker, version 26 or newer

`opencode-safe` needs Docker Engine **26 or newer**: older engines forward outside DNS lookups for containers on private networks. Debian 12's own `docker.io` package is too old. Install Docker CE from Docker's repository **(admin)**, following [Docker's Debian instructions](https://docs.docker.com/engine/install/debian/):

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

Keep it running when you are logged out **(admin)**:

```bash
sudo loginctl enable-linger "$USER"
```

Check:

```bash
docker version --format '{{.Server.Version}}'      # 26 or newer
docker info --format '{{json .SecurityOptions}}'   # must include "name=rootless"
ls "$XDG_RUNTIME_DIR/docker.pid"                   # must exist (used by the network filter)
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

If `/dev/kfd` is missing or `dmesg` says the card is unsupported (the RX 9060 XT is a recent RDNA 4 card, `gfx1200`), install a newer kernel and firmware from backports:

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
git clone <your-repo-url> ~/dev-sandbox-configs
cd ~/dev-sandbox-configs
mkdir -p ~/Desktop/Projects     # the default projects folder (or set PROJECTS_ROOT)
```

### 5. Install the command

```bash
mkdir -p ~/.local/bin
install -m 700 launchers/agent-safe ~/.local/bin/opencode-safe
# optional, for old scripts: the deprecated name
# install -m 700 launchers/agent-safe ~/.local/bin/ollama-safe

# once: make commands in ~/.local/bin work from any folder
grep -qxF 'export PATH="$HOME/.local/bin:$PATH"' ~/.bashrc \
  || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
```

### 6. Set up: build the images and download the default model

From the repository folder (so `--setup` finds the Dockerfiles), or with `OPENCODE_SAFE_SRC=~/dev-sandbox-configs` set:

```bash
cd ~/dev-sandbox-configs
OPENCODE_SAFE_SRC="$PWD" opencode-safe --setup
```

This builds the three images that are missing (`ollama-safe-server` with ROCm, or the CPU build when no GPU is found; `ollama-safe-proxy`; `ollama-safe`), creates the networks, starts the model server offline, and downloads `mimo-v2.6:9b` (about 7 GB) **once**. Running `--setup` again skips the download when the model is installed. It records the model ID and Ollama version in `~/.local/state/opencode-safe/models.log`. The images and the default model need about 25 GB of disk.

Then run `scripts/opencode-safe-check`. It should report no failures.

To build the images by hand instead:

```bash
docker build -t ollama-safe-server -f docker/ollama-safe-agent/Dockerfile.server docker/ollama-safe-agent
docker build -t ollama-safe-proxy  -f docker/ollama-safe-agent/Dockerfile.proxy  docker/ollama-safe-agent
docker build -t ollama-safe docker/ollama-safe-agent
```

- **No AMD GPU:** add `--build-arg OLLAMA_TAG=0.40.23` to the server build (the launcher's `--setup` does this automatically when `/dev/kfd` is missing).
- **Pinned versions:** OpenCode `2.6.1` (`OPENCODE_VERSION`) and Ollama `0.40.23` (`OLLAMA_TAG`). The OpenCode configuration and the proxy allowlist were written against these releases. After changing either, check the [validation checklist](validation.md) again.
- **VM mode (optional):** `docker build --build-arg BASE=ollama-safe -t ollama-safe-vm docker/vm-tools`.

### 7. First session

```bash
mkdir -p ~/Desktop/Projects/hello && cd ~/Desktop/Projects/hello && git init
opencode-safe exec "create a small Python CLI that prints the date, with a test, and commit it"
git log --oneline     # the agent's commit should be here
opencode-safe --status   # PROCESSOR shows how much of the model is on the GPU
```

Then work through the `opencode-safe` items of the [validation checklist](validation.md).

### 8. Optional: start the model server at boot

The containers stop when Docker stops, for example on reboot. `opencode-safe` starts them again on the next launch, which takes a few seconds plus the model load time. To keep the model server warm from boot, create a systemd user service:

```bash
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/opencode-safe.service <<'EOF'
[Unit]
Description=opencode-safe model server and inference proxy
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
Environment=PATH=%h/.local/bin:%h/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=%h/.local/bin/opencode-safe --models
ExecStop=%h/.local/bin/opencode-safe --stop

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now opencode-safe
```

(`--models` starts the server and proxy if needed and lists the models.) If you had an `ollama-safe.service` from the old instructions, replace it with this one: `systemctl --user disable --now ollama-safe`.

## Working with OpenCode

OpenCode works like Claude Code: it reads the project, edits files, runs commands and tests, and repeats until the task is done. In the sandbox it does most of this **without asking**, so give it a task and review the result.

- **Switching models:** type `/models` and choose. Only downloaded, local models with the completion capability are listed. Download more with `opencode-safe --pull` on the host.
- **Sessions:** sessions are stored in the `ollama-safe-home` volume and survive restarts and image upgrades. Continue the last one with `opencode-safe --continue`, or pick one inside OpenCode. **The volume is shared by all projects**, so session history from one project is visible from another project's sessions; there is no per-project isolation of history.
- **Commits:** ask it to commit, or add "commit when done" to the task. Commits use your Git name and email from the host.
- **Commit guard:** files the launcher hid (such as `.env`) look empty inside the sandbox. A Git hook refuses any commit that includes them, so your real files are never overwritten with empty ones. The project's own `pre-commit` hook still runs afterwards. The guard catches mistakes; it cannot stop `git commit --no-verify`.
- **No internet:** `npm install`, `pip install`, `git clone`, `git push` and web lookups do not work inside the session. Install dependencies on the host (or with `claude-safe`/`chatgpt-safe`) before starting, and push yourself.
- **Not root on your machine:** OpenCode runs as the container's root user, which rootless Docker maps to **your own unprivileged user** with every capability dropped and no privilege escalation. A non-root container user would map to a different host ID and could not edit your project files.

### Settings

Set these in front of the command, for example `OPENCODE_SAFE_MODEL=ministral-3:8b opencode-safe`. The old `OLLAMA_SAFE_*` names still work.

| Setting | Default | What it does |
| --- | --- | --- |
| `OPENCODE_SAFE_MODEL` | `mimo-v2.6:9b` | Default model for new sessions, and the model `--setup` downloads |
| `OPENCODE_SAFE_CONTEXT` | `32768` | Context window in tokens (2048–262144). Applied when the model server starts; the proxy reports the same value to OpenCode. Run `opencode-safe --stop` to change it |
| `OPENCODE_SAFE_SERVER_MEMORY` | `24g` | RAM limit of the model server. Holds the part of the model that does not fit on the GPU |
| `OPENCODE_SAFE_GIT_NAME`, `OPENCODE_SAFE_GIT_EMAIL` | your host Git identity, else `opencode-safe <opencode-safe@localhost>` | Author of the agent's commits |
| `OPENCODE_SAFE_SRC` | the checkout the launcher runs from | Where `--setup` finds the Dockerfiles |

The shared settings `AGENT_SAFE_SHOW`, `AGENT_SAFE_VM` and `AGENT_SAFE_KVM` work as for the other agents ([README](../README.md), [VM mode](vm.md)). `AGENT_SAFE_PORTS` is refused: `opencode-safe` publishes no ports.

## Models and performance

| Model | Params | Download | Context (model max) | Notes |
| --- | --- | --- | --- | --- |
| **`mimo-v2.6:9b`** (default) | 9B | 6.6–8.7 GB | 256K | Xiaomi's code and agent model, fine-tuned from Qwen3.5-9B. Vendor-reported SWE-bench Verified 61.1, Terminal-Bench 2.1 37.1. Fits fully on a 16 GB GPU |
| `qwen3.5:9b` | 9B | 6.6–7.6 GB | 256K | MiMo's base model (SWE-bench Verified 60.0, Terminal-Bench 2.1 27.0, as reported by Xiaomi) |
| `gemma4:12b` | 12B | 7.7–8 GB | 256K | Google; tools and reasoning. A non-Chinese alternative; no agent-coding scores published |
| `ministral-3:8b` / `ministral-3:14b` | 8B / 14B | 6.0 / 9.1 GB | 256K | Mistral (France); general edge model, LiveCodeBench 61.6 / 64.6, no agent-coding scores published |
| `gpt-oss:20b` | 21B | 14 GB | 128K | OpenAI's reasoning model with tool calling; may not fit fully on 16 GB with a long context |

Sizes, capabilities and scores are from the [Ollama library](https://ollama.com/library) and the vendors' Hugging Face model cards (checked December 2026); none has been measured with OpenCode on this setup. `--setup` downloads only the default model; pull others with `opencode-safe --pull` and switch with `/models`. Check how much of a model runs on the GPU with `opencode-safe --status` (the `PROCESSOR` column, for example `100% GPU` or `23%/77% CPU/GPU`).

**Context length.** The default of 32768 tokens fits comfortably on a 16 GB GPU with a 9B model. A coding agent needs a long context: OpenCode's instructions and tool definitions take a sizeable part of it, and analysing a repository needs more (Ollama recommends 64K or more for OpenCode). Larger models may need a shorter one. To change it:

```bash
echo 'export OPENCODE_SAFE_CONTEXT=65536' >> ~/.bashrc && source ~/.bashrc
opencode-safe --stop
opencode-safe --models      # starts the server with the new context
opencode-safe exec "summarize this repository"
opencode-safe --status      # is the model still on the GPU?
```

Keep the setting in your shell profile: a running server keeps its context, and a launch with a different value only warns and uses the running one.

The server sets `OLLAMA_CONTEXT_LENGTH`, uses flash attention and an 8-bit KV cache, and the proxy rewrites the context length that `/api/show` reports, so OpenCode compacts the conversation before Ollama would silently truncate it. Record your measurements (model, context, `PROCESSOR`, tokens per second) in the validation checklist; nothing here has been benchmarked yet.

**Errors you may see:** a model that is not installed (`not installed locally; install it on the host with: opencode-safe --pull …`), a cloud model (`is not a local model`), insufficient memory (Ollama's `model requires more system memory`: lower the context, raise `OPENCODE_SAFE_SERVER_MEMORY` or use a smaller model), and CPU fallback (the launcher says "running on the CPU" at start, and `--status` shows `100% CPU`). A cloud model is never substituted.

## Upgrading

- **Your data is kept.** Models (`ollama-safe-models`) and OpenCode's settings and sessions (`ollama-safe-home`) are Docker volumes that rebuilds and upgrades do not touch. The launcher never deletes volumes; do not prune Docker volumes.
- **Launcher:** after `git pull`, run `install -m 700 launchers/agent-safe ~/.local/bin/opencode-safe` again (and for `ollama-safe` if you keep the old name).
- **Images:** `OPENCODE_SAFE_SRC="$PWD" opencode-safe --setup --rebuild` rebuilds all three images and restarts the model server on the next launch. New agent sessions use the new agent image automatically.
- **Rollback:** check out the previous commit, reinstall the launcher, and run `--setup --rebuild` again. Images are rebuilt from the pinned versions in the Dockerfiles; volumes stay as they are. OpenCode's session database may have been migrated by a newer version; back up the volume before upgrading if you need to roll back:

  ```bash
  docker run --rm --network none -v ollama-safe-home:/data:ro -v "$PWD":/backup debian:bookworm-slim \
    tar -C /data -czf /backup/ollama-safe-home.tgz .
  ```

### Upgrading from ollama-safe

- **Same data:** `opencode-safe` uses the same `ollama-safe-home` and `ollama-safe-models` volumes, the same image names and the same VM volumes (`ollama-safe-vm-…`). Nothing is migrated or deleted.
- **Stop the old server once:** a model server started by the old launcher has no cloud lock and is refused. Run `opencode-safe --stop` (or `docker stop ollama-server`).
- **Build the proxy image:** run `opencode-safe --setup` (it builds only what is missing). Rebuild the agent and server images too, to get the pinned OpenCode 2.6.1 and Ollama 0.40.23: `--setup --rebuild`.
- **No internet in the agent any more:** the old `ollama-safe` agent had LAN-filtered internet access. `opencode-safe` has none.
- **Commands:** `ollama-safe server start|stop|status|ps|list|pull` still work and map to the new options; `server run` is gone.
- **Default model:** now `mimo-v2.6:9b` (was `qwen3.6:35b`). Existing models stay installed and appear in `/models`; set `OPENCODE_SAFE_MODEL=qwen3.6:35b` to keep the old default. Default context stays 32768.

## If something fails

Run `scripts/opencode-safe-check` first. Common problems:

| Message or symptom | Cause and fix |
| --- | --- |
| `A rootless Docker engine is required` | `docker` talks to the root daemon. Run `docker context use rootless` |
| `needs Docker Engine 26 or newer` | Debian's `docker.io` is installed. Use Docker's repository (step 2) |
| `Cannot read the rootless dockerd PID` | Rootless Docker is not running. Check `systemctl --user status docker` |
| `Missing image(s)` or `No local models are installed` | Run `opencode-safe --setup` |
| `started by an older launcher` | Run `opencode-safe --stop`, then start again |
| `--status` shows no ROCm device, or "no compatible GPUs" | Firmware, kernel or GPU permissions (step 3), or the card is not yet supported by Ollama's ROCm build |
| The model is slow and `PROCESSOR` shows CPU | Lower `OPENCODE_SAFE_CONTEXT`, or use a smaller model |
| `/models` is empty or lacks a model | Download it with `opencode-safe --pull`; embedding-only and cloud models are not listed |
| OpenCode reports `… is not allowed` from the proxy | OpenCode used an endpoint outside the allowlist (for example after an upgrade). See `docker logs ollama-proxy`; extend the allowlist only after reviewing why |
| Download fails | Check the name on [ollama.com/library](https://ollama.com/library), your connection and free disk space. The model server stays offline either way |

More in [troubleshooting](troubleshooting.md).

## Residual risks

- **Not validated on real hardware yet.** Image builds, OpenCode 2.6.1 against the proxy, `/models` switching, session resume, GPU use under rootless Docker and the network isolation have only been checked with simulated Docker (`scripts/test-launchers-with-mock-docker.py`) and a fake Ollama (`scripts/test-inference-proxy.py`). Use the [validation checklist](validation.md).
- **Agents share the private network.** Several `opencode-safe` sessions are on the same `agent-opencode` network and can reach each other's open ports.
- **Plugins and skills from the project** are not blocked by OpenCode policy (a blanket plugin deny could also disable OpenCode's built-in Ollama discovery). Without network access they cannot be downloaded, but a plugin committed into the project would run inside the sandbox.
- **Proxy and Ollama bugs:** the proxy limits what reaches Ollama, but a vulnerability in Ollama's handling of the allowed requests, or in the GPU driver, remains reachable.
- **Shared history:** all projects share one session database (see [Working with OpenCode](#working-with-opencode)).
