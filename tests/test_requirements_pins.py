"""The test environment must match what its Home Assistant version ships.

requirements_test_minimum.txt and requirements_test_latest.txt pin the
packages of the HA integrations this suite sets up next to ours (FR-8 and
get_history): mcp_server, conversation and recorder. Dependabot ignores
those pins on purpose but still proposes harness bumps, which move
``homeassistant``. Home Assistant's test harness skips its own requirement
installs, so nothing else would notice pins drifting away from what that
HA release actually runs with (issue #58).
"""
from __future__ import annotations

import importlib.util
import json
from importlib.metadata import version
from pathlib import Path

import homeassistant.components
import pytest
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from packaging.requirements import Requirement

ROOT = Path(__file__).parent.parent
COMPONENTS_DIR = Path(homeassistant.components.__file__).parent
COMPANION_COMPONENTS = ("mcp_server", "conversation", "recorder")


@pytest.mark.parametrize("component", COMPANION_COMPONENTS)
def test_companion_pins_match_installed_home_assistant(component: str) -> None:
    manifest = json.loads((COMPONENTS_DIR / component / "manifest.json").read_text())
    mismatches = []
    for line in manifest["requirements"]:
        requirement = Requirement(line)
        installed = version(requirement.name)
        if not requirement.specifier.contains(installed, prereleases=True):
            mismatches.append(f"{requirement.name}: installed {installed}, HA wants {requirement.specifier}")
    assert not mismatches, (
        f"Update the requirements_test_*.txt pins to HA {MAJOR_VERSION}.{MINOR_VERSION}'s "
        f"{component}/manifest.json: " + "; ".join(mismatches)
    )


@pytest.mark.skipif(
    importlib.util.find_spec("pytest_homeassistant_custom_component") is None,
    reason="only the minimum environment uses pytest-homeassistant-custom-component",
)
def test_minimum_environment_runs_the_minimum_home_assistant() -> None:
    """The minimum CI job must test the release hacs.json names as minimum."""
    minimum = json.loads((ROOT / "hacs.json").read_text())["homeassistant"]
    major, minor = (int(part) for part in minimum.split(".")[:2])
    assert (MAJOR_VERSION, MINOR_VERSION) == (major, minor), (
        f"hacs.json says {minimum}, but this environment runs HA "
        f"{MAJOR_VERSION}.{MINOR_VERSION}: move requirements_test_minimum.txt with the minimum"
    )
