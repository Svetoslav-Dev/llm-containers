# VM mode: testing and building operating systems

VM mode lets an agent boot and test operating systems with QEMU **inside its own sandbox container**. It is opt-in, off by default, and adds the following to a normal launch:

| Normal launch | With `AGENT_SAFE_VM=1` |
| --- | --- |
| Agent image (e.g. `claude-safe`) | VM image built on top of it (e.g. `claude-safe-vm`) with QEMU, UEFI firmware and OS-build tools |
| `--memory 4g`, `--pids-limit 512` | `--memory 12g` (set with `AGENT_SAFE_VM_MEMORY`), `--pids-limit 2048` |
| No VM storage | A persistent named volume for this project mounted at `/vm` for disk images |
| No devices | Still no devices; `/dev/kvm` only with `AGENT_SAFE_KVM=1` as well |

Everything else stays the same: rootless Docker check, one project bind mount at `/workspace/<folder-name>`, read-only root filesystem, all capabilities dropped, `no-new-privileges`.

```text
host (your user)                      rootless Docker container (agent)
────────────────                      ──────────────────────────────────────────
~/Desktop/Projects/myos ─── bind ───> /workspace/myos   kernel, bootloader, build output
volume <launcher>-vm-myos-<hash> ───> /vm          qcow2 disks (sparse, large)
/dev/kvm  (only AGENT_SAFE_KVM=1) ──> /dev/kvm     hardware acceleration
                                       │
                                       └─ qemu-system-x86_64 / -aarch64
                                            guest: serial console on the terminal,
                                            user-mode network (no ports on the host)
```

## Why not give the agent Docker or virt-manager?

- **Docker socket:** whoever controls the Docker API can start a container that mounts your home directory, which bypasses this sandbox. It is ruled out by the repository safeguards.
- **libvirt / virt-manager:** the `qemu:///system` socket is root-equivalent, and `qemu:///session` runs VMs outside the sandbox with your user's file access.
- **QEMU in the sandbox (this mode):** the agent can create, boot and break VMs, but they stay inside the same container limits. With KVM enabled the agent can also use the kernel's KVM interface, which adds kernel attack surface.

## Build the VM images

Build the normal agent image first, then layer the VM tools on top. The tags must match what the launcher expects:

```bash
docker build --build-arg BASE=claude-safe   -t claude-safe-vm   docker/vm-tools
docker build --build-arg BASE=codex-safe    -t codex-safe-vm    docker/vm-tools
docker build --build-arg BASE=ollama-safe   -t ollama-safe-vm   docker/vm-tools
```

Rebuild the VM image after rebuilding its base image, or it keeps the old tools. The agent itself comes from the same read-only software volume as normal sessions, so `<agent> update` covers both.

## Start a session in VM mode

```bash
cd ~/Desktop/Projects/myos
AGENT_SAFE_VM=1 claude-safe                                  # software emulation
AGENT_SAFE_VM=1 AGENT_SAFE_VM_MEMORY=24g claude-safe         # more RAM for bigger guests
AGENT_SAFE_VM=1 AGENT_SAFE_KVM=1 codex-safe                  # with KVM acceleration
```

`AGENT_SAFE_VM_MEMORY` covers the agent, build tools **and** every running guest. Leave a few GB on top of the guest's `--mem`.

**KVM in rootless Docker:** the container runs with your user's host permissions, so `/dev/kvm` must be readable and writable by your user. Check with `ls -l /dev/kvm`; many systemd-based distributions ship it as `crw-rw-rw-`. If it is limited to the `kvm` group, group membership may not carry into the rootless container. In that case leave KVM off (guests run slower but work), or review changing the device permissions yourself; the launcher does not change them. On WSL2, nested virtualization must be enabled before `/dev/kvm` appears.

## Disk space

Disk images live in a named volume called `<launcher>-vm-<project>-<hash>`, one for each launcher and project directory. Codex disks created when the command was still `chatgpt-safe` are named `chatgpt-safe-vm-<project>-<hash>`; `codex-safe` keeps using them. It survives container restarts, and different projects never share it. qcow2 disks are sparse: `vmctl create myos 64G` reserves nothing up front and only grows as the guest writes. Space actually comes from the rootless Docker data directory, usually `~/.local/share/docker`, so check the host before creating large disks:

```bash
df -h ~/.local/share/docker
docker system df -v          # per-volume usage
```

Build output such as kernels, ISOs and root filesystem images can stay in your project folder at `/workspace/<folder-name>` instead. The 1 GB `/tmp` tmpfs counts against memory and is not meant for disk images.

## `vmctl` inside the container

```bash
vmctl create myos 64G                          # sparse qcow2 disk in /vm
vmctl list                                     # disks and free space
vmctl boot myos --iso ./build/os.iso  # install/boot from an ISO
vmctl boot ./build/os.iso --snapshot  # boot an ISO or raw image directly, keep nothing
vmctl boot myos --uefi --mem 4G --cpus 4       # OVMF firmware instead of BIOS
vmctl boot myos --arch aarch64                 # ARM64 guest (UEFI)
vmctl boot x --kernel ./bzImage --initrd ./initrd.img --append "console=ttyS0"
vmctl boot myos --timeout 120 -- -s            # stop after 120 s; extra args go to QEMU (-s: gdb stub on :1234)
vmctl resize myos +32G
vmctl rm myos
```

Guests run headless: the serial console is on the terminal (send kernel output to `ttyS0` / `ttyAMA0`). Press **Ctrl-a x** to quit QEMU. Agents should use `--timeout` for automated boot tests so a hung guest cannot block the session. Guest networking is QEMU user-mode: outbound access works, but no ports open on the host.

## Mounting disk images

`mount`, loop devices and `qemu-nbd` need privileges the container does not have, and that is intentional. Use unprivileged tools that work on image files directly:

| Task | Tool |
| --- | --- |
| Build an ext4 image from a directory | `mkfs.ext4 -d rootfs/ disk.img 2G` |
| Read/write files in ext2/3/4 images | `debugfs -w disk.img` (`ls`, `write`, `rm`) |
| FAT / EFI system partitions | `mkfs.vfat -C esp.img 65536`, `mcopy -i esp.img BOOTX64.EFI ::/EFI/BOOT/` |
| Bootable ISO with GRUB | `grub-mkrescue -o os.iso isodir/` |
| Inspect or extract an ISO | `xorriso -indev os.iso -ls /`, `7z x os.iso` |
| Convert disk formats | `qemu-img convert -O qcow2 disk.img disk.qcow2` |
| Debug a kernel | `vmctl boot … -- -s -S` plus `gdb` → `target remote :1234` |

Other architectures, such as RISC-V or other QEMU targets, need extra packages in `docker/vm-tools/Dockerfile` and a rebuild.

## Not tested yet

The image build, QEMU boot, KVM passthrough under rootless Docker and the memory defaults have **not** been run on a real host. `vmctl` was checked only against mock QEMU binaries. Follow the [validation checklist](validation.md).
