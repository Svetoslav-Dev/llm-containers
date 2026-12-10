# claude-safe: PHP 8.3, Composer and Node.js 22 for Claude Code.
# Claude Code itself is not in the image: `claude-safe update` installs it into
# the claude-safe-software volume, which sessions mount read-only at
# /opt/agent-safe. Rebuild only to change the tools below.
#   docker build -t claude-safe docker/claude-safe-agent
FROM php:8.3-cli-bookworm
# Node.js 22 LTS from the official image; Debian bookworm's nodejs package is the end-of-life 18.x.
COPY --from=node:22-bookworm-slim /usr/local/bin/node /usr/local/bin/node
COPY --from=node:22-bookworm-slim /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git unzip libzip-dev libpq-dev ripgrep \
    && docker-php-ext-install pdo_mysql pdo_pgsql zip \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /home/claude
COPY --from=composer:2 /usr/bin/composer /usr/local/bin/composer
# The software volume comes last in PATH so it cannot shadow system tools.
# Claude Code's own updater is off: the launcher manages updates.
ENV HOME=/home/claude COMPOSER_HOME=/home/claude/.composer DISABLE_AUTOUPDATER=1 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/opt/agent-safe/current/bin
WORKDIR /workspace
