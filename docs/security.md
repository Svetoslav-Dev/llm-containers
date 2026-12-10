# How the sandbox works

Every launch of `claude-safe`, `codex-safe` or `ollama-safe` puts four layers between the agent and your machine:

1. **Rootless Docker.** The Docker daemon runs as your ordinary user inside a user namespace, so "root" in a container is your unprivileged user on the host, not real root.
2. **Container restrictions.** Read-only image, all Linux capabilities dropped, `no-new-privileges`, and memory and process limits.
3. **Minimal mounts.** Only the current project folder, the agent's own login volume and its software volume, mounted read-only. Your home directory, SSH keys, other projects and the Docker socket are never mounted. Inside the project, `.env` files, private keys and credential files are covered by empty read-only files.
4. **Internet, but no local network.** Agents get their own Docker network. On every launch, firewall rules inside rootless Docker's network namespace reject traffic to your LAN, router, VPN/Tailscale ranges and host services. If the rules can't be applied, the launcher refuses to start.

## Overview

```text
┌──────────────────────────── Your machine (Debian / WSL2) ─────────────────────────────┐
│                                                                                       │
│  real root ── kernel, system files, other users       NOT reachable from containers   │
│                                                                                       │
│  your user ─┬─ ~/.ssh, ~/.bashrc, browser, other files       NOT mounted              │
│             ├─ ~/Desktop/Projects/                           root itself is refused   │
│             │     ├─ project-a/  <──── bind mount ─────┐     only the folder          │
│             │     │    └─ .env, *.pem, id_ed25519 ...  │     you launched from        │
│             │     └─ project-b/  (not mounted now)     │                              │
│             │                                          │                              │
│             └─ rootless dockerd (container root = your user, not host root)           │
│                   │                                    │                              │
│   ┌───────────────┴────────────────────────────────────┼───────────────────────────┐  │
│   │ container: claude-safe / codex-safe / ollama-safe  │                           │  │
│   │                                                    v                           │  │
│   │   /workspace/project-a  <── project-a (read/write, secrets look empty)         │  │
│   │   /home/<agent>         <── named volume: this launcher's login and settings   │  │
│   │   /opt/agent-safe       <── software volume: the agent CLI, read-only          │  │
│   │   /tmp                  <── 1 GB tmpfs, gone on exit                           │  │
│   │   /                     <── image, read-only                                   │  │
│   │                                                                                │  │
│   │   --cap-drop ALL  --security-opt no-new-privileges  --memory 4g                │  │
│   │   --pids-limit 512  no Docker socket  no --privileged  no host network         │  │
│   └───────────────────────────────────────┬────────────────────────────────────────┘  │
│                                           │ network "agent-safe"                      │
│                           ┌───────────────┴───────────────┐                           │
│                           │ LAN filter (applied at launch)│                           │
│                           └───────┬───────────────┬───────┘                           │
│   router, NAS, printer, other PCs,│               │                                   │
│   host services, Tailscale <─ no ─┘               │                                   │
│   (10/8 172.16/12 192.168/16 100.64/10 169.254/16 127/8 multicast)                    │
└───────────────────────────────────────────────────┼───────────────────────────────────┘
                                                    v yes
                     internet: Anthropic / OpenAI APIs, package registries, Git hosts
```

`ollama-safe` works the same way. It also joins a private network to reach its local model server; see the [ollama-safe guide](ollama.md#how-it-works).

## What happens when you run a launcher

```text
 $ cd ~/Desktop/Projects/project-a && claude-safe
                     │
                     v
   docker info reports name=rootless? ─────────────────────────── no ──> refuse
                     │ yes
                     v
   resolve real paths (symlinks followed)
   outside PROJECTS_ROOT, the root itself, or , : " in the path? ─ yes ─> refuse
                     │
                     v
   installed name selects the image and home volume ── unknown name ───> refuse
     claude-safe    -> claude-safe   + claude-safe-php-home
     codex-safe     -> codex-safe    + chatgpt-safe-shared-home
     ollama-safe    -> ollama-safe   + ollama-safe-home   (needs `ollama-safe server start`)
                     │
                     v
   Docker endpoint is this user's rootless socket, docker.pid is its dockerd? ─ no ─> refuse
                     │
                     v
   create/check the agent-safe network, apply the LAN filter ── fails ──> refuse
                     │
                     v
   find .env / keys / credential files (+ .agent-safe-hide) -> cover with empty read-only files
                     │
                     v
   docker run --rm --read-only --cap-drop ALL --security-opt no-new-privileges ...
              --network agent-safe  -v project-a:/workspace/project-a  -v <home volume>:/home/<agent>
              -v <software volume>:/opt/agent-safe:ro   (refuses if the agent is not installed)
                     │
                     v
   agent runs in /workspace/project-a; the container is deleted on exit (the volumes stay)
```

## Each agent keeps its own login

```text
   claude-safe ───> claude-safe-php-home       (Claude login)
   codex-safe ────> chatgpt-safe-shared-home   (ChatGPT/Codex login)
   ollama-safe ───> ollama-safe-home           (settings only; no account)
```

Volumes are never shared between launchers. Each one is shared by all projects you use with that launcher, so code in any of those projects can read that login. See [logins](authentication.md).

## The agent software

The agent CLI lives in the `<agent>-software` volume, which sessions mount **read-only** at `/opt/agent-safe`. The agent, or code it runs, can't replace or modify its own executable. The executable is started by absolute path (`/opt/agent-safe/current/bin/<agent>`), never looked up in a writable location. The software folder comes last in `PATH`, so it can't shadow system tools, and the home volume is not in `PATH` at all.

Only `<agent> update` writes to the volume, from a separate maintenance container that mounts no project and no login. See [updating](updating.md).

## The network filter in detail

- **Which namespace:** the rules go into rootless Docker's own network namespace, never the host's. The launcher first checks that `docker` talks to this user's rootless socket (`$XDG_RUNTIME_DIR/docker.sock`) and that `docker.pid` names a running `dockerd` owned by this user. It then enters dockerd's user and mount namespaces.
  - **RootlessKit with `--detach-netns`** (current Docker): the containers' namespace is at `<state dir>/netns`. The state directory is read from RootlessKit's `--state-dir` argument.
  - **Older RootlessKit:** dockerd's own namespace is used.

  If the chosen namespace turns out to be the host's, the launcher refuses. It never needs `sudo`.
- **Atomic refresh:** the launcher's own chains are replaced in one `iptables-restore --noflush` transaction, so the filter is never empty, even briefly, and Docker's other rules are left alone. A lock stops launchers started at the same time from refreshing together.
- **Blocked:** 0/8, 10/8, 100.64/10 (CGNAT, Tailscale), 127/8, 169.254/16, 172.16/12, 192.0.0/24, 192.168/16, 198.18/15, multicast and 240/4. Connections into the host's namespace and between containers on `agent-safe` are blocked too.
- **DNS:** Docker's embedded DNS forwards lookups to the daemon's resolver, which RootlessKit puts on a private address (usually `10.0.2.3`). That address is allowed on port 53 only.
- **IPv6:** the filter covers IPv4. The networks must have IPv6 disabled, and every container also turns IPv6 off inside (`net.ipv6.conf.all.disable_ipv6=1`), so nothing can go around the filter over IPv6.
- **`br_netfilter`:** with it, traffic between containers on the same bridge passes through the firewall. Without it, the launcher refuses to start; load it on the host with `sudo modprobe br_netfilter`. The launcher never loads it for you.
- **Published ports:** `AGENT_SAFE_PORTS` publishes only on `127.0.0.1`.
- **No images from the internet:** every container starts with `--pull never`, so only images you built locally run.

## What the agent can still reach

```text
  agent ──> localhost:8000 inside the container             yes  its own servers, DBs, VMs
  agent ──> api.anthropic.com / registry.npmjs.org          yes  internet
  agent ──> 192.168.1.1 (router), 192.168.1.20 (NAS)        no   rejected
  agent ──> your host's services, other containers' ports   no   rejected
  you   ──> http://127.0.0.1:8000  (AGENT_SAFE_PORTS=8000)  yes  only on this machine
```

- **Inside its container:** anything the agent starts there is reachable on `localhost`, such as `php artisan serve`, `npm run dev`, a test database or a VM guest.
- **From your browser:** to open a dev server the agent runs, publish its port on `127.0.0.1` with `AGENT_SAFE_PORTS=8000,5173`, then open `http://localhost:8000`. The server inside the container must listen on `0.0.0.0`.

## Hidden files

Before each launch, the launcher searches the project for these names (ignoring upper and lower case) and mounts an empty read-only file over each match. A matching folder gets an empty read-only folder instead. The originals on your disk are not changed, and the agent can't write to or delete the covered paths.

| Kind | Patterns |
| --- | --- |
| Environment files | `.env`, `.env.*`, except `.env.example`, `.env.sample`, `.env.dist`, `.env.template` |
| Keys and certificates | `*.pem`, `*.key`, `*.p12`, `*.pfx` |
| Keystores and password databases | `*.jks`, `*.keystore`, `*.kdbx` |
| SSH private keys | `id_rsa`, `id_dsa`, `id_ecdsa`, `id_ed25519` |
| Credential files | `credentials.json`, `auth.json`, `.netrc`, `.pgpass` |
| Terraform | `*.tfstate`, `*.tfvars` |

`node_modules`, `vendor`, `.git` and `target` are not searched. The launcher prints which paths it hid.

- **Symlinks:** a matching symlink whose target is inside the project hides the target. A target outside the project isn't mounted anyway.
- **Hard links:** other names of a hidden file in the project, found by inode, are hidden too.
- **Fail closed:** if the search fails (for example, an unreadable folder), or a path can't be covered safely (a comma, colon, double quote or newline in its name), the launcher refuses to start.

- **Hide more:** list files or folders, one per line, in `.agent-safe-hide` in the project root (`#` starts a comment). This file can only add hidden paths, never remove them.
- **Show one for a session:** `AGENT_SAFE_SHOW=".env.testing:config/dev.key" claude-safe` (colon-separated).

## What this does not protect against

- **The project itself:** the agent can read and change everything in the mounted project except the hidden files. Hiding works by file name: secrets in other files, in Git history or in files the agent creates are visible. Keep production secrets out of development projects.
- **Code it runs:** dependency install scripts, build tools and tests run inside the sandbox with the agent's access.
- **Uploads:** agents with internet access can send project contents out, including `ollama-safe` (whose model runs locally, but which can still reach the internet).
- **Name-based hiding:** files are checked once, at launch. Files created later (also by another session in the same project) and secrets under other names are visible.
- **The npm packages:** `update` trusts the official package from registry.npmjs.org. A compromised release of that package would run in the maintenance container (without projects or logins) and later as the agent.
- **Model network:** agents on `agent-ollama` can reach the model server and each other. The network has no internet access.
- **Custom DNS:** only the resolver in RootlessKit's `/etc/resolv.conf` is allowed. A private DNS server set in Docker's `daemon.json` is blocked like any other LAN address.
- **Container escapes:** a kernel or container-runtime vulnerability could still allow an escape. Rootless mode limits that to your user account.
- **KVM in VM mode:** `AGENT_SAFE_KVM=1` gives the agent the host kernel's KVM interface, which is extra kernel attack surface. Use it only when you need fast VMs.
- **GPU drivers:** the `ollama-safe` model server talks directly to the GPU driver in your kernel. It runs no project code, but a compromised Ollama could attack the driver.
