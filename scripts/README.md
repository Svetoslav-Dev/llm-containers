# Helper scripts

- `test-launchers-with-mock-docker.py`: run `python3 scripts/test-launchers-with-mock-docker.py` from the repository to check launcher arguments, project boundaries, the LAN filter rules, secret hiding and the `opencode-safe` management commands, using simulated `docker` and `nsenter` commands. It does not build images, start containers, or test authentication. It creates and removes its own temporary directory inside the repository.
- `test-inference-proxy.py`: run `python3 scripts/test-inference-proxy.py` to start the real `opencode-safe` inference proxy against a fake Ollama on `127.0.0.1` and check its allowlist, model checks, context rewriting and streaming. No Docker needed.
- `opencode-safe-check`: read-only preflight check for the `opencode-safe` setup on Debian (packages, rootless Docker, GPU permissions, images, volumes, launcher). It changes nothing.

No automatic installer is bundled: overwriting launchers or modifying Docker setup should be an explicit choice.
