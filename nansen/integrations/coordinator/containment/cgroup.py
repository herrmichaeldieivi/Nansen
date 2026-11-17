"""Root-assisted local MOCK tests of cgroup-v2 containment, not a service boundary.

The untrusted worker is started without root and with no_new_privs. This helper
uses sudo only for local test setup/kill/cleanup; no real data or live provider.
"""
from __future__ import annotations
import os
import re
import secrets
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from .supervisor import MockNamespaceSupervisor, ContainmentError

ROOT=Path('/sys/fs/cgroup')


def _root(*args):
    return subprocess.run(['sudo','-n',*map(str,args)],check=True,capture_output=True,text=True)

@dataclass(frozen=True)
class CgroupIdentity:
    path: str
    inode: int
    boot_id: str

class MockCgroupBoundary:
    def __init__(self):
        self.path=ROOT/('nansen-mock-'+secrets.token_hex(12))
        _root('mkdir',self.path)
        try:
            if not (self.path/'cgroup.kill').exists() or not (self.path/'cgroup.events').exists():
                raise ContainmentError('cgroup v2 kill/events not available')
            self.identity=CgroupIdentity(str(self.path),self.path.stat().st_ino,Path('/proc/sys/kernel/random/boot_id').read_text().strip())
        except BaseException:
            _root('rmdir',self.path);raise

    def launch(self,url,delay=30):
        uid,gid=os.getuid(),os.getgid()
        # Join the cgroup while privileged before dropping credentials and fork.
        # no_new_privs prevents sudo/setuid elevation in the child (test-only).
        script='printf "%s\\n" "$$" > "$1/cgroup.procs"; shift; uid="$1"; gid="$2"; home="$3"; shift 3; exec setpriv --reuid="$uid" --regid="$gid" --init-groups --no-new-privs env HOME="$home" "$@"'
        prefix=['sudo','-n','sh','-c',script,'sh',str(self.path),str(uid),str(gid),os.path.expanduser('~')]

        return MockNamespaceSupervisor(url,delay=delay,_test_launcher_prefix=prefix)

    def kill(self):
        kill_registered(self.identity)

    def close(self):
        _root('rmdir',self.path)


def identity_matches(identity: CgroupIdentity) -> bool:
    """Check a fixed mock identity through an open directory descriptor."""
    from .cgroup_fd import CgroupFD
    try:
        with CgroupFD(identity) as h:
            os.stat('cgroup.events',dir_fd=h.dirfd,follow_symlinks=False)
            os.stat('cgroup.kill',dir_fd=h.dirfd,follow_symlinks=False)
            return True
    except (OSError,ContainmentError):
        return False


def verify_empty(identity: CgroupIdentity) -> bool:
    """Read events relative to validated fd; this does NOT prove no re-entry."""
    from .cgroup_fd import CgroupFD
    try:
        with CgroupFD(identity) as h:return not h.populated()
    except (OSError,ContainmentError):return False


def kill_registered(identity: CgroupIdentity):
    """TEST ONLY: privileged helper validates and kills through the same fd.

    This is not an independent service; sudo and process ownership here are not
    a deployment trust boundary. It does not by itself authorise DB evidence.
    """
    _root(sys.executable,'-m','nansen.integrations.coordinator.containment.cgroup_fd_kill',
          identity.path,identity.inode,identity.boot_id)
