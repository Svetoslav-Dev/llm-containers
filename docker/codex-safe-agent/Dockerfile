FROM node:22-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates ripgrep && rm -rf /var/lib/apt/lists/* \
    && npm install -g @openai/codex \
    && mkdir -p /home/codex/.codex
ENV HOME=/home/codex CODEX_HOME=/home/codex/.codex
WORKDIR /workspace
ENTRYPOINT ["codex"]
