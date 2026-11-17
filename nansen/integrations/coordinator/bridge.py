"""Mock-only bridge from durable leases to the existing Playwright test worker."""
from .contracts import SignedMessage
from ..myassist_mock.execution import Command


def message(auth, action, worker_id, kind, sequence, payload=None):
    return auth.sign(worker_id=worker_id, action_id=action['action_id'], lease_id=action['lease_id'],
                     fencing_token=action['fencing_token'], sequence=sequence, kind=kind,
                     command_digest=action['command_digest'], payload=payload or {})

async def run_mock(coordinator, leased, worker, worker_id):
    """Disabled: an arbitrary in-process worker cannot prove containment.

    The fixed cgroup test workload is not a general durable execution bridge.
    Do not restore this function until a trusted launcher enforces containment.
    """
    raise RuntimeError('UNCONTAINED_DURABLE_WORKER_DISABLED')
