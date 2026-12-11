"""Home Assistant test helpers, from whichever test harness is installed.

CI runs this suite twice (see ``.github/workflows/test.yml``):

- against the oldest supported Home Assistant (``hacs.json``) with the
  community ``pytest-homeassistant-custom-component`` harness, which stops
  at HA 2026.10.x, and
- against the current Home Assistant with ``pytest-homeassistant``, the
  harness Home Assistant core publishes itself from 2026.11 on.

Both expose the same helpers under different package names. Test modules
import them from here so neither harness needs its own copy of the tests.
Install only one harness per environment.
"""
from __future__ import annotations

try:
    from pytest_homeassistant.common import MockConfigEntry
    from pytest_homeassistant.components.recorder.common import (
        async_wait_recording_done,
    )
except ModuleNotFoundError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from pytest_homeassistant_custom_component.components.recorder.common import (
        async_wait_recording_done,
    )

__all__ = ["MockConfigEntry", "async_wait_recording_done"]
