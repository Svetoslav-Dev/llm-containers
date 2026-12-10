# Windows 11 setup with WSL2

Run the Linux Bash launchers inside Debian or Ubuntu on WSL2, not directly in PowerShell. Review the Dockerfiles and launchers before building or launching.

## 1. Install WSL2

In administrator PowerShell, run:

```powershell
wsl --install -d Debian
wsl --list --verbose
```

Restart if prompted, open Debian, and create a Linux user. Confirm the distribution shows version 2; if necessary, run `wsl --set-version Debian 2`. See [Microsoft's WSL installation guide](https://learn.microsoft.com/windows/wsl/install).

## 2. Configure Docker

In the WSL terminal, follow Docker's [rootless Engine setup](https://docs.docker.com/engine/security/rootless/) and prerequisites for the distribution. Check:

```bash
docker version
docker info --format '{{json .SecurityOptions}}'
```

The options must include `name=rootless`, or the launchers refuse to start. Docker Desktop's [WSL integration](https://docs.docker.com/desktop/features/wsl/) is a different setup and does not automatically satisfy that check. Do not bypass it; a different Windows launcher requires separate security review.

## 3. Build and launch inside WSL

Keep the repository and your projects in the WSL Linux filesystem, not under `/mnt/c`: it is much faster, and the Windows drive is not mounted into the agent. `~/Desktop/Projects` in WSL is a Linux folder, not your Windows Desktop. Open it from Windows Explorer as `\\wsl$\Debian\home\<user>\Desktop\Projects`.

Then follow the [Linux guide](linux.md#2-get-the-repository) from step 2, inside the WSL terminal: build the images, install the commands into `~/.local/bin` and start a session. Logins are kept in Docker volumes inside WSL; see [logins](authentication.md).

Linux containers in WSL build and test Linux applications. They do not by themselves produce or test a native Windows executable or Windows WebView2 behavior. Avoid mounting the Windows user profile, drive root, or Docker socket to work around missing tools.
