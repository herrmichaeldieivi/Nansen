"""Real descriptor-relative cgroup checks, NOT a production broker test."""
from dataclasses import replace
import subprocess
import pytest
from nansen.integrations.coordinator.containment.cgroup import MockCgroupBoundary,_root
from nansen.integrations.coordinator.containment.cgroup_fd import CgroupFD
from nansen.integrations.coordinator.containment.supervisor import ContainmentError


def cgroup_available():
    try:
        b=MockCgroupBoundary();b.close();return True
    except (OSError,subprocess.SubprocessError,ContainmentError):return False

pytestmark=pytest.mark.skipif(not cgroup_available(),reason='requires root-assisted cgroup v2')


def test_descriptor_checks_identity_and_empty_cgroup():
    b=MockCgroupBoundary()
    try:
        with CgroupFD(b.identity) as handle:assert handle.populated() is False
        with pytest.raises(ContainmentError):CgroupFD(replace(b.identity,inode=b.identity.inode+1))
        with pytest.raises(ContainmentError):CgroupFD(replace(b.identity,boot_id='wrong'))
        with pytest.raises(ContainmentError):CgroupFD(replace(b.identity,path=b.identity.path+'/../other'))
    finally:b.close()


def test_replaced_path_does_not_authorize_old_handle_to_touch_new_group():
    b=MockCgroupBoundary()
    try:
        with CgroupFD(b.identity) as handle:
            _root('rmdir',b.path)
            _root('mkdir',b.path)
            assert b.path.stat().st_ino!=b.identity.inode
            with pytest.raises(ContainmentError,match='identity changed'):
                handle.populated()
            with pytest.raises(ContainmentError,match='identity changed'):
                handle.kill()
    finally:b.close()
