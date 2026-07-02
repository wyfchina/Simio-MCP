from __future__ import annotations

import pytest

from simio_mcp.jobs import shutdown_job_manager


@pytest.fixture(autouse=True)
def _shutdown_global_job_manager():
    yield
    shutdown_job_manager()
