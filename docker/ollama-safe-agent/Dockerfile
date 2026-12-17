# opencode-safe agent: OpenCode (open source, MIT) using only local models
# through the opencode-safe inference proxy. Its policy lives in
# /etc/opencode/opencode.json, OpenCode's system config, which outranks user
# and project config. The image name stays ollama-safe for compatibility.
#   docker build -t ollama-safe docker/ollama-safe-agent
# OPENCODE_VERSION is pinned to a release whose config schema and Ollama
# discovery (/api/tags + /api/show) the config was written against.
FROM node:22-bookworm-slim
ARG OPENCODE_VERSION=2.6.1
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git ripgrep python3 make \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g "@opencode/cli@${OPENCODE_VERSION}" \
    && npm cache clean --force \
    && mkdir -p /home/opencode
COPY opencode.json /etc/opencode/opencode.json
COPY --chmod=755 hooks/pre-commit /etc/agent-safe/hooks/pre-commit
COPY --chmod=755 opencode-local /usr/local/bin/opencode-local
# The root filesystem is read-only at runtime; update OpenCode by rebuilding.
# Free OpenCode-hosted models are hidden; the runtime is offline anyway.
ENV HOME=/home/opencode \
    OPENCODE_DISABLE_FREE_MODELS=1
WORKDIR /workspace
ENTRYPOINT ["opencode-local"]
