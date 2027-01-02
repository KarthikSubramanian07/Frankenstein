"""What a test needs beyond the repository. Each missing piece skips with its name, so the rest runs anywhere (CI too)."""
import subprocess

import pytest

from lab.referee.core import CONTAINER, SECRETS


def pytest_configure(config):
    config.addinivalue_line("markers", "integration: compiles with the pinned toolchain in the frank-lab container")


@pytest.fixture(scope="session")
def lab_container():
    """The container with the pinned devkitARM toolchain."""
    try:
        up = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", CONTAINER], capture_output=True, text=True,
                            timeout=20).stdout.strip() == "true"
    except (OSError, subprocess.TimeoutExpired):
        up = False
    if not up:
        pytest.skip(f"the {CONTAINER} container is not running (lab/setup_referee.sh)")


@pytest.fixture(scope="session")
def answer_key():
    """lab/secrets: original names and source. Private, only on Lane A's machine."""
    if not (SECRETS / "names.json").exists():
        pytest.skip("the private answer key (lab/secrets) is not on this machine")
