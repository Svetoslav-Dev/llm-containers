# Linux setup: Debian, Ubuntu and Linux Mint

The Bash workflow is similar across these distributions. Install Docker Engine following its instructions for [Debian](https://docs.docker.com/engine/install/debian/) or [Ubuntu](https://docs.docker.com/engine/install/ubuntu/). Mint is Ubuntu-derived: check its Ubuntu base release and Docker support before selecting packages. Follow the [rootless mode guide](https://docs.docker.com/engine/security/rootless/) for your distribution and user.

The repository includes Dockerfiles and launchers. Review them before building or launching, and do not put credentials or private project data in this repository.

## Verify Docker

In a terminal, check that your ordinary user can reach the intended rootless engine:

```bash
docker version
docker info --format '{{json .SecurityOptions}}'
```

Launchers requiring rootless Docker expect `name=rootless` in the security options. If Docker cannot connect, consult Docker's rootless documentation; do not bypass the launcher check.

## Review and build images

Review the Dockerfiles and launchers first, including image tags, allowed project paths, mounts, working directory, authentication volumes, and security limits. From the repository root, build only images whose Dockerfiles exist:

```bash
docker build -t claude-safe docker/claude-safe-agent
docker build -t codex-safe docker/chatgpt-safe-agent
docker image ls
```

**Images built under the older names** (`claude-safe-php:2`, `chatgpt-safe-dev`, `ollama-safe-agent` and their `-vm` versions) are not used anymore. Rebuild them with the commands above, or give the existing ones the new names:

```bash
docker tag claude-safe-php:2 claude-safe
docker tag chatgpt-safe-dev  codex-safe
docker tag ollama-safe-agent ollama-safe
```

For optional VM mode (QEMU for OS testing), also build the `-vm` layers described in the [VM mode guide](vm.md). For the local GPU agent, `opencode-safe --setup` builds `ollama-safe-server`, `ollama-safe-proxy` and `ollama-safe`, as described in the [opencode-safe guide](ollama.md).

These tags are examples; use the exact tag required by each launcher. Review base images and build steps, and keep credentials out of build contexts.

## Install and launch

After reviewing the actual launcher, install it from the repository root. For example:

```bash
mkdir -p "$HOME/.local/bin"
install -m 700 launchers/agent-safe "$HOME/.local/bin/chatgpt-safe"
```

This overwrites an existing launcher with the same name, so preserve it first if needed. All launchers are the one script `launchers/agent-safe`, installed under different names; the installed name selects the image and home volume. Use exactly the names `chatgpt-safe`, `claude-safe` and `opencode-safe` (`ollama-safe` is accepted as a deprecated name for `opencode-safe`). To start them from any folder, see the next section. Start the launcher from a project subdirectory permitted by its actual rules. Check its supported login and status commands before using them.

## Run the commands from anywhere

Install each launcher you use into `~/.local/bin`:

```bash
mkdir -p ~/.local/bin
install -m 700 launchers/agent-safe ~/.local/bin/claude-safe
install -m 700 launchers/agent-safe ~/.local/bin/chatgpt-safe
install -m 700 launchers/agent-safe ~/.local/bin/opencode-safe
# optional: the deprecated name, for old scripts
# install -m 700 launchers/agent-safe ~/.local/bin/ollama-safe
```

Add `~/.local/bin` to your `PATH` in `~/.bashrc`, once. The `grep` keeps the line from being added twice if you run this again:

```bash
grep -qxF 'export PATH="$HOME/.local/bin:$PATH"' ~/.bashrc \
  || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
```

Reload `~/.bashrc` in the terminal you have open. New terminals load it automatically:

```bash
source ~/.bashrc
```

Check that all three are found:

```bash
type -a claude-safe chatgpt-safe opencode-safe
```

Aliases are not needed. After updating the repository (`git pull`), run the `install` commands again so the installed copies match.

A persistent login needs a writable, consistently mounted named volume; an alias does not save login. A shared authentication volume lets containers for all projects using it read those credentials. Separate volumes offer more separation and require separate sign-ins. Sessions can expire. See [authentication](authentication.md), [troubleshooting](troubleshooting.md) and the README's [security notes](../README.md#what-this-does-not-protect-against).

For Windows, see the [WSL2 guide](windows.md).

The launchers default to `~/Desktop/Projects`; create a project subdirectory there, or set `PROJECTS_ROOT` to an existing projects directory. For example:

```bash
mkdir -p "$HOME/Desktop/Projects/example"
cd "$HOME/Desktop/Projects/example"
chatgpt-safe login
chatgpt-safe status
chatgpt-safe
```

Install it as `claude-safe` in the same way for the PHP image (`install -m 700 launchers/agent-safe "$HOME/.local/bin/claude-safe"`). Run those commands from the selected project directory and follow Claude's sign-in prompts. Its home volume is shared across projects using that launcher. The containers run as root within rootless Docker to map workspace access to the launching host user; rootless mode is still required. They have internet access. The Claude image includes Node.js 22 LTS and disable Claude Code's auto-updater, because the container filesystem is read-only: rebuild the image to update Claude Code. Images use mutable upstream tags and package versions, so builds are not fully reproducible. Dockerfile builds and launcher runtime behavior must be verified on your system.

After installation, follow the [real-host validation checklist](validation.md) to test images, launchers and sign-in.
