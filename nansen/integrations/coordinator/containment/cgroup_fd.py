"""Descriptor-relative Linux cgroup-v2 operations for local MOCK tests only.

This removes a pathname reopen between identity validation and the filesystem
operation. It is not an independent privileged service, does not close cgroup
admission, and cannot establish that a subsequently recorded DB proof is safe.
"""
from __future__ import annotations
import os
import re
from pathlib import Path
from .supervisor import ContainmentError

ROOT='/sys/fs/cgroup'
_NAME=re.compile(r'nansen-mock-[0-9a-f]{24}\Z')

class CgroupFD:
    def __init__(self, identity):
        self.rootfd=None;self.dirfd=None;self.identity=identity
        try:
            if not identity.path.startswith(ROOT+'/') or not _NAME.fullmatch(identity.path[len(ROOT)+1:]):
                raise ContainmentError('invalid mock cgroup path')
            self.name=identity.path[len(ROOT)+1:]
            flags=os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC|os.O_NOFOLLOW
            self.rootfd=os.open(ROOT,flags)
            self.dirfd=os.open(self.name,flags,dir_fd=self.rootfd)
            self._check()
        except BaseException:
            self.close();raise

    def _check(self):
        if Path('/proc/sys/kernel/random/boot_id').read_text().strip()!=self.identity.boot_id:
            raise ContainmentError('cgroup boot identity changed')
        held=os.fstat(self.dirfd)
        try: current=os.stat(self.name,dir_fd=self.rootfd,follow_symlinks=False)
        except OSError as e: raise ContainmentError('registered cgroup is missing') from e
        if held.st_ino!=self.identity.inode or (current.st_dev,current.st_ino)!=(held.st_dev,held.st_ino):
            raise ContainmentError('registered cgroup identity changed')

    def populated(self):
        self._check()
        try:
            fd=os.open('cgroup.events',os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW,dir_fd=self.dirfd)
            try:data=os.read(fd,4096).decode('ascii')
            finally:os.close(fd)
            fields=dict(line.split() for line in data.splitlines())
            if fields.get('populated') not in ('0','1'): raise ContainmentError('cannot verify cgroup population')
            self._check()
            return fields['populated']=='1'
        except (OSError,UnicodeError,ValueError) as e:
            raise ContainmentError('cannot read cgroup events') from e

    def kill(self):
        """Write via the validated directory fd. Caller must hold OS authority."""
        self._check()
        try:
            fd=os.open('cgroup.kill',os.O_WRONLY|os.O_CLOEXEC|os.O_NOFOLLOW,dir_fd=self.dirfd)
            try:
                if os.write(fd,b'1')!=1:raise ContainmentError('short cgroup kill write')
            finally:os.close(fd)
        except OSError as e:raise ContainmentError('cannot kill registered cgroup') from e
        self._check()

    def close(self):
        if self.dirfd is not None:os.close(self.dirfd);self.dirfd=None
        if self.rootfd is not None:os.close(self.rootfd);self.rootfd=None

    def __enter__(self):return self
    def __exit__(self,*_):self.close()
