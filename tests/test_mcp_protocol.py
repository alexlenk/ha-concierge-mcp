"""Tests for the MCP tool implementations."""
from __future__ import annotations

import json

import pytest
from homeassistant.components.recorder import get_instance

from custom_components.concierge_mcp import mcp_protocol
from custom_components.concierge_mcp.const import (
    DOMAIN,
    MAX_HISTORY_HOURS,
    MAX_HISTORY_STATES,
    TOOL_GET_HISTORY,
    TOOL_GET_STATE,
    TOOL_LIST_ENTITIES,
)
from tests.harness import MockConfigEntry, async_wait_recording_done


def _entry(hass, entities):
    entry = MockConfigEntry(domain=DOMAIN, data={"secret": "s"}, options={"entities": entities})
    entry.add_to_hass(hass)
    return entry


def test_list_tools_returns_fixed_v1_toolset() -> None:
    tools = mcp_protocol.list_tools()
    names = {t.name for t in tools}
    assert names == {TOOL_GET_STATE, TOOL_LIST_ENTITIES, TOOL_GET_HISTORY}


async def test_list_entities_reflects_allowlist(hass) -> None:
    hass.states.async_set("light.kitchen", "on", {"friendly_name": "Kitchen Light"})
    hass.states.async_set("light.not_exposed", "on", {"friendly_name": "Secret Light"})
    entry = _entry(hass, [{"entity_id": "light.kitchen", "read": True, "control": False}])

    content, is_error = await mcp_protocol.call_tool(hass, entry, TOOL_LIST_ENTITIES, {})

    assert is_error is False
    payload = json.loads(content[0].text)
    entity_ids = [e["entity_id"] for e in payload["entities"]]
    assert entity_ids == ["light.kitchen"]
    assert "light.not_exposed" not in entity_ids


async def test_list_entities_truncates_beyond_cap(hass) -> None:
    cap = mcp_protocol.MAX_LISTED_ENTITIES
    allowed = []
    for i in range(cap + 5):
        entity_id = f"sensor.entity_{i}"
        hass.states.async_set(entity_id, "on", {"friendly_name": f"Entity {i}"})
        allowed.append({"entity_id": entity_id, "read": True, "control": False})
    entry = _entry(hass, allowed)

    content, is_error = await mcp_protocol.call_tool(hass, entry, TOOL_LIST_ENTITIES, {})

    assert is_error is False
    payload = json.loads(content[0].text)
    assert len(payload["entities"]) == cap
    assert payload["truncated"] is True
    assert str(cap) in payload["message"]
    assert str(cap + 5) in payload["message"]


async def test_list_entities_under_cap_has_no_truncation_marker(hass) -> None:
    hass.states.async_set("light.kitchen", "on", {"friendly_name": "Kitchen Light"})
    entry = _entry(hass, [{"entity_id": "light.kitchen", "read": True, "control": False}])

    content, is_error = await mcp_protocol.call_tool(hass, entry, TOOL_LIST_ENTITIES, {})

    assert is_error is False
    payload = json.loads(content[0].text)
    assert "truncated" not in payload
    assert "message" not in payload


async def test_get_state_returns_state_for_allowed_entity(hass) -> None:
    hass.states.async_set("lock.front_door", "locked", {"friendly_name": "Front Door"})
    entry = _entry(hass, [{"entity_id": "lock.front_door", "read": True, "control": False}])

    content, is_error = await mcp_protocol.call_tool(
        hass, entry, TOOL_GET_STATE, {"entity_id": "lock.front_door"}
    )

    assert is_error is False
    payload = json.loads(content[0].text)
    assert payload["entity_id"] == "lock.front_door"
    assert payload["state"] == "locked"


async def test_get_state_includes_last_changed_and_last_updated(hass) -> None:
    """Same two ISO 8601 timestamps ha-dev-tools returns for a state (#54)."""
    hass.states.async_set("lock.front_door", "locked", {"battery": 90})
    hass.states.async_set("lock.front_door", "locked", {"battery": 80})  # attributes only
    entry = _entry(hass, [{"entity_id": "lock.front_door", "read": True, "control": False}])
    state = hass.states.get("lock.front_door")

    content, is_error = await mcp_protocol.call_tool(
        hass, entry, TOOL_GET_STATE, {"entity_id": "lock.front_door"}
    )

    assert is_error is False
    payload = json.loads(content[0].text)
    assert payload["last_changed"] == state.last_changed.isoformat()
    assert payload["last_updated"] == state.last_updated.isoformat()
    # An attribute-only change moves last_updated, not last_changed.
    assert state.last_updated > state.last_changed


async def test_get_state_filters_low_signal_attributes(hass) -> None:
    hass.states.async_set(
        "light.kitchen",
        "on",
        {
            "friendly_name": "Kitchen Light",
            "icon": "mdi:lightbulb",
            "entity_picture": "/local/kitchen.png",
            "supported_features": 63,
            "assumed_state": True,
            "attribution": "Data provided by Example",
            "brightness": 128,
        },
    )
    entry = _entry(hass, [{"entity_id": "light.kitchen", "read": True, "control": False}])

    content, is_error = await mcp_protocol.call_tool(
        hass, entry, TOOL_GET_STATE, {"entity_id": "light.kitchen"}
    )

    assert is_error is False
    attributes = json.loads(content[0].text)["attributes"]
    assert attributes == {"friendly_name": "Kitchen Light", "brightness": 128}


async def test_get_state_rejects_entity_outside_allowlist(hass) -> None:
    hass.states.async_set("lock.back_door", "locked", {})
    entry = _entry(hass, [])  # nothing allowlisted

    content, is_error = await mcp_protocol.call_tool(
        hass, entry, TOOL_GET_STATE, {"entity_id": "lock.back_door"}
    )

    assert is_error is True
    payload = json.loads(content[0].text)
    assert payload["error"] == "entity_not_allowed"


async def test_get_state_does_not_crash_on_missing_entity_id(hass) -> None:
    entry = _entry(hass, [])
    _content, is_error = await mcp_protocol.call_tool(hass, entry, TOOL_GET_STATE, {})
    assert is_error is True


@pytest.mark.parametrize("bad", [["lock.front_door"], {"id": "lock.front_door"}, 42])
async def test_get_state_rejects_non_string_entity_id(hass, bad) -> None:
    hass.states.async_set("lock.front_door", "locked", {})
    entry = _entry(hass, [{"entity_id": "lock.front_door", "read": True, "control": False}])

    content, is_error = await mcp_protocol.call_tool(hass, entry, TOOL_GET_STATE, {"entity_id": bad})

    assert is_error is True
    assert json.loads(content[0].text)["error"] == "invalid_arguments"


async def test_get_history_rejects_non_string_entity_id(hass) -> None:
    entry = _entry(hass, [{"entity_id": "lock.front_door", "read": True, "control": False}])

    content, is_error = await mcp_protocol.call_tool(
        hass, entry, TOOL_GET_HISTORY, {"entity_id": ["lock.front_door"]}
    )

    assert is_error is True
    assert json.loads(content[0].text)["error"] == "invalid_arguments"


async def test_get_state_reports_not_found_for_allowed_but_absent_entity(hass) -> None:
    entry = _entry(hass, [{"entity_id": "lock.ghost", "read": True, "control": False}])
    content, is_error = await mcp_protocol.call_tool(
        hass, entry, TOOL_GET_STATE, {"entity_id": "lock.ghost"}
    )
    assert is_error is True
    payload = json.loads(content[0].text)
    assert payload["error"] == "entity_not_found"


async def test_unknown_tool_returns_explicit_error_not_crash(hass) -> None:
    entry = _entry(hass, [])
    content, is_error = await mcp_protocol.call_tool(hass, entry, "delete_everything", {})
    assert is_error is True
    payload = json.loads(content[0].text)
    assert payload["error"] == "unknown_tool"


@pytest.mark.usefixtures("recorder_mock")
async def test_get_history_returns_state_transitions_for_allowed_entity(hass) -> None:
    entry = _entry(hass, [{"entity_id": "lock.front_door", "read": True, "control": False}])
    hass.states.async_set("lock.front_door", "locked", {})
    await hass.async_block_till_done()
    hass.states.async_set("lock.front_door", "unlocked", {})
    await async_wait_recording_done(hass)

    content, is_error = await mcp_protocol.call_tool(
        hass, entry, TOOL_GET_HISTORY, {"entity_id": "lock.front_door"}
    )

    assert is_error is False
    payload = json.loads(content[0].text)
    assert payload["entity_id"] == "lock.front_door"
    assert payload["hours"] == 24
    states = [entry["state"] for entry in payload["history"]]
    assert states == ["locked", "unlocked"]
    assert all("last_changed" in entry for entry in payload["history"])


@pytest.mark.usefixtures("recorder_mock")
async def test_get_history_rejects_entity_outside_allowlist(hass) -> None:
    hass.states.async_set("lock.back_door", "locked", {})
    await async_wait_recording_done(hass)
    entry = _entry(hass, [])  # nothing allowlisted

    content, is_error = await mcp_protocol.call_tool(
        hass, entry, TOOL_GET_HISTORY, {"entity_id": "lock.back_door"}
    )

    assert is_error is True
    payload = json.loads(content[0].text)
    assert payload["error"] == "entity_not_allowed"


@pytest.mark.usefixtures("recorder_mock")
async def test_get_history_does_not_crash_on_missing_entity_id(hass) -> None:
    entry = _entry(hass, [])
    _content, is_error = await mcp_protocol.call_tool(hass, entry, TOOL_GET_HISTORY, {})
    assert is_error is True


@pytest.mark.usefixtures("recorder_mock")
async def test_get_history_rejects_non_positive_hours(hass) -> None:
    entry = _entry(hass, [{"entity_id": "lock.front_door", "read": True, "control": False}])

    content, is_error = await mcp_protocol.call_tool(
        hass, entry, TOOL_GET_HISTORY, {"entity_id": "lock.front_door", "hours": 0}
    )

    assert is_error is True
    payload = json.loads(content[0].text)
    assert payload["error"] == "invalid_arguments"


@pytest.mark.usefixtures("recorder_mock")
async def test_get_history_clamps_hours_above_cap(hass) -> None:
    entry = _entry(hass, [{"entity_id": "lock.front_door", "read": True, "control": False}])
    hass.states.async_set("lock.front_door", "locked", {})
    await async_wait_recording_done(hass)

    content, is_error = await mcp_protocol.call_tool(
        hass,
        entry,
        TOOL_GET_HISTORY,
        {"entity_id": "lock.front_door", "hours": MAX_HISTORY_HOURS + 100},
    )

    assert is_error is False
    payload = json.loads(content[0].text)
    assert payload["hours"] == MAX_HISTORY_HOURS
    assert "message" in payload


@pytest.mark.usefixtures("recorder_mock")
async def test_get_history_truncates_beyond_cap(hass) -> None:
    entry = _entry(hass, [{"entity_id": "sensor.counter", "read": True, "control": False}])
    for i in range(MAX_HISTORY_STATES + 5):
        hass.states.async_set("sensor.counter", str(i), {})
    await async_wait_recording_done(hass)

    content, is_error = await mcp_protocol.call_tool(
        hass, entry, TOOL_GET_HISTORY, {"entity_id": "sensor.counter"}
    )

    assert is_error is False
    payload = json.loads(content[0].text)
    assert len(payload["history"]) == MAX_HISTORY_STATES
    assert payload["truncated"] is True
    # The most recent states are kept, not the oldest.
    assert payload["history"][-1]["state"] == str(MAX_HISTORY_STATES + 4)


async def test_get_history_unavailable_without_recorder(hass) -> None:
    """No recorder_mock fixture here — recorder is genuinely not set up."""
    entry = _entry(hass, [{"entity_id": "lock.front_door", "read": True, "control": False}])

    content, is_error = await mcp_protocol.call_tool(
        hass, entry, TOOL_GET_HISTORY, {"entity_id": "lock.front_door"}
    )

    assert is_error is True
    payload = json.loads(content[0].text)
    assert payload["error"] == "history_unavailable"


def _exclude_from_recorder(hass, entity_id: str) -> None:
    """Make the recorder's own check (is_entity_recorded) report entity_id as
    excluded, as `recorder: exclude:` would."""
    get_instance(hass).entity_filter = lambda candidate: candidate != entity_id


@pytest.mark.usefixtures("recorder_mock")
async def test_get_history_reports_entity_excluded_from_recorder(hass) -> None:
    """An excluded entity has no rows; an empty list would read like "nothing
    changed", so it is an explicit error instead (#53)."""
    entry = _entry(hass, [{"entity_id": "lock.front_door", "read": True, "control": False}])
    _exclude_from_recorder(hass, "lock.front_door")

    content, is_error = await mcp_protocol.call_tool(
        hass, entry, TOOL_GET_HISTORY, {"entity_id": "lock.front_door"}
    )

    assert is_error is True
    payload = json.loads(content[0].text)
    assert payload["error"] == "history_unavailable"
    assert "excluded from the recorder" in payload["message"]


@pytest.mark.usefixtures("recorder_mock")
async def test_get_history_keeps_rows_recorded_before_exclusion(hass) -> None:
    entry = _entry(hass, [{"entity_id": "lock.front_door", "read": True, "control": False}])
    hass.states.async_set("lock.front_door", "locked", {})
    await async_wait_recording_done(hass)
    _exclude_from_recorder(hass, "lock.front_door")

    content, is_error = await mcp_protocol.call_tool(
        hass, entry, TOOL_GET_HISTORY, {"entity_id": "lock.front_door"}
    )

    assert is_error is False
    payload = json.loads(content[0].text)
    assert [item["state"] for item in payload["history"]] == ["locked"]
    assert "now excluded from the recorder" in payload["message"]


@pytest.mark.usefixtures("recorder_mock")
async def test_get_history_exclusion_note_is_added_to_existing_message(hass) -> None:
    entry = _entry(hass, [{"entity_id": "lock.front_door", "read": True, "control": False}])
    hass.states.async_set("lock.front_door", "locked", {})
    await async_wait_recording_done(hass)
    _exclude_from_recorder(hass, "lock.front_door")

    content, _is_error = await mcp_protocol.call_tool(
        hass,
        entry,
        TOOL_GET_HISTORY,
        {"entity_id": "lock.front_door", "hours": MAX_HISTORY_HOURS + 1},
    )

    message = json.loads(content[0].text)["message"]
    assert message.startswith("Requested window exceeds")
    assert message.endswith("changes after that are not in this history.")
