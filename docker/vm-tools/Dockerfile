# Adds QEMU and OS-build tools on top of an existing agent image. Build it once
# per agent image, for example:
#   docker build --build-arg BASE=claude-safe -t claude-safe-vm docker/vm-tools
# The launchers use these images only in VM mode (AGENT_SAFE_VM=1). The agent
# software comes from the same read-only software volume as normal sessions;
# it is compatible because this image is built on top of the agent image.
# Rebuild it after rebuilding its base image.
ARG BASE
FROM ${BASE}
RUN apt-get update && apt-get install -y --no-install-recommends \
        qemu-system-x86 qemu-system-arm qemu-utils ovmf qemu-efi-aarch64 \
        build-essential nasm bison flex bc cpio gdb libelf-dev libssl-dev \
        xorriso mtools dosfstools e2fsprogs p7zip-full \
        grub-common grub-pc-bin grub-efi-amd64-bin \
    && rm -rf /var/lib/apt/lists/*
COPY --chmod=755 vmctl /usr/local/bin/vmctl
# Disk images live in a dedicated named volume mounted here by the launcher.
ENV VM_DIR=/vm
