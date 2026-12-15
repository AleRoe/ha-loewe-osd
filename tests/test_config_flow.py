"""Tests for the Loewe OSD config and options flows."""

from __future__ import annotations

import errno
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.loewe_osd.const import (
    CONF_BAUDRATE,
    CONF_DEVICE,
    CONF_ENTRY_POINT_DESCRIPTION,
    CONF_ENTRY_POINT_ENABLED,
    CONF_ENTRY_POINT_MANAGED_SLOTS,
    CONF_ENTRY_POINT_NAME,
    CONF_ENTRY_POINT_REMOTE_KEY,
    CONF_ENTRY_POINT_SLOT,
    CONF_MENU_ENABLED,
    CONF_MENU_ENTITY_IDS,
    CONF_MENU_TITLE,
    CONF_PARITY,
    CONF_STOPBITS,
    DOMAIN,
)
from custom_components.loewe_osd.protocol import ProtocolError

DEVICE = "/dev/serial/by-id/usb-Loewe"
SERIAL_INPUT = {
    CONF_DEVICE: DEVICE,
    CONF_BAUDRATE: 9600,
    CONF_PARITY: "N",
    CONF_STOPBITS: "1",
}
SERIAL_DATA = {**SERIAL_INPUT, CONF_STOPBITS: 1}
OPTIONS_INPUT = {
    CONF_ENTRY_POINT_ENABLED: True,
    CONF_ENTRY_POINT_SLOT: "0",
    CONF_ENTRY_POINT_NAME: "Home Assistant",
    CONF_ENTRY_POINT_DESCRIPTION: "Living room",
    CONF_ENTRY_POINT_REMOTE_KEY: "",
    CONF_MENU_ENABLED: True,
    CONF_MENU_TITLE: "Home Assistant",
    CONF_MENU_ENTITY_IDS: ["light.living_room"],
}


@pytest.fixture(autouse=True)
def mock_setup_entry() -> AsyncMock:
    """Isolate flow behavior from dependency and physical-entry setup."""
    with (
        patch(
            "homeassistant.config_entries.async_process_deps_reqs",
            new_callable=AsyncMock,
        ),
        patch(
            "homeassistant.setup.async_process_deps_reqs",
            new_callable=AsyncMock,
        ),
        patch(
            "custom_components.loewe_osd.async_setup_entry",
            new_callable=AsyncMock,
            return_value=True,
        ) as mock_setup,
    ):
        yield mock_setup


async def _start_user_flow(hass: HomeAssistant) -> dict:
    """Start the user flow and return its serial form."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "serial"
    return result


@pytest.fixture
async def mocked_user_flow(
    hass: HomeAssistant,
) -> tuple[dict, AsyncMock, AsyncMock, AsyncMock]:
    """Start a flow through HA's loader, then mock its physical connection."""
    result = await _start_user_flow(hass)
    config_flow_module = sys.modules["custom_components.loewe_osd.config_flow"]
    with (
        patch.object(
            config_flow_module,
            "async_scan_serial_ports",
            new_callable=AsyncMock,
            return_value=[SimpleNamespace(device=DEVICE)],
        ) as mock_scan,
        patch.object(config_flow_module, "LoeweConnection") as connection_class,
    ):
        connection = connection_class.return_value
        connection.start = AsyncMock()
        connection.close = AsyncMock()
        yield result, mock_scan, connection.start, connection.close


async def test_user_flow_success(
    hass: HomeAssistant, mocked_user_flow: tuple[dict, AsyncMock, AsyncMock, AsyncMock]
) -> None:
    """Test successful serial setup."""
    result, mock_serial_inventory, mock_start, mock_close = mocked_user_flow
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], SERIAL_INPUT
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Local serial"
    assert result["data"] == SERIAL_DATA
    assert result["result"].unique_id is None
    mock_serial_inventory.assert_awaited_once()
    mock_start.assert_awaited_once()
    mock_close.assert_awaited_once()


async def test_duplicate_entry_aborts(hass: HomeAssistant) -> None:
    """Test that the single supported entry cannot be duplicated."""
    MockConfigEntry(domain=DOMAIN, data=SERIAL_DATA).add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


async def test_serial_inventory_error_recovers(
    hass: HomeAssistant,
    mocked_user_flow: tuple[dict, AsyncMock, AsyncMock, AsyncMock],
) -> None:
    """Test recovery when Home Assistant cannot initially list connections."""
    result, mock_serial_inventory, _mock_start, _mock_close = mocked_user_flow
    mock_serial_inventory.side_effect = [
        OSError("inventory unavailable"),
        [SimpleNamespace(device=DEVICE)],
    ]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], SERIAL_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "serial_connections_unavailable"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], SERIAL_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_disappeared_serial_connection_recovers(
    hass: HomeAssistant,
    mocked_user_flow: tuple[dict, AsyncMock, AsyncMock, AsyncMock],
) -> None:
    """Test recovery when the selected connection temporarily disappears."""
    result, mock_serial_inventory, _mock_start, _mock_close = mocked_user_flow
    mock_serial_inventory.side_effect = [
        [],
        [SimpleNamespace(device=DEVICE)],
    ]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], SERIAL_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_DEVICE: "serial_connection_unavailable"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], SERIAL_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("exception", "error"),
    [
        (FileNotFoundError(), "serial_port_not_found"),
        (PermissionError(), "serial_port_permission_denied"),
        (OSError(errno.EBUSY, "busy"), "serial_port_busy"),
        (TimeoutError(), "cannot_connect"),
        (ProtocolError("invalid status"), "cannot_connect"),
    ],
)
async def test_connection_errors_recover(
    hass: HomeAssistant,
    mocked_user_flow: tuple[dict, AsyncMock, AsyncMock, AsyncMock],
    exception: BaseException,
    error: str,
) -> None:
    """Test every connection error and successful recovery."""
    result, _mock_scan, mock_start, mock_close = mocked_user_flow
    mock_start.side_effect = [exception, None]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], SERIAL_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], SERIAL_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_close.await_count == 2


def _add_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Add the configured serial entry used by options-flow tests."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Local serial",
        data=SERIAL_DATA,
        options={CONF_ENTRY_POINT_MANAGED_SLOTS: [1, 2]},
    )
    entry.add_to_hass(hass)
    return entry


async def test_options_flow_success(hass: HomeAssistant) -> None:
    """Test successful options update and managed-slot normalization."""
    entry = _add_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], OPTIONS_INPUT
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        **OPTIONS_INPUT,
        CONF_ENTRY_POINT_SLOT: 0,
        CONF_ENTRY_POINT_MANAGED_SLOTS: [0, 1],
    }


@pytest.mark.parametrize(
    ("invalid_options", "field", "error"),
    [
        (
            {**OPTIONS_INPUT, CONF_MENU_ENTITY_IDS: []},
            CONF_MENU_ENTITY_IDS,
            "menu_entities_required",
        ),
        (
            {
                **OPTIONS_INPUT,
                CONF_MENU_ENTITY_IDS: [f"sensor.item_{index}" for index in range(11)],
            },
            CONF_MENU_ENTITY_IDS,
            "too_many_menu_entities",
        ),
    ],
)
async def test_options_errors_recover(
    hass: HomeAssistant,
    invalid_options: dict,
    field: str,
    error: str,
) -> None:
    """Test each options validation error and successful recovery."""
    entry = _add_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], invalid_options
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {field: error}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], OPTIONS_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
