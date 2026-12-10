# ollama-safe agent: tools for OpenCode, which talks only to the local Ollama
# server. OpenCode itself is not in the image: `ollama-safe update` installs it
# into the ollama-safe-software volume, mounted read-only at /opt/agent-safe.
# Its policy lives in /etc/opencode/opencode.json, the system config that
# project files cannot override.
#   docker build -t ollama-safe docker/ollama-safe-agent
FROM node:22-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git ripgrep python3 make \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /home/opencode
COPY opencode.json /etc/opencode/opencode.json
COPY --chmod=755 hooks/pre-commit /etc/agent-safe/hooks/pre-commit
COPY --chmod=755 opencode-local /usr/local/bin/opencode-local
# The software volume comes last in PATH so it cannot shadow system tools.
ENV HOME=/home/opencode \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/opt/agent-safe/current/bin
WORKDIR /workspace
