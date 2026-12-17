#!/usr/bin/env python3
"""Exercise launcher argument construction without running Docker."""
import os
from pathlib import Path
import subprocess
import tempfile

repo = Path(__file__).resolve().parent.parent
with tempfile.TemporaryDirectory(prefix=".launcher-test-", dir=repo) as tmp:
    base = Path(tmp)
    root = base / "projects"
    project = root / "example"
    project.mkdir(parents=True)
    docker = base / "docker"
    # Docker mock: rootless info, an existing agent-safe network, and run args echoed.
    docker.write_text("""#!/bin/sh
# Every call is logged on one line; containers are simulated by name.
echo "$*" >>"$MOCK_LOG.calls"
if [ "$1" = run ]; then printf '%s\\n' "$@" ---- >>"$MOCK_LOG.runs"; fi
# A stopped container stays stopped for the rest of this launcher run.
if [ "$1" = stop ]; then touch "$MOCK_LOG.stopped.$2"; fi
if [ "$1 $2" = "inspect -f" ] && [ -e "$MOCK_LOG.stopped.$4" ]; then
  case "$3" in *Running*) echo false; exit 0 ;; esac
fi
case "$1 $2" in
  "info "*) printf '["name=rootless"]\\n' ;;
  "network inspect") if [ "$3" = -f ]; then
      case "$5" in
        agent-ollama) printf '%s\\n' "${MOCK_OLLAMA_NET:-false 172.31.0.0/16 }" ;;
        agent-opencode) printf '%s\\n' "${MOCK_OPENCODE_NET:-false 172.32.0.0/16 }" ;;
        *) printf '%s\\n' "${MOCK_NET:-false 172.30.0.0/16 }" ;;
      esac
    fi ;;
  "version -f") printf '%s\\n' "${MOCK_DOCKER_VERSION-27.3.1}" ;;
  "inspect -f")
    case "$3 $4" in
      *Running*ollama-server) printf '%s\\n' "${MOCK_OLLAMA_RUNNING:-true}" ;;
      *Running*ollama-proxy) printf '%s\\n' "${MOCK_PROXY_RUNNING:-true}" ;;
      *opencode-safe.stack*) printf '%s\\n' "${MOCK_STACK-2}" ;;
      *opencode-safe.context*ollama-server) printf '%s\\n' "${MOCK_SERVER_CONTEXT-32768}" ;;
      *opencode-safe.context*ollama-proxy) printf '%s\\n' "${MOCK_PROXY_CONTEXT-32768}" ;;
      *) printf '%s\\n' false ;;
    esac ;;
  "image inspect") [ -e "$MOCK_LOG.stopped.built-$3" ] && exit 0
    case " ${MOCK_MISSING_IMAGES:-} " in *" $3 "*) exit 1 ;; esac ;;
  "build "*) while [ $# -gt 0 ]; do [ "$1" = -t ] && touch "$MOCK_LOG.stopped.built-$2"; shift; done ;;
  "exec ollama-server")
    if [ "$3 $4" = "ollama list" ]; then
      echo "NAME ID SIZE MODIFIED"
      for m in ${MOCK_MODELS-mimo-v2.6:9b qwen3:8b}; do echo "$m f38aa0c53da5 14 GB 2 days ago"; done
    else printf '%s\\n' "$@"; fi ;;
  "network create") echo create >>"$MOCK_LOG" ;;
  "run --rm")
    case "$*" in *"--name ollama-download"*)
      printf '%s\\n' "$@"
      echo "ollama-version ollama version is 0.40.23"
      echo "model-digest $MOCK_PULLED f38aa0c53da5 14GB"
      exit "${MOCK_DOWNLOAD_RC:-0}" ;;
    esac
    printf '%s\\n' "$@" ;;
  *) printf '%s\\n' "$@" ;;
esac
""")
    docker.chmod(0o755)
    # nsenter mock: records its arguments and the firewall script it receives.
    nsenter = base / "nsenter"
    nsenter.write_text('#!/bin/sh\nprintf \'%s\\n\' "$@" >"$MOCK_LOG.ns"; cat >>"$MOCK_LOG.ns"; exit "${MOCK_NSENTER_RC:-0}"\n')
    nsenter.chmod(0o755)
    runtime = base / "runtime"
    runtime.mkdir()
    (runtime / "docker.pid").write_text("4242\n")
    log = base / "mock.log"
    env = dict(os.environ, PATH=f"{base}:{os.environ['PATH']}", PROJECTS_ROOT=str(root), GIT_CONFIG_GLOBAL="/dev/null",
               XDG_RUNTIME_DIR=str(runtime), XDG_STATE_HOME=str(base / "state"), MOCK_LOG=str(log))
    for var in [k for k in env if k.startswith(("OPENCODE_SAFE_", "OLLAMA_SAFE_", "AGENT_SAFE_"))]:
        del env[var]

    # Install copies of the one launcher script under each name, as `install` does.
    bindir = base / "bin"
    bindir.mkdir()
    for launcher_name in ("chatgpt-safe", "claude-safe", "opencode-safe", "ollama-safe", "agent-safe"):
        copy = bindir / launcher_name
        copy.write_bytes((repo / "launchers" / "agent-safe").read_bytes())
        copy.chmod(0o700)

    def launcher(name):
        return str(bindir / name)

    def clear_stopped():
        for path in base.glob("mock.log.stopped.*"):
            path.unlink()

    def run(name, cwd, *args):
        clear_stopped()
        return subprocess.run([launcher(name), *args], cwd=cwd,
                              env=env, text=True, capture_output=True, check=False,
                              stdin=subprocess.DEVNULL)

    for name, image, volume in (
        ("chatgpt-safe", "codex-safe", "chatgpt-safe-shared-home"),
        ("claude-safe", "claude-safe", "claude-safe-php-home"),
    ):
        result = run(name, project)
        assert result.returncode == 0, result.stderr
        for value in (image, volume, "--read-only", "--cap-drop", "--pids-limit"):
            assert value in result.stdout, (name, value)
        lines = result.stdout.splitlines()
        assert f"type=bind,source={project},target=/workspace/example" in lines
        assert lines[lines.index("--workdir") + 1] == "/workspace/example"
        assert "-i" in lines and "-t" not in lines and "-it" not in lines, (name, "tty without a terminal")
        assert "/tmp:rw,exec,nosuid,nodev,size=1g" in lines, (name, "tmpfs options")
        assert run(name, root).returncode != 0
        assert run(name, base).returncode != 0
    unsupported = root / "bad:name"
    unsupported.mkdir()
    assert "comma, colon or newline" in run("claude-safe", unsupported).stderr
    outside = base / "outside"
    outside.mkdir()
    escape = root / "escape"
    escape.symlink_to(outside, target_is_directory=True)
    escaped_env = dict(env, PWD=str(escape))
    for name in ("chatgpt-safe", "claude-safe"):
        result = subprocess.run([launcher(name)], cwd=outside,
                                env=escaped_env, text=True, capture_output=True, check=False)
        assert result.returncode != 0, f"{name} accepted a symlink outside the root"
    result = run("chatgpt-safe", project, "login")
    assert result.returncode == 0 and "login\n--device-auth\n" in result.stdout
    result = run("chatgpt-safe", project, "status")
    assert result.returncode == 0 and "login\nstatus\n" in result.stdout
    assert run("agent-safe", project).returncode != 0, "unnamed launcher must refuse to start"
    # Default mode: no VM volume, no KVM device, normal limits.
    result = run("claude-safe", project)
    assert "/vm" not in result.stdout and "/dev/kvm" not in result.stdout
    assert "4g\n" in result.stdout and "512\n" in result.stdout
    # VM mode: VM image, per-project disk volume at /vm, larger limits, still no KVM.
    vm_env = dict(env, AGENT_SAFE_VM="1")
    for name, vm_image in (
        ("chatgpt-safe", "codex-safe-vm"),
        ("claude-safe", "claude-safe-vm"),
    ):
        result = subprocess.run([launcher(name)], cwd=project, env=vm_env,
                                text=True, capture_output=True, check=False, stdin=subprocess.DEVNULL)
        assert result.returncode == 0, (name, result.stderr)
        lines = result.stdout.splitlines()
        assert vm_image in lines, (name, "vm image")
        vm_mounts = [line for line in lines if line.endswith(",target=/vm")]
        assert len(vm_mounts) == 1 and vm_mounts[0].startswith(f"type=volume,source={name}-vm-example-"), (name, vm_mounts)
        assert "12g" in lines and "2048" in lines and "/dev/kvm" not in lines, (name, "vm limits")
        assert f"type=bind,source={project},target=/workspace/example" in lines and "--read-only" in lines and "--cap-drop" in lines
    # Same project, same volume; a different project gets a different volume.
    other = root / "other project"
    other.mkdir()
    def vm_mount(cwd, extra=None):
        out = subprocess.run([launcher("claude-safe")], cwd=cwd, env=dict(vm_env, **(extra or {})),
                             text=True, capture_output=True, check=False, stdin=subprocess.DEVNULL)
        return out, [line for line in out.stdout.splitlines() if line.endswith(",target=/vm")]
    assert vm_mount(project)[1] == vm_mount(project)[1]
    out, mounts = vm_mount(other)
    assert out.returncode == 0 and mounts and mounts != vm_mount(project)[1]
    assert "source=claude-safe-vm-other-project-" in mounts[0], mounts
    assert f"type=bind,source={other},target=/workspace/other project" in out.stdout.splitlines()
    out, _ = vm_mount(project, {"AGENT_SAFE_VM_MEMORY": "20g"})
    assert out.returncode == 0 and "20g" in out.stdout.splitlines()
    for bad in ("20", "lots", "0g", "4g --privileged"):
        assert vm_mount(project, {"AGENT_SAFE_VM_MEMORY": bad})[0].returncode != 0, bad
    # KVM is refused outside VM mode, and refused when /dev/kvm is not usable.
    assert subprocess.run([launcher("claude-safe")], cwd=project, env=dict(env, AGENT_SAFE_KVM="1"),
                          capture_output=True, check=False, stdin=subprocess.DEVNULL).returncode != 0
    if not (os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)):
        assert vm_mount(project, {"AGENT_SAFE_KVM": "1"})[0].returncode != 0

    # Network: dedicated bridge, LAN filter applied in dockerd's namespace, swap capped.
    def launch(cwd, extra=None, name="claude-safe"):
        clear_stopped()
        return subprocess.run([launcher(name)], cwd=cwd, env=dict(env, **(extra or {})),
                              text=True, capture_output=True, check=False, stdin=subprocess.DEVNULL)
    result = launch(project)
    lines = result.stdout.splitlines()
    assert result.returncode == 0, result.stderr
    assert lines[lines.index("--network") + 1] == "agent-safe"
    assert lines[lines.index("--memory-swap") + 1] == "4g"
    fw = Path(str(log) + ".ns").read_text()
    for value in ("-U\n", "-n\n", "-t\n4242\n", "172.30.0.0/16", "192.168.0.0/16", "10.0.0.0/8",
                  "100.64.0.0/10", "169.254.0.0/16", "DOCKER-USER", "INPUT", "REJECT"):
        assert value in fw, ("firewall", value)
    assert "--publish" not in lines, "no ports by default"
    for extra in ({"MOCK_NSENTER_RC": "1"}, {"XDG_RUNTIME_DIR": str(base / "missing")},
                  {"MOCK_NET": "true 172.30.0.0/16 fd00::/64 "}, {"MOCK_NET": "false 172.30.0.0/16 172.31.0.0/16 "},
                  {"MOCK_NET": "false "}, {"MOCK_NET": "false not-a-subnet "}):
        assert launch(project, extra).returncode != 0, ("must fail closed", extra)
    result = launch(project, {"AGENT_SAFE_PORTS": "8000,5173"})
    assert result.returncode == 0 and "127.0.0.1:8000:8000" in result.stdout and "127.0.0.1:5173:5173" in result.stdout
    for bad in ("80;id", "70000", "0", "8000,", "-p"):
        assert launch(project, {"AGENT_SAFE_PORTS": bad}).returncode != 0, ("ports", bad)
    # Secrets: covered by /dev/null or a read-only tmpfs; examples and dependencies untouched.
    demo = root / "secrets-demo"
    for rel in (".env", ".env.local", ".env.example", "keys/server.pem", "ssh/id_ed25519", "ssh/id_ed25519.pub",
                "node_modules/pkg/.env", "private/notes.txt", "src/app.py", "auth.json"):
        (demo / rel).parent.mkdir(parents=True, exist_ok=True)
        (demo / rel).write_text("x")
    (demo / "linked").symlink_to(outside, target_is_directory=True)
    (demo / ".agent-safe-hide").write_text("private/   # my notes\n\n../outside\nlinked\nmissing.txt\nsrc/app.py\n.env\n")
    result = launch(demo)
    assert result.returncode == 0, result.stderr
    out = result.stdout
    for rel in (".env", ".env.local", "keys/server.pem", "ssh/id_ed25519", "auth.json", "src/app.py"):
        assert f"type=bind,source=/dev/null,target=/workspace/secrets-demo/{rel},readonly" in out, ("hidden", rel)
    assert out.count("target=/workspace/secrets-demo/.env,") == 1, "no duplicate mask"
    assert "/workspace/secrets-demo/private:ro,size=4k" in out
    for rel in (".env.example", "id_ed25519.pub", "node_modules", "linked", "outside", "missing.txt"):
        assert f"/workspace/secrets-demo/{rel}" not in out and f"/{rel}," not in out, ("not hidden", rel)
    result = launch(demo, {"AGENT_SAFE_SHOW": ".env:keys/server.pem"})
    assert "target=/workspace/secrets-demo/.env," not in result.stdout and "target=/workspace/secrets-demo/keys/server.pem," not in result.stdout
    assert "target=/workspace/secrets-demo/.env.local," in result.stdout
    (demo / "a,b.key").write_text("x")
    assert launch(demo).returncode != 0, "comma in hidden name must refuse"
    assert launch(demo, {"AGENT_SAFE_SHOW": "a,b.key"}).returncode == 0
    # opencode-safe (and its deprecated name ollama-safe): offline OpenCode behind the proxy.
    def calls():
        path = Path(str(log) + ".calls")
        return path.read_text().splitlines() if path.exists() else []

    def reset_calls():
        Path(str(log) + ".calls").write_text("")
        Path(str(log) + ".runs").write_text("")

    def recorded_runs():  # every `docker run` since reset_calls(), as argument lists
        path = Path(str(log) + ".runs")
        out, cur = [], []
        for line in (path.read_text().splitlines() if path.exists() else []):
            if line == "----":
                out.append(cur[1:])
                cur = []
            else:
                cur.append(line)
        return out

    def runs(stdout):  # split the mock's echoed `docker run` invocations
        out, cur = [], None
        for line in stdout.splitlines():
            if line == "run":
                cur = []
                out.append(cur)
            elif cur is not None:
                cur.append(line)
        return out

    for local_name in ("opencode-safe", "ollama-safe"):
        result = launch(project, name=local_name)
        assert result.returncode == 0, (local_name, result.stderr)
        lines = result.stdout.splitlines()
        assert f"type=bind,source={project},target=/workspace/example" in lines
        assert lines[lines.index("--workdir") + 1] == "/workspace/example"
        nets = [lines[i + 1] for i, line in enumerate(lines) if line == "--network"]
        assert nets == ["agent-opencode"], ("agent is offline, proxy network only", nets)
        for value in ("ollama-safe", "type=volume,source=ollama-safe-home,target=/home/opencode",
                      "OPENCODE_MODEL=ollama/mimo-v2.6:9b",
                      "GIT_CONFIG_KEY_2=core.hooksPath", "GIT_CONFIG_VALUE_2=/etc/agent-safe/hooks",
                      "--read-only", "--cap-drop", "no-new-privileges", "--pids-limit"):
            assert value in lines, (local_name, value)
        for forbidden in ("agent-safe", "agent-ollama", "/dev/kfd", "/dev/dri", "--privileged", "--publish",
                          "/var/run/docker.sock", "host"):
            assert forbidden not in lines, (local_name, forbidden)
        assert not any("OLLAMA_BASE_URL" in line or "API_KEY" in line or "PROXY=" in line for line in lines)
        assert not any("CODEX" in line or "codex" in line or "AIDER" in line for line in lines)
        assert ("deprecated" in result.stderr) == (local_name == "ollama-safe"), result.stderr
    fw = Path(str(log) + ".ns").read_text()
    for value in ("172.31.0.0/16", "172.32.0.0/16", "AGENT-SAFE-LOCAL", "AGENT-SAFE-OPENCODE"):
        assert value in fw, ("firewall", value)
    # An ordinary launch never downloads and never puts anything online.
    reset_calls()
    launch(project, name="opencode-safe")
    assert not any("pull" in c or "ollama-download" in c or "network connect" in c for c in calls()), calls()
    # Running stack: nothing started. Stopped stack: server offline, then the proxy.
    reset_calls()
    out = launch(project, {"MOCK_OLLAMA_RUNNING": "false", "MOCK_PROXY_RUNNING": "false"}, "opencode-safe")
    assert out.returncode == 0, out.stderr
    started = recorded_runs()
    assert len(started) == 3, "server, proxy, agent"
    server_run, proxy_run, agent_run = started
    nets = [server_run[i + 1] for i, line in enumerate(server_run) if line == "--network"]
    assert nets == ["agent-ollama"], ("server is offline", nets)
    for value in ("--detach", "ollama-server", "ollama-safe-server", "--read-only", "--cap-drop",
                  "OLLAMA_HOST=0.0.0.0:11434", "OLLAMA_CONTEXT_LENGTH=32768", "OLLAMA_NO_CLOUD=1",
                  "OLLAMA_MAX_LOADED_MODELS=1", "OLLAMA_FLASH_ATTENTION=1", "OLLAMA_KV_CACHE_TYPE=q8_0",
                  "opencode-safe.context=32768", "opencode-safe.stack=2",
                  "type=volume,source=ollama-safe-models,target=/root/.ollama"):
        assert value in server_run, ("server", value)
    has_gpu = os.path.exists("/dev/kfd") and os.path.isdir("/dev/dri")
    assert ("/dev/kfd" in server_run and "/dev/dri" in server_run) == has_gpu, "GPU devices only when present"
    if not has_gpu:
        assert "CPU" in out.stderr
    nets = [proxy_run[i + 1] for i, line in enumerate(proxy_run) if line == "--network"]
    assert nets == ["agent-ollama", "agent-opencode"], ("proxy bridges the two private networks", nets)
    for value in ("ollama-proxy", "ollama-safe-proxy", "--read-only", "--cap-drop", "65534:65534",
                  "PROXY_CONTEXT_LENGTH=32768", "PROXY_UPSTREAM_HOST=ollama-server", "net.ipv4.ip_forward=0"):
        assert value in proxy_run, ("proxy", value)
    for container in (server_run, proxy_run):
        assert "--publish" not in container and "--privileged" not in container
        assert not any("docker.sock" in line for line in container)
    assert "/dev/kfd" not in proxy_run and "/dev/kfd" not in agent_run
    # Context: one setting for server and proxy; a running server's value wins.
    reset_calls()
    out = launch(project, {"MOCK_OLLAMA_RUNNING": "false", "MOCK_PROXY_RUNNING": "false",
                           "OPENCODE_SAFE_CONTEXT": "16384"}, "opencode-safe")
    server_run, proxy_run = recorded_runs()[:2]
    assert "OLLAMA_CONTEXT_LENGTH=16384" in server_run and "PROXY_CONTEXT_LENGTH=16384" in proxy_run
    reset_calls()
    out = launch(project, {"OPENCODE_SAFE_CONTEXT": "16384"}, "opencode-safe")
    assert out.returncode == 0 and "--stop" in out.stderr and len(recorded_runs()) == 1, "only the agent"
    reset_calls()
    out = launch(project, {"MOCK_PROXY_CONTEXT": "4096"}, "opencode-safe")
    assert "stop ollama-proxy" in calls(), "stale proxy replaced"
    assert "PROXY_CONTEXT_LENGTH=32768" in recorded_runs()[0]
    for bad in ("lots", "100", "999999999", "8192;id"):
        assert launch(project, {"OPENCODE_SAFE_CONTEXT": bad}, "opencode-safe").returncode != 0, bad
    # A server from the old launcher (no cloud lock) is refused, not reused.
    out = launch(project, {"MOCK_STACK": ""}, "opencode-safe")
    assert out.returncode != 0 and "older launcher" in out.stderr
    # Missing setup fails safely with the setup command; nothing is downloaded.
    for extra in ({"MOCK_MODELS": ""}, {"MOCK_MISSING_IMAGES": "ollama-safe-proxy"},
                  {"MOCK_MISSING_IMAGES": "ollama-safe"}):
        reset_calls()
        out = launch(project, extra, "opencode-safe")
        assert out.returncode != 0 and "opencode-safe --setup" in out.stderr, (extra, out.stderr)
        assert not any("ollama-download" in c or " pull " in c for c in calls())
    # Default model: override, old variable name, missing default only warns.
    out = launch(project, {"OPENCODE_SAFE_MODEL": "qwen3:8b"}, "opencode-safe")
    assert "OPENCODE_MODEL=ollama/qwen3:8b" in out.stdout.splitlines()
    out = launch(project, {"OLLAMA_SAFE_MODEL": "qwen3:8b"}, "ollama-safe")
    assert "OPENCODE_MODEL=ollama/qwen3:8b" in out.stdout.splitlines()
    out = launch(project, {"MOCK_MODELS": "qwen3:8b"}, "opencode-safe")
    assert out.returncode == 0 and "--pull mimo-v2.6:9b" in out.stderr
    for bad in ("x; rm -rf /", "gpt-oss:120b-cloud", "glm-4.6:cloud", "-x", "a b", ""):
        if bad:
            assert launch(project, {"OPENCODE_SAFE_MODEL": bad}, "opencode-safe").returncode != 0, bad
    for extra in ({"MOCK_DOCKER_VERSION": "25.0.5"}, {"MOCK_DOCKER_VERSION": ""},
                  {"MOCK_OPENCODE_NET": "true 172.32.0.0/16 fd02::/64 "},
                  {"MOCK_OLLAMA_NET": "true 172.31.0.0/16 fd01::/64 "}, {"MOCK_NSENTER_RC": "1"}):
        assert launch(project, extra, "opencode-safe").returncode != 0, extra
    # Project boundary is the same as for the other agents.
    assert run("opencode-safe", root).returncode != 0 and run("opencode-safe", base).returncode != 0
    result = subprocess.run([launcher("opencode-safe")], cwd=outside, env=escaped_env,
                            text=True, capture_output=True, check=False)
    assert result.returncode != 0, "opencode-safe accepted a symlink outside the root"
    # OpenCode arguments are passed through untouched.
    out = subprocess.run([launcher("opencode-safe"), "exec", "add tests", "--model", "x"], cwd=project, env=env,
                         text=True, capture_output=True, check=False, stdin=subprocess.DEVNULL)
    assert out.returncode == 0 and out.stdout.splitlines()[-5:] == ["ollama-safe", "exec", "add tests", "--model", "x"]
    out = subprocess.run([launcher("opencode-safe"), "--help"], cwd=project, env=env,
                         text=True, capture_output=True, check=False, stdin=subprocess.DEVNULL)
    assert out.stdout.splitlines()[-1] == "--help", "--help goes to OpenCode"
    # Git identity for the agent's commits: fallback, host config, explicit override, no injection.
    lines = launch(project, name="opencode-safe").stdout.splitlines()
    assert "GIT_CONFIG_VALUE_0=opencode-safe" in lines and "GIT_CONFIG_VALUE_1=opencode-safe@localhost" in lines
    gitcfg = base / "gitconfig"
    gitcfg.write_text("[user]\n\tname = Test User\n\temail = test@example.invalid\n")
    out = launch(project, {"GIT_CONFIG_GLOBAL": str(gitcfg)}, "opencode-safe").stdout.splitlines()
    assert "GIT_CONFIG_VALUE_0=Test User" in out and "GIT_CONFIG_VALUE_1=test@example.invalid" in out
    out = launch(project, {"OPENCODE_SAFE_GIT_NAME": "Bot", "OLLAMA_SAFE_GIT_EMAIL": "bot@example.invalid"},
                 "opencode-safe").stdout
    assert "GIT_CONFIG_VALUE_0=Bot\n" in out and "GIT_CONFIG_VALUE_1=bot@example.invalid\n" in out
    assert launch(project, {"OPENCODE_SAFE_GIT_NAME": "a\nb"}, "opencode-safe").returncode != 0
    # Hidden files are passed to the commit guard (opencode-safe only).
    result = launch(root / "secrets-demo", {"AGENT_SAFE_SHOW": "a,b.key"}, "opencode-safe")
    assert result.returncode == 0, result.stderr
    hidden_env = [line for line in result.stdout.splitlines() if line.startswith("AGENT_SAFE_HIDDEN=")]
    assert len(hidden_env) == 1 and ".env" in hidden_env[0].split("=", 1)[1].split(":"), hidden_env
    assert "type=bind,source=/dev/null,target=/workspace/secrets-demo/.env,readonly" in result.stdout
    assert "AGENT_SAFE_HIDDEN" not in launch(root / "secrets-demo", {"AGENT_SAFE_SHOW": "a,b.key"}).stdout
    # Other agents never join the private model networks.
    assert "agent-ollama" not in launch(project).stdout and "agent-opencode" not in launch(project).stdout
    assert launch(project, {"AGENT_SAFE_PORTS": "8000"}, "opencode-safe").returncode != 0, "no published ports"
    result = launch(project, {"AGENT_SAFE_VM": "1"}, "opencode-safe")
    assert result.returncode == 0 and "ollama-safe-vm" in result.stdout.splitlines()
    assert "source=ollama-safe-vm-example-" in result.stdout, "VM volumes keep the old prefix"

    # Management commands: on the host, from any folder.
    def manage(*args, extra=None, name="opencode-safe", stdin=subprocess.DEVNULL):
        clear_stopped()
        return subprocess.run([launcher(name), *args], cwd=base, env=dict(env, **(extra or {})),
                              text=True, capture_output=True, check=False, stdin=stdin)
    assert "--setup" in manage("--safe-help").stderr
    # --pull: server stopped, separate download container on the LAN-filtered network.
    reset_calls()
    result = manage("--pull", "qwen3:14b", extra={"MOCK_PULLED": "qwen3:14b"})
    assert result.returncode == 0, result.stderr
    seq = calls()
    stop_proxy = seq.index("stop ollama-proxy")
    stop_server = seq.index("stop ollama-server")
    dl = next(i for i, c in enumerate(seq) if "--name ollama-download" in c)
    assert stop_proxy < stop_server < dl, seq
    pulled = recorded_runs()[0]
    nets = [pulled[i + 1] for i, line in enumerate(pulled) if line == "--network"]
    assert nets == ["agent-safe"], ("download container uses the filtered internet network", nets)
    for value in ("--rm", "ollama-download", "type=volume,source=ollama-safe-models,target=/root/.ollama",
                  "OLLAMA_NO_CLOUD=1", "--cap-drop", "--read-only", "qwen3:14b"):
        assert value in pulled, ("download", value)
    assert not any("/dev/kfd" in line or "ollama-safe-home" in line or "/workspace" in line for line in pulled)
    assert not any(c.startswith("network connect") for c in seq), "the model server is never put online"
    assert any(c.startswith("rm --force ollama-download") for c in seq), "download container cleaned up"
    assert not any("ollama-proxy" in c and c.startswith("run") for c in seq[dl:]), "stack stays down"
    record = (base / "state" / "opencode-safe" / "models.log").read_text()
    assert "qwen3:14b f38aa0c53da5" in record and "0.40.23" in record, record
    # A failed download exits non-zero, cleans up and leaves nothing online.
    reset_calls()
    result = manage("--pull", "nonexistent:1b", extra={"MOCK_DOWNLOAD_RC": "1", "MOCK_PULLED": "x"})
    assert result.returncode != 0 and "failed" in result.stderr
    assert any(c.startswith("rm --force ollama-download") for c in calls())
    assert not any(c.startswith("network connect") for c in calls())
    for bad in (("--pull",), ("--pull", "a b"), ("--pull", "-x"), ("--pull", "gpt-oss:120b-cloud"),
                ("--pull", "x", "y"), ("--models", "x"), ("--stop", "x"), ("--remove",),
                ("--remove", "qwen3:8b", "--force"), ("--setup", "--bogus"), ("--setup", "--model")):
        assert manage(*bad).returncode != 0, bad
    # --setup: default model already installed -> no download; missing -> one download.
    reset_calls()
    result = manage("--setup")
    assert result.returncode == 0 and "already installed" in result.stderr, result.stderr
    assert not any("ollama-download" in c for c in calls())
    reset_calls()
    result = manage("--setup", extra={"MOCK_MODELS": "", "MOCK_PULLED": "mimo-v2.6:9b"})
    assert result.returncode == 0, result.stderr
    downloads = [r for r in recorded_runs() if "ollama-download" in r]
    assert len(downloads) == 1 and downloads[0][-1] == "mimo-v2.6:9b", downloads
    reset_calls()
    result = manage("--setup", "--model", "qwen3:8b", extra={"MOCK_MODELS": "", "MOCK_PULLED": "qwen3:8b"})
    downloads = [r for r in recorded_runs() if "ollama-download" in r]
    assert result.returncode == 0 and len(downloads) == 1 and downloads[0][-1] == "qwen3:8b", downloads
    assert "OPENCODE_SAFE_MODEL=qwen3:8b" in result.stdout
    result = manage("--setup", extra={"MOCK_MODELS": "", "MOCK_PULLED": "x", "MOCK_DOWNLOAD_RC": "1"})
    assert result.returncode != 0, "failed setup reports failure"
    # Images: --setup builds missing ones from this checkout, nothing else.
    result = manage("--setup", extra={"MOCK_MISSING_IMAGES": "ollama-safe-proxy"})
    assert result.returncode != 0 and "OPENCODE_SAFE_SRC" in result.stderr, "copies outside the checkout explain"
    reset_calls()
    result = manage("--setup", extra={"MOCK_MISSING_IMAGES": "ollama-safe-proxy", "OPENCODE_SAFE_SRC": str(repo)})
    assert result.returncode == 0, result.stderr
    builds = [c for c in calls() if c.startswith("build")]
    assert len(builds) == 1 and "Dockerfile.proxy" in builds[0] and "-t ollama-safe-proxy" in builds[0], builds
    # --models, --status, --stop, --remove.
    result = manage("--models")
    assert result.returncode == 0 and "mimo-v2.6:9b" in result.stdout and "context 32768" in result.stdout
    result = manage("--status")
    assert result.returncode == 0 and "ollama-server" in result.stdout
    assert manage("--status", extra={"MOCK_OLLAMA_RUNNING": "false"}).returncode != 0
    reset_calls()
    result = manage("--stop")
    stops = [c for c in calls() if c.startswith("stop")]
    assert result.returncode == 0 and stops == ["stop ollama-proxy", "stop ollama-server"], stops
    result = manage("--stop", extra={"MOCK_OLLAMA_RUNNING": "false", "MOCK_PROXY_RUNNING": "false"})
    assert result.returncode == 0 and "not running" in result.stdout
    reset_calls()
    result = manage("--remove", "qwen3:8b")
    assert result.returncode != 0 and "--yes" in result.stderr, "no terminal: explicit --yes required"
    assert not any(" rm " in c for c in calls())
    result = manage("--remove", "qwen3:8b", "--yes")
    assert result.returncode == 0 and "ollama\nrm\nqwen3:8b" in result.stdout, result.stdout
    assert manage("--remove", "llama3:70b", "--yes").returncode != 0, "only installed models"
    # Deprecated `ollama-safe server ...` commands map to the new ones.
    reset_calls()
    result = manage("server", "stop", name="ollama-safe")
    assert result.returncode == 0 and "deprecated" in result.stderr and "stop ollama-proxy" in calls()
    reset_calls()
    result = manage("server", "pull", "qwen3:8b", name="ollama-safe", extra={"MOCK_PULLED": "qwen3:8b"})
    assert result.returncode == 0 and any("ollama-download" in c for c in calls())
    assert manage("server", "run", "qwen3:8b", name="ollama-safe").returncode != 0
    assert manage("server", "bogus", name="ollama-safe").returncode != 0
    assert run("claude-safe", base, "--setup").returncode != 0, "only opencode-safe has management options"
    assert run("claude-safe", base, "server", "start").returncode != 0
    docker.write_text("#!/bin/sh\nprintf '[\"name=seccomp\"]\\n'\n")
    assert run("chatgpt-safe", project).returncode != 0
print("Launcher checks passed (Docker simulated; no containers started).")
