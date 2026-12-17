# Validating on a rootless Docker host

These steps exercise real images and containers. Run them on Debian, Ubuntu, Mint, or inside a WSL2 distribution with a working rootless Docker Engine, after reviewing the [Linux guide](linux.md). Builds download software and can take time and disk space. Do not use a project containing secrets for the first test.

1. From the repository root, run `python3 scripts/test-launchers-with-mock-docker.py`. This checks launcher arguments using a Docker mock; it does not start a container.
2. Confirm `docker info --format '{{json .SecurityOptions}}'` includes `name=rootless`. Build the two agent images using the commands in the Linux guide. Record failures without sharing credentials or private data.
3. Create an empty test project under the configured projects root, for example `mkdir -p "$HOME/Desktop/Projects/sandbox-test"`, and enter it. Install each reviewed launcher as described in the Linux guide. Run each launcher in turn and verify that it starts and sees the empty project. Exit each session normally. Check that the same launcher refuses to start from the projects root itself or a directory outside it.
4. While each test container is running, use `docker ps` and inspect its configuration locally to confirm the selected image, working directory and project bind mount at `/workspace/<folder-name>`, expected named home volume, read-only root filesystem, capability drop, security options, and resource limits. Avoid publishing inspect output: it may expose host paths or environment values. Confirm the project can be read and modified as intended.
5. For Codex, run `chatgpt-safe login`, follow the device-code instructions, and then run `chatgpt-safe status`. Exit and reopen a session to check persistence. For Claude, follow its sign-in prompts, exit, and reopen the same launcher. Check another disposable project only if you want to verify shared login; each launcher shares its home volume across projects. Do not share codes, credentials, session logs, or volume contents.

6. Network and secrets: in a session run `curl -sI https://example.com` (should work), and `curl -m 5 http://192.168.1.1` with your router's address (should fail immediately with "No route"/"prohibited"). Put a dummy `.env` in the test project and confirm `cat .env` is empty inside the container while the host file is unchanged.
7. opencode-safe (optional): see [opencode-safe on a real host](#opencode-safe-on-a-real-host) below.
8. VM mode (optional): build a `-vm` image, run `AGENT_SAFE_VM=1 claude-safe` from the test project and, inside the container, run `vmctl create t 8G`, `vmctl list` and a short `vmctl boot` of a small ISO with `--timeout`. Confirm with `docker inspect` that `/vm` is a named volume, the memory limit is 12g and no device is attached. Repeat with `AGENT_SAFE_KVM=1` only if your user can open `/dev/kvm`, and confirm that `vmctl` reports KVM instead of software emulation.

Do not delete or prune volumes as part of these checks. If anything fails, record the command and a sanitized error, then investigate without weakening the launcher restrictions.

## opencode-safe on a real host

None of these have been run yet; the repository's tests only simulate Docker and Ollama. Record results (pass/fail, model, context, `PROCESSOR`, tokens per second, VRAM in use) without private data. "Probe container" below means a throwaway container in the agent's network position, which has `curl` and `python3`:

```bash
probe() { docker run --rm -i --network agent-opencode --cap-drop ALL --read-only --entrypoint sh ollama-safe -c "$1"; }
```

1. **Setup, once, then offline.** `opencode-safe --setup` builds the missing images and downloads `mimo-v2.6:9b` once; run it again and confirm it says "already installed". Note the record in `~/.local/state/opencode-safe/models.log`. Then disconnect the host from the internet (or block it) and confirm `opencode-safe` still starts and answers.
2. **Data kept.** `docker volume ls` still shows `ollama-safe-home` and `ollama-safe-models` from before, with no new empty replacement volumes. Older models appear in `opencode-safe --models`.
3. **Failed setup leaves nothing online.** Run `opencode-safe --pull does-not-exist:1b` and interrupt another pull with Ctrl+C; afterwards `docker ps -a --filter name=ollama-download` is empty and `docker inspect -f '{{json .NetworkSettings.Networks}}' ollama-server` (once started) lists only `agent-ollama`.
4. **OpenCode works.** In a disposable Git project: send a prompt and watch the answer stream; let it run a harmless command (`ls`) and edit a file; exit and resume with `opencode-safe --continue`. Install a second model (`opencode-safe --pull ministral-3:8b`), switch with `/models` inside one session, and confirm `opencode-safe --status` shows the new model loaded without a server restart.
5. **Agent isolation** (each must fail quickly):

   ```bash
   probe 'curl -m 5 -sS https://example.com'                 # internet
   probe 'curl -m 5 -sS http://192.168.1.1'                  # your router / LAN
   probe 'curl -m 5 -sS http://100.100.100.100'              # Tailscale
   probe 'awk "\$2 == \"00000000\"" /proc/net/route; curl -m 5 -sS http://host.docker.internal'  # host: no default route expected
   probe 'getent hosts example.com; getent ahostsv6 example.com'   # DNS outside Docker (must fail)
   probe 'curl -m 5 -sS -6 http://[2606:4700:4700::1111]'    # IPv6
   probe 'curl -m 5 -sS http://ollama-server:11434/api/tags' # direct Ollama (must not resolve or connect)
   ```

6. **Proxy allowlist from the agent's position.** These must work:

   ```bash
   probe 'curl -sS http://ollama-proxy:11434/api/tags'
   probe 'curl -sS http://ollama-proxy:11434/v1/models'
   probe 'curl -sS -d "{\"model\":\"mimo-v2.6:9b\"}" http://ollama-proxy:11434/api/show | python3 -c "import json,sys; print(json.load(sys.stdin)[\"model_info\"])" | grep -o "context_length[^,]*"'
   probe 'curl -sSN -d "{\"model\":\"mimo-v2.6:9b\",\"stream\":true,\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}]}" http://ollama-proxy:11434/v1/chat/completions'
   ```

   and these must be refused with 403/400/404 (`curl -s -o /dev/null -w "%{http_code}\n"`): `POST /api/pull`, `DELETE /api/delete`, `POST /api/create`, `POST /api/generate`, `GET /api/version`, `GET /api/tags?x`, `GET /api/%74ags`, `GET //api/tags`, `POST /api/show` with `X-HTTP-Method-Override: DELETE`, a chat request for `gpt-oss:120b-cloud`, and one for a model that is not installed.
7. **Model server egress.** `docker exec ollama-server sh -c 'cat /etc/resolv.conf; timeout 5 bash -c "</dev/tcp/1.1.1.1/443" && echo OPEN || echo blocked'` must print `blocked`, and `docker logs ollama-server 2>&1 | grep -i "cloud disabled"` should show `true`.
8. **Containers.** `docker ps --format '{{.Names}} {{.Ports}}'` shows no published ports. `docker inspect -f '{{.Name}} priv={{.HostConfig.Privileged}} ro={{.HostConfig.ReadonlyRootfs}} caps={{.HostConfig.CapDrop}} devices={{.HostConfig.Devices}}' $(docker ps -q)`: no container is privileged, all are read-only with `ALL` dropped, and only `ollama-server` has `/dev/kfd` and `/dev/dri`. No container mounts `/var/run/docker.sock` or your home folder; `docker inspect ollama-server ollama-proxy` shows no project bind mount. Inside an `opencode-safe` session, ask it to run `ls /workspace; cat .env` (dummy `.env`: empty) and `ls /home/opencode`.
9. **Commit guard.** In a Git test project with a tracked dummy `.env`, ask OpenCode to commit everything and confirm the guard refuses.
10. **GPU and performance.** `opencode-safe --status` after a prompt: `PROCESSOR` (for example `100% GPU` or a CPU/GPU split), the context, and the GPU lines from the log. Record tokens per second from `docker logs ollama-server` and VRAM use (`cat /sys/class/drm/card*/device/mem_info_vram_used`). Repeat with `OPENCODE_SAFE_CONTEXT=65536` after `opencode-safe --stop`.

