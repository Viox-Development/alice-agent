#!/usr/bin/env python3
"""The system calls ALICE's browser containers may use: Podman's own list, minus what no program of a person needs and
where the kernel's holes of the last years were. Written by workspace-setup.sh to /etc/alice-ws/app-seccomp.json.

    python3 -I app-seccomp.py /usr/share/containers/seccomp.json > app-seccomp.json

The rules of Podman's list that need a capability never match here (the containers have none). On top of it:
no new namespaces (they would give a person a private root and with it nf_tables, mounts...), no io_uring, no kernel
keyrings, no userfaultfd, no performance counters, no ptrace, and sockets only for IP, Unix and reading the container's own addresses
(socketcall, the 32-bit way to make one, has its arguments in memory, where a filter can't look).
"""
from __future__ import annotations

import json
import sys

NEVER = {"add_key", "bpf", "fanotify_init", "fsconfig", "fsmount", "fsopen", "fspick", "io_uring_enter",
         "io_uring_register", "io_uring_setup", "keyctl", "kcmp", "mount", "mount_setattr", "move_mount", "move_pages",
         "name_to_handle_at", "open_by_handle_at", "open_tree", "perf_event_open", "pidfd_getfd", "pivot_root",
         "process_madvise", "process_vm_readv", "process_vm_writev", "ptrace", "quotactl", "quotactl_fd", "request_key",
         "setns", "socketcall", "umount", "umount2", "unshare", "userfaultfd", "vmsplice", "acct", "chroot", "swapon", "swapoff",
         "init_module", "finit_module", "delete_module", "kexec_load", "kexec_file_load", "syslog"}
FAMILIES = (1, 2, 10)  # AF_UNIX, AF_INET, AF_INET6
AF_NETLINK, NETLINK_ROUTE = 16, 0  # getifaddrs reads the container's own addresses with it
CLONE_NEW = 0x7E020000  # CLONE_NEWNS | NEWCGROUP | NEWUTS | NEWIPC | NEWUSER | NEWPID | NEWNET
ENOSYS = 38  # as Podman answers an unknown call, so that libraries fall back to an older one


def tighten(profile: dict) -> dict:
    out = {k: v for k, v in profile.items() if k != "syscalls"}
    rules = []
    for rule in profile["syscalls"]:
        if (rule.get("includes") or {}).get("caps"):
            continue  # only for containers with that capability
        names = [n for n in rule["names"] if n not in NEVER and n not in ("socket", "clone", "clone3")]
        if names:
            rules.append({**rule, "names": names})
    allow = "SCMP_ACT_ALLOW"
    rules += [{"names": ["socket"], "action": allow, "args": [{"index": 0, "value": f, "op": "SCMP_CMP_EQ"}]}
              for f in FAMILIES]
    rules.append({"names": ["socket"], "action": allow, "args": [
        {"index": 0, "value": AF_NETLINK, "op": "SCMP_CMP_EQ"}, {"index": 2, "value": NETLINK_ROUTE, "op": "SCMP_CMP_EQ"}]})
    rules.append({"names": ["clone"], "action": allow,
                  "args": [{"index": 0, "value": CLONE_NEW, "valueTwo": 0, "op": "SCMP_CMP_MASKED_EQ"}]})
    # clone3 takes its flags in memory, where a filter can't look; ENOSYS makes the C library use clone instead
    rules.append({"names": ["clone3"], "action": "SCMP_ACT_ERRNO", "errnoRet": ENOSYS})
    return {**out, "defaultAction": "SCMP_ACT_ERRNO", "syscalls": rules}


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        json.dump(tighten(json.load(f)), sys.stdout, indent=1)
