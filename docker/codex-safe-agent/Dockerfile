# codex-safe: Node.js 22, Git and ripgrep for the OpenAI Codex CLI.
# Codex itself is not in the image: `codex-safe update` installs it into the
# codex-safe-software volume, which sessions mount read-only at /opt/agent-safe.
#   docker build -t codex-safe docker/codex-safe-agent
FROM node:22-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates ripgrep \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /home/codex/.codex
# The software volume comes last in PATH so it cannot shadow system tools.
ENV HOME=/home/codex CODEX_HOME=/home/codex/.codex \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/opt/agent-safe/current/bin
WORKDIR /workspace
