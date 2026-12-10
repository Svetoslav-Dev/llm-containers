# Helper scripts

- `test-launchers-with-mock-docker.sh`: run `bash scripts/test-launchers-with-mock-docker.sh` from the repository. It tests the launcher with simulated `docker`, `nsenter` and `npm` commands:
  - launcher names, project boundaries and workspace mapping
  - login and software volumes, `--version` and `update` (including failures, switching back and concurrent updates)
  - security flags, the LAN filter rules and fail-closed checks
  - secret hiding, VM mode and `ollama-safe server`

  It doesn't build images, start containers or test real network isolation (see `docs/validation.md`). It creates and removes its own temporary directory inside the repository.
- `ollama-safe-check`: read-only preflight check for the `ollama-safe` setup on Debian, Ubuntu and Mint (packages, `br_netfilter`, rootless Docker, GPU permissions, images, OpenCode, launcher). It changes nothing.

No automatic installer is bundled: overwriting launchers or modifying Docker setup should be an explicit choice.
