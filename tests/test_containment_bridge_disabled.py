"""No in-process Playwright worker may use the durable bridge."""
import asyncio
import pytest
from nansen.integrations.coordinator.bridge import run_mock


def test_uncontained_durable_worker_bridge_is_disabled():
    with pytest.raises(RuntimeError,match='UNCONTAINED_DURABLE_WORKER_DISABLED'):
        asyncio.run(run_mock(None,None,None,None))
