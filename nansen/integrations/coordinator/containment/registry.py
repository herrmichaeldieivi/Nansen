"""Fail-closed mock registry pending a separately trusted launcher/broker.

The previous coordinator-owned INSERT/UPDATE activation path has been removed.
A coordinator cannot provide a cgroup path and declare it authoritative.
"""
from .supervisor import ContainmentError


def register(*args,**kwargs):
    raise ContainmentError('TRUSTED_LAUNCHER_NOT_IMPLEMENTED')


def activate(*args,**kwargs):
    raise ContainmentError('TRUSTED_LAUNCHER_NOT_IMPLEMENTED')


def launch_registered(*args,**kwargs):
    raise ContainmentError('TRUSTED_LAUNCHER_NOT_IMPLEMENTED')


def request_termination(co,lease_id):
    """Request revocation via the coordinator's restricted procedure only."""
    return co.revoke(lease_id)


def verify_and_record(verifier,lease_id):
    from .authority import MockVerifier
    if not isinstance(verifier,MockVerifier):
        raise ContainmentError('separate verifier identity required')
    return verifier.verify_and_record(lease_id)
