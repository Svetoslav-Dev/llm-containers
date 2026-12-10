#!/usr/bin/env bash
# Tests launchers/agent-safe against simulated docker, nsenter and npm
# commands. No image is built and no container is started: these tests check
# the arguments the launcher passes to Docker and the logic of the update
# script, not the behaviour of a real Docker host (see docs/validation.md).
#
#   bash scripts/test-launchers-with-mock-docker.sh
set -uo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
base=$(mktemp -d "$repo/.launcher-test-XXXXXX")
fake_pids=()
cleanup() {
  (( ${#fake_pids[@]} )) && kill "${fake_pids[@]}" 2>/dev/null
  rm -rf "$base"
}
trap cleanup EXIT

passed=0 failed=0
check() {  # check DESCRIPTION COMMAND...
  local description=$1
  shift
  if "$@"; then
    passed=$((passed + 1))
  else
    failed=$((failed + 1))
    printf 'FAIL: %s\n' "$description"
    if [[ -s $base/err ]]; then sed 's/^/  stderr: /' "$base/err" | head -n 5; fi
  fi
}
not() { ! "$@"; }

# --- Test layout ------------------------------------------------------------
root=$base/projects
project=$root/example
outside=$base/outside
mkdir -p "$project" "$outside" "$base/mock" "$base/npm" "$base/bin" "$base/volumes" "$base/runtime" "$base/state"
log=$base/log
runtime=$base/runtime

# One copy of the launcher under each name, as `install` creates them.
for launcher_name in claude-safe codex-safe ollama-safe chatgpt-safe agent-safe; do
  install -m 700 "$repo/launchers/agent-safe" "$base/bin/$launcher_name"
done

# A process named dockerd under a parent that carries --state-dir, like
# RootlessKit, so the launcher's checks on docker.pid see a real process.
mkdir -p "$base/mock-dockerd"
cp "$(command -v sleep)" "$base/mock-dockerd/dockerd"
cat >"$base/mock-dockerd/rootlesskit" <<'EOF'
#!/bin/bash
"$(dirname "$0")/dockerd" 3600 &
echo $! >"$PID_FILE"
wait
EOF
chmod 755 "$base/mock-dockerd/rootlesskit"
PID_FILE=$runtime/docker.pid setsid bash "$base/mock-dockerd/rootlesskit" --state-dir="$base/state" &
fake_pids+=("$!")
for _ in $(seq 50); do [[ -s $runtime/docker.pid ]] && break; sleep 0.1; done
fake_pids+=("$(cat "$runtime/docker.pid")")

# docker: answers queries, records every call, prints `docker run` arguments
# one per line, and runs the version and update scripts against a directory
# that stands in for the software volume.
cat >"$base/mock/docker" <<'EOF'
#!/bin/bash
printf '%s\n' "$*" >>"$MOCK_LOG.calls"
case "$1" in
  info) printf '%s\n' "${MOCK_SECURITY:-[\"name=rootless\"]}" ;;
  context) printf '%s\n' "${MOCK_ENDPOINT-unix://$XDG_RUNTIME_DIR/docker.sock}" ;;
  version) [[ -n ${MOCK_DOCKER_VERSION-29.1.0} ]] && printf '%s\n' "${MOCK_DOCKER_VERSION-29.1.0}" ;;
  network)
    case "$2" in
      inspect)
        [[ $3 == -f ]] || exit 0
        if [[ $5 == agent-ollama ]]; then printf '%s\n' "${MOCK_OLLAMA_NET:-bridge true false other 172.31.0.0/16 }"
        else printf '%s\n' "${MOCK_NET:-bridge false false false 172.30.0.0/16 }"; fi ;;
      *) printf '%s\n' "$@" ;;
    esac ;;
  inspect) printf '%s\n' "${MOCK_OLLAMA_RUNNING:-true}" ;;
  volume) [[ $2 == inspect && $3 == "${MOCK_EXISTING_VOLUME:-}" ]] ;;
  ps) [[ -z ${MOCK_BUSY:-} ]] || echo 0123456789ab ;;
  exec) printf '%s\n' "$@"; exit "${MOCK_EXEC_RC:-0}" ;;
  run)
    { printf '%s\n' "$@"; echo ----; } >>"$MOCK_LOG.runs"
    args=("$@") volume= workdir= script= script_args=()
    for ((i = 0; i < ${#args[@]}; i++)); do
      case "${args[i]}" in
        --workdir) workdir=${args[i+1]} ;;
        --mount) [[ ${args[i+1]} =~ ^type=volume,source=([^,]+),target=/opt/agent-safe ]] && volume=${BASH_REMATCH[1]} ;;
        -c) script=${args[i+1]}; script_args=("${args[@]:i+2}"); break ;;
      esac
    done
    if [[ $workdir == /opt/agent-safe && -n $volume ]]; then
      mkdir -p "$MOCK_VOLUMES/$volume" "$MOCK_VOLUMES/home"
      cd "$MOCK_VOLUMES/$volume" &&
        HOME=$MOCK_VOLUMES/home CODEX_HOME= PATH="$MOCK_NPM:$PATH" bash -c "$script" "${script_args[@]}"
    else
      printf '%s\n' "$@"
    fi ;;
  *) printf '%s\n' "$@" ;;
esac
EOF

# nsenter: records its arguments and the firewall script on stdin. With
# MOCK_NSENTER_EXEC=1 the outer call runs the namespace selection script for
# real, so its checks of the namespace files can be tested.
cat >"$base/mock/nsenter" <<'EOF'
#!/bin/bash
printf '%s\n' "$@" >>"$MOCK_LOG.ns"
if [[ ${MOCK_NSENTER_EXEC:-} == 1 && $1 == -U ]]; then
  while [[ $1 != -- ]]; do shift; done
  shift
  exec "$@"
fi
cat >>"$MOCK_LOG.ns"
exit "${MOCK_NSENTER_RC:-0}"
EOF

# find: can be made to fail, like an unreadable folder would.
cat >"$base/mock/find" <<EOF
#!/bin/bash
[[ -z \${MOCK_FIND_FAIL:-} ]] || exit 1
exec $(command -v find) "\$@"
EOF

# npm: installs a fake agent executable that reports its version.
cat >"$base/npm/npm" <<'EOF'
#!/bin/bash
printf '%s\n' "$*" >>"$MOCK_LOG.npm"
case "$1" in
  view) [[ -z ${MOCK_NPM_VIEW_FAIL:-} ]] || exit 1; echo "${MOCK_LATEST:-2.0.0}" ;;
  install)
    [[ -z ${MOCK_NPM_INSTALL_FAIL:-} ]] || exit 1
    [[ " $* " == *" --ignore-scripts "* ]] || { echo "install scripts must be off" >&2; exit 1; }
    prefix= spec=${!#}
    while (( $# )); do [[ $1 == --prefix ]] && prefix=$2; shift; done
    case "$spec" in
      @anthropic-ai/claude-code@*) cmd=claude ;;
      @openai/codex@*) cmd=codex ;;
      @opencode/cli@*) cmd=opencode ;;
      *) exit 1 ;;
    esac
    mkdir -p "$prefix/bin"
    printf '#!/bin/sh\necho "%s %s"\n' "$cmd" "${MOCK_REPORTED_VERSION:-${spec##*@}}" >"$prefix/bin/$cmd"
    chmod 755 "$prefix/bin/$cmd" ;;
  rebuild) [[ -z ${MOCK_NPM_REBUILD_FAIL:-} ]] ;;
esac
EOF
chmod 755 "$base/mock/"* "$base/npm/npm"

export PATH="$base/mock:$PATH" PROJECTS_ROOT=$root XDG_RUNTIME_DIR=$runtime GIT_CONFIG_GLOBAL=/dev/null \
       MOCK_LOG=$log MOCK_VOLUMES=$base/volumes MOCK_NPM=$base/npm
unset DOCKER_HOST AGENT_SAFE_VM AGENT_SAFE_KVM AGENT_SAFE_PORTS AGENT_SAFE_SHOW OLLAMA_SAFE_MODEL

# run DIR [VAR=VALUE...] LAUNCHER [ARGS...]: output in $base/out and $base/err.
run() {
  local dir=$1 assignments=()
  shift
  while [[ $1 == [A-Z_]*=* ]]; do assignments+=("$1"); shift; done
  local launcher_name=$1
  shift
  rm -f "$log.runs" "$log.npm" "$log.calls"
  (cd "$dir" && env "${assignments[@]}" "$base/bin/$launcher_name" "$@") >"$base/out" 2>"$base/err" </dev/null
}
has() { grep -Fxq -- "$1" "$base/out"; }               # an exact output line
contains() { grep -Fq -- "$1" "$base/${2:-out}"; }     # a substring of a file
after() { grep -Fx -A1 -- "$1" "${2:-$base/out}" | grep -Fxv -- "$1" | grep -v '^--$'; }
runs_have() { grep -Fxq -- "$1" "$log.runs"; }
software() { echo "$base/volumes/$1-software"; }
current_version() { local link; link=$(readlink "$(software "$1")/current") && echo "${link#versions/}"; }

# --- Agents and project folders ----------------------------------------------
for spec in claude-safe:claude-safe-php-home:/home/claude:claude \
            codex-safe:chatgpt-safe-shared-home:/home/codex:codex \
            ollama-safe:ollama-safe-home:/home/opencode:opencode; do
  IFS=: read -r name volume home cmd <<<"$spec"
  check "$name starts in a project" run "$project" "$name"
  check "$name uses image $name" has "$name"
  check "$name keeps login volume $volume" has "type=volume,source=$volume,target=$home"
  check "$name mounts its software read-only" has "type=volume,source=$name-software,target=/opt/agent-safe,readonly"
  check "$name mounts only the project" has "type=bind,source=$project,target=/workspace/example"
  check "$name works in /workspace/example" [ "$(after --workdir)" = /workspace/example ]
  check "$name runs the verified executable" has "/opt/agent-safe/current/bin/$cmd"
  check "$name read-only root" has --read-only
  check "$name drops capabilities" [ "$(after --cap-drop)" = ALL ]
  check "$name no-new-privileges" [ "$(after --security-opt)" = no-new-privileges ]
  check "$name never pulls images" [ "$(after --pull)" = never ]
  check "$name disables IPv6" has net.ipv6.conf.all.disable_ipv6=1
  check "$name memory and swap limits" [ "$(after --memory-swap)" = 4g ]
  check "$name process limit" [ "$(after --pids-limit)" = 512 ]
  check "$name no terminal without a terminal" not has -t
  check "$name no Docker socket" not contains docker.sock
  check "$name not privileged" not contains privileged
  check "$name not on the host network" not has host
  check "$name no ports by default" not has --publish
  check "$name refuses the projects root" not run "$root" "$name"
  check "$name refuses folders outside" not run "$outside" "$name"
done

check "chatgpt-safe is no longer a launcher" not run "$project" chatgpt-safe
check "chatgpt-safe names the supported launchers" contains "Install it as claude-safe, codex-safe or ollama-safe" err
check "unnamed copy refuses" not run "$project" agent-safe
mkdir -p "$root/bad:name"
check "unsafe folder name refused" not run "$root/bad:name" claude-safe
check "unsafe folder name explained" contains "comma, colon, double quote or newline" err
ln -s "$outside" "$root/escape"
check "symlink out of the root refused" not run "$root/escape" claude-safe
mkdir -p "$root/my project"
check "folder with a space" run "$root/my project" claude-safe
check "folder with a space mapped" has "type=bind,source=$root/my project,target=/workspace/my project"

# --- Codex login ------------------------------------------------------------
check "codex-safe login outside a project" run "$outside" codex-safe login
check "codex-safe login --device-auth" has --device-auth
check "codex-safe login keeps the ChatGPT login volume" has "type=volume,source=chatgpt-safe-shared-home,target=/home/codex"
check "codex-safe login mounts no project" not contains type=bind
check "codex-safe status" run "$outside" codex-safe status
check "codex-safe status runs login status" [ "$(after login)" = status ]
check "claude-safe login is a normal session" not run "$outside" claude-safe login

# --- Agent software ---------------------------------------------------------
check "--version before install fails" not run "$outside" claude-safe --version
check "--version explains how to install" contains "claude-safe update" err
check "--version mounts the software read-only" runs_have "type=volume,source=claude-safe-software,target=/opt/agent-safe,readonly"
check "--version runs offline" grep -Fxq -A1 -- --network "$log.runs"
check "--version network none" runs_have none

check "first install outside a project" run "$outside" MOCK_LATEST=2.0.0 claude-safe update
check "first install activates 2.0.0" [ "$(current_version claude-safe)" = 2.0.0 ]
check "first install reports versions" contains "not installed -> 2.0.0"
check "update mounts the software volume writable" runs_have "type=volume,source=claude-safe-software,target=/opt/agent-safe"
check "update does not mount the login volume" not grep -Fq claude-safe-php-home "$log.runs"
check "update does not mount a project" not grep -Fq type=bind "$log.runs"
check "update never mounts VM disks" not grep -Fq target=/vm "$log.runs"
check "update uses the LAN-filtered network" grep -Fxq agent-safe "$log.runs"
check "update drops capabilities" runs_have ALL
check "update read-only root" runs_have --read-only
check "update applies the LAN filter" contains DOCKER-USER log.ns
check "update never builds images" not grep -q '^build' "$log.calls"
check "install runs without dependency scripts" grep -q -- '--ignore-scripts' "$log.npm"
check "install uses the official package" grep -Fq '@anthropic-ai/claude-code@2.0.0' "$log.npm"
check "--version after install" run "$outside" claude-safe --version
check "--version prints the agent version" has "claude 2.0.0"

check "update when current" run "$outside" MOCK_LATEST=2.0.0 claude-safe update
check "update when current says so" contains "already installed"
check "update when current downloads nothing" not grep -qs "^install" "$log.npm"

check "update to a new version" run "$outside" MOCK_LATEST=2.1.0 claude-safe update
check "new version active" [ "$(current_version claude-safe)" = 2.1.0 ]
check "update shows old and new versions" contains "2.0.0 -> 2.1.0"
check "previous version kept" [ "$(readlink "$(software claude-safe)/previous")" = versions/2.0.0 ]
check "--version shows the previous version" run "$outside" claude-safe --version
check "--version previous line" has "previous: 2.0.0"

check "switch back to a downloaded version" run "$outside" claude-safe update 2.0.0
check "switch back needs no download" not grep -qs "^install" "$log.npm"
check "switch back needs no registry" not grep -qs "^view" "$log.npm"
check "switched back" [ "$(current_version claude-safe)" = 2.0.0 ]

check "install a specific version" run "$outside" claude-safe update 2.2.0-beta.1
check "specific version active" [ "$(current_version claude-safe)" = 2.2.0-beta.1 ]
for bad in 1.2 latest "1.2.3;id" ../1.2.3 "1.2.3 x" -1.0.0; do
  check "version '$bad' refused" not run "$outside" claude-safe update "$bad"
  check "version '$bad' refused before Docker runs" not test -s "$log.runs"
done
check "update takes one version" not run "$outside" claude-safe update 1.0.0 2.0.0

before=$(current_version claude-safe)
check "registry failure fails" not run "$outside" MOCK_NPM_VIEW_FAIL=1 claude-safe update
check "registry failure keeps the version" [ "$(current_version claude-safe)" = "$before" ]
check "failure message" contains "previously installed version is still active" err
check "failed install fails" not run "$outside" MOCK_NPM_INSTALL_FAIL=1 claude-safe update 3.0.0
check "failed install keeps the version" [ "$(current_version claude-safe)" = "$before" ]
check "failed install leaves nothing behind" not test -e "$(software claude-safe)/versions/3.0.0"
check "failed install script fails" not run "$outside" MOCK_NPM_REBUILD_FAIL=1 claude-safe update 3.0.0
check "failed install script keeps the version" [ "$(current_version claude-safe)" = "$before" ]
check "wrong reported version fails" not run "$outside" MOCK_REPORTED_VERSION=9.9.9 claude-safe update 3.0.0
check "unverified version not activated" [ "$(current_version claude-safe)" = "$before" ]
check "no staging left after failures" not compgen -G "$(software claude-safe)/versions/.staging-*"
mkdir -p "$(software claude-safe)/versions/.staging-interrupted"
check "update after failures" run "$outside" claude-safe update 3.0.0
check "recovered to 3.0.0" [ "$(current_version claude-safe)" = 3.0.0 ]
check "interrupted staging cleaned up" not test -e "$(software claude-safe)/versions/.staging-interrupted"

flock "$runtime/agent-safe-claude-safe-update.lock" sleep 3 &
lock_holder=$!
sleep 0.3
check "concurrent update refused" not run "$outside" claude-safe update 3.1.0
check "concurrent update explained" contains "already running" err
check "concurrent update changed nothing" [ "$(current_version claude-safe)" = 3.0.0 ]
wait "$lock_holder"

before_busy=$(cd "$(software claude-safe)/versions" && echo *)
check "update during a session" run "$outside" MOCK_BUSY=1 claude-safe update 3.2.0
check "versions a session may use are kept" [ "$(cd "$(software claude-safe)/versions" && echo *)" = "$before_busy 3.2.0" ]
check "idle update" run "$outside" claude-safe update 3.3.0
check "idle update prunes old versions" [ "$(cd "$(software claude-safe)/versions" && echo *)" = "3.2.0 3.3.0" ]

check "codex-safe update" run "$outside" MOCK_LATEST=0.175.0 codex-safe update
check "codex-safe update installs @openai/codex" grep -Fq '@openai/codex@0.175.0' "$log.npm"
check "codex-safe update uses codex-safe-software" [ "$(current_version codex-safe)" = 0.175.0 ]
check "codex-safe update gets a writable CODEX_HOME" runs_have CODEX_HOME=/tmp/home/.codex
check "ollama-safe update" run "$outside" MOCK_LATEST=2.5.1 ollama-safe update
check "ollama-safe update installs @opencode/cli" grep -Fq '@opencode/cli@2.5.1' "$log.npm"
check "ollama-safe update pulls no models" not grep -q 'ollama pull' "$log.calls"

# --- Rootless Docker and the LAN filter ---------------------------------------
check "rootful Docker refused" not run "$project" 'MOCK_SECURITY=["name=seccomp"]' claude-safe
check "rootful Docker refused for update" not run "$outside" 'MOCK_SECURITY=["name=seccomp"]' claude-safe update
rm -f "$log.ns"
check "launch with filter" run "$project" claude-safe
check "on the agent-safe network" [ "$(after --network)" = agent-safe ]
ns=$(cat "$log.ns")
for value in -U --preserve-credentials -m -t "$(cat "$runtime/docker.pid")" "$base/state/netns" \
             172.30.0.0/16 192.168.0.0/16 10.0.0.0/8 100.64.0.0/10 169.254.0.0/16 127.0.0.0/8 224.0.0.0/4 \
             DOCKER-USER INPUT AGENT-SAFE-IN REJECT "iptables-restore -w --noflush" bridge-nf-call-iptables nameserver; do
  check "firewall: $value" grep -Fq -- "$value" <<<"$ns"
done
check "fails closed when nsenter fails" not run "$project" MOCK_NSENTER_RC=1 claude-safe
check "explains the LAN filter failure" contains "LAN filter" err
check "fails closed without docker.pid" not run "$project" "XDG_RUNTIME_DIR=$base/missing" claude-safe
check "fails closed on another Docker endpoint" not run "$project" MOCK_ENDPOINT=unix:///var/run/docker.sock claude-safe
check "fails closed on DOCKER_HOST elsewhere" not run "$project" DOCKER_HOST=tcp://10.0.0.5:2375 claude-safe
check "accepts DOCKER_HOST at the rootless socket" run "$project" "DOCKER_HOST=unix://$runtime/docker.sock" claude-safe
echo $$ >"$base/wrong.pid"
mkdir -p "$base/runtime2"
cp "$base/wrong.pid" "$base/runtime2/docker.pid"
check "fails closed when docker.pid is not dockerd" not run "$project" "XDG_RUNTIME_DIR=$base/runtime2" \
  "DOCKER_HOST=unix://$base/runtime2/docker.sock" claude-safe
check "legacy namespace that is the host's is refused" not run "$project" MOCK_NSENTER_EXEC=1 claude-safe
check "host namespace explained" contains "host namespace" err
touch "$base/state/netns"
check "detached namespace must be nsfs" not run "$project" MOCK_NSENTER_EXEC=1 claude-safe
rm -f "$base/state/netns"
for net in "bridge false true false 172.30.0.0/16 fd00::/64 " "bridge false false false 172.30.0.0/16 172.29.0.0/16 " \
           "bridge false false other 172.30.0.0/16 " "bridge true false false 172.30.0.0/16 " \
           "macvlan false false false 172.30.0.0/16 " "bridge false false false " "bridge false false false not-a-subnet "; do
  check "unsafe network refused: $net" not run "$project" "MOCK_NET=$net" claude-safe
done
check "non-internal model network refused" not run "$project" "MOCK_OLLAMA_NET=bridge false false other 172.31.0.0/16 " claude-safe
check "ports on 127.0.0.1" run "$project" AGENT_SAFE_PORTS=8000,5173 claude-safe
check "port 8000 local only" has 127.0.0.1:8000:8000
check "port 5173 local only" has 127.0.0.1:5173:5173
for bad in "80;id" 70000 0 "8000," -p 0.0.0.0:80; do
  check "bad port '$bad' refused" not run "$project" "AGENT_SAFE_PORTS=$bad" claude-safe
done

# --- Secret files -------------------------------------------------------------
demo=$root/secrets-demo
for rel in .env .env.local .env.example keys/server.pem ssh/id_ed25519 ssh/id_ed25519.pub \
           node_modules/pkg/.env private/notes.txt src/app.py auth.json UPPER/ID_RSA Config.ENV.production; do
  mkdir -p "$(dirname "$demo/$rel")"
  echo x >"$demo/$rel"
done
echo secret >"$demo/real-secret.txt"
ln -s real-secret.txt "$demo/.env.linked"
ln "$demo/auth.json" "$demo/innocent-copy.txt"
ln -s "$outside" "$demo/linked"
printf 'private/   # notes\n\n../outside\nlinked\nmissing.txt\nsrc/app.py\n.env\n' >"$demo/.agent-safe-hide"
check "secrets demo starts" run "$demo" claude-safe
masked() { has "type=bind,source=/dev/null,target=/workspace/secrets-demo/$1,readonly"; }
for rel in .env .env.local keys/server.pem ssh/id_ed25519 auth.json src/app.py UPPER/ID_RSA; do
  check "hidden: $rel" masked "$rel"
done
check "symlinked secret: target hidden" masked real-secret.txt
check "hard link to a secret hidden" masked innocent-copy.txt
check "hidden folder" has "/workspace/secrets-demo/private:ro,size=4k"
check "no duplicate mask" [ "$(grep -c 'target=/workspace/secrets-demo/.env,' "$base/out")" = 1 ]
for rel in .env.example ssh/id_ed25519.pub node_modules linked outside missing.txt; do
  check "not hidden: $rel" not contains "/workspace/secrets-demo/$rel"
done
check "hidden paths are listed" contains "hiding" err
check "AGENT_SAFE_SHOW" run "$demo" AGENT_SAFE_SHOW=.env:keys/server.pem claude-safe
check "shown .env" not contains "target=/workspace/secrets-demo/.env,"
check "shown key" not contains "target=/workspace/secrets-demo/keys/server.pem,"
check "others still hidden" masked .env.local
check "find failure refuses to start" not run "$demo" MOCK_FIND_FAIL=1 claude-safe
check "find failure explained" contains "secret files" err
echo x >"$demo/a,b.key"
check "unmaskable name refuses to start" not run "$demo" claude-safe
check "unmaskable name can be shown" run "$demo" AGENT_SAFE_SHOW=a,b.key claude-safe

# --- VM mode ------------------------------------------------------------------
hash=$(printf '%s' "$project" | sha256sum | cut -c1-8)
for name in claude-safe codex-safe ollama-safe; do
  check "$name VM mode" run "$project" AGENT_SAFE_VM=1 "$name"
  check "$name VM image" has "$name-vm"
  check "$name VM disk volume" has "type=volume,source=$name-vm-example-$hash,target=/vm"
  check "$name VM limits" [ "$(after --memory-swap)/$(after --pids-limit)" = 12g/2048 ]
  check "$name VM keeps software read-only" has "type=volume,source=$name-software,target=/opt/agent-safe,readonly"
  check "$name VM without KVM" not contains /dev/kvm
done
check "existing Codex VM disks keep their name" run "$project" AGENT_SAFE_VM=1 \
  "MOCK_EXISTING_VOLUME=chatgpt-safe-vm-example-$hash" codex-safe
check "existing Codex VM disk used" has "type=volume,source=chatgpt-safe-vm-example-$hash,target=/vm"
check "no second Codex VM disk" not contains "source=codex-safe-vm-example"
check "VM memory setting" run "$project" AGENT_SAFE_VM=1 AGENT_SAFE_VM_MEMORY=20g claude-safe
check "VM memory 20g" [ "$(after --memory)" = 20g ]
for bad in 20 lots 0g "4g --privileged"; do
  check "VM memory '$bad' refused" not run "$project" AGENT_SAFE_VM=1 "AGENT_SAFE_VM_MEMORY=$bad" claude-safe
done
check "KVM needs VM mode" not run "$project" AGENT_SAFE_KVM=1 claude-safe
if [[ ! -r /dev/kvm || ! -w /dev/kvm ]]; then
  check "KVM refused without /dev/kvm access" not run "$project" AGENT_SAFE_VM=1 AGENT_SAFE_KVM=1 claude-safe
fi

# --- ollama-safe agent ----------------------------------------------------------
check "ollama-safe session" run "$project" ollama-safe
check "ollama-safe networks" [ "$(after --network | tr '\n' ' ')" = "agent-safe agent-ollama " ]
check "ollama-safe starts through opencode-local" has /usr/local/bin/opencode-local
for value in OPENCODE_MODEL=ollama/qwen3.6:35b OLLAMA_BASE_URL=http://ollama-server:11434/v1 \
             GIT_CONFIG_KEY_2=core.hooksPath GIT_CONFIG_VALUE_2=/etc/agent-safe/hooks \
             GIT_CONFIG_VALUE_0=ollama-safe GIT_CONFIG_VALUE_1=ollama-safe@localhost; do
  check "ollama-safe: $value" has "$value"
done
check "ollama-safe agent has no GPU" not contains /dev/kfd
printf '[user]\n\tname = Test User\n\temail = test@example.invalid\n' >"$base/gitconfig"
check "ollama-safe host Git identity" run "$project" "GIT_CONFIG_GLOBAL=$base/gitconfig" ollama-safe
check "ollama-safe Git name" has "GIT_CONFIG_VALUE_0=Test User"
check "ollama-safe model setting" run "$project" OLLAMA_SAFE_MODEL=qwen3-coder:30b ollama-safe
check "ollama-safe model used" has OPENCODE_MODEL=ollama/qwen3-coder:30b
check "ollama-safe Git name injection refused" not run "$project" "OLLAMA_SAFE_GIT_NAME=a
b" ollama-safe
for bad in "OLLAMA_SAFE_MODEL=x; rm -rf /" MOCK_OLLAMA_RUNNING=false MOCK_DOCKER_VERSION=25.0.5 MOCK_DOCKER_VERSION=; do
  check "ollama-safe refuses: $bad" not run "$project" "$bad" ollama-safe
done
check "commit guard gets hidden paths" run "$demo" AGENT_SAFE_SHOW=a,b.key ollama-safe
check "commit guard list" grep -Eq '^AGENT_SAFE_HIDDEN=(.*:)?\.env(:|$)' "$base/out"
check "other agents get no hidden list" run "$demo" AGENT_SAFE_SHOW=a,b.key claude-safe
check "claude-safe no hidden list" not contains AGENT_SAFE_HIDDEN
check "claude-safe not on the model network" run "$project" claude-safe
check "claude-safe no agent-ollama" not has agent-ollama

# --- ollama-safe server -------------------------------------------------------
check "server start" run "$outside" MOCK_OLLAMA_RUNNING=false ollama-safe server start
check "server only on the model network" [ "$(after --network "$log.runs")" = agent-ollama ]
for value in --detach ollama-server ollama-safe-server --read-only OLLAMA_HOST=0.0.0.0:11434 \
             OLLAMA_CONTEXT_LENGTH=32768 OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 \
             type=volume,source=ollama-safe-models,target=/root/.ollama; do
  check "server: $value" runs_have "$value"
done
check "server publishes no ports" not runs_have --publish
if [[ -c /dev/kfd && -d /dev/dri ]]; then
  check "server gets the GPU" runs_have /dev/kfd
else
  check "server falls back to the CPU" contains CPU err
  check "server gets no devices" not runs_have --device
fi
check "server already running" run "$outside" ollama-safe server start
check "server already running message" contains "already running"
check "server stop" run "$outside" ollama-safe server stop
check "server stop command" [ "$(tr '\n' ' ' <"$base/out")" = "stop ollama-server " ]
for bad in OLLAMA_SAFE_CONTEXT=lots OLLAMA_SAFE_SERVER_MEMORY=16 MOCK_DOCKER_VERSION=24.0.9; do
  check "server start refuses $bad" not run "$outside" MOCK_OLLAMA_RUNNING=false "$bad" ollama-safe server start
done
check "pull" run "$outside" ollama-safe server pull qwen3.6:35b
check "pull connects, downloads, disconnects" [ "$(tr '\n' ' ' <"$base/out")" = \
  "network connect agent-safe ollama-server exec ollama-server ollama pull qwen3.6:35b " ]
check "pull disconnects afterwards" grep -Fq 'network disconnect --force agent-safe ollama-server' "$log.calls"
check "failed pull fails" not run "$outside" MOCK_EXEC_RC=1 ollama-safe server pull qwen3.6:35b
check "failed pull still disconnects" grep -Fq 'network disconnect --force agent-safe ollama-server' "$log.calls"
check "pull needs a running server" not run "$outside" MOCK_OLLAMA_RUNNING=false ollama-safe server pull qwen3.6:35b
for bad in "pull" "pull -x" "pull a;b" "bogus" "list extra" "run"; do
  # shellcheck disable=SC2086  # split into arguments on purpose
  check "server refuses '$bad'" not run "$outside" ollama-safe server $bad
done
check "only ollama-safe has a server" not run "$outside" claude-safe server start

printf '%d passed, %d failed (Docker, nsenter and npm simulated; no containers started).\n' "$passed" "$failed"
(( failed == 0 ))
