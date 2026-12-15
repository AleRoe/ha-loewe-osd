"""Tests for the Loewe OSD config and menu-subentry flows."""

from __future__ import annotations

import errno
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    SOURCE_USER,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.selector import SelectSelector
from pytest_homeassistant.common import MockConfigEntry

from custom_components.loewe_osd.const import (
    CONF_BAUDRATE,
    CONF_DEVICE,
    CONF_ENTRY_POINT_DESCRIPTION,
    CONF_ENTRY_POINT_NAME,
    CONF_ENTRY_POINT_REMOTE_KEY,
    CONF_ENTRY_POINT_SLOT,
    CONF_MENU_ENTITY_IDS,
    CONF_MENU_TITLE,
    CONF_PARITY,
    CONF_STOPBITS,
    DOMAIN,
    SUBENTRY_TYPE_MENU,
)
from custom_components.loewe_osd.protocol import ProtocolError

DEVICE = "/dev/serial/by-id/usb-Loewe"
SERIAL_PORT = SimpleNamespace(
    device=DEVICE,
    interface_description="Loewe Control Interface",
    description="USB serial adapter",
    manufacturer="Loewe",
    serial_number="TV123",
)
SERIAL_INPUT = {
    CONF_DEVICE: DEVICE,
    CONF_BAUDRATE: 9600,
    CONF_PARITY: "N",
    CONF_STOPBITS: "1",
}
SERIAL_DATA = {**SERIAL_INPUT, CONF_STOPBITS: 1}
MENU_INPUT = {
    CONF_ENTRY_POINT_SLOT: "0",
    CONF_ENTRY_POINT_NAME: "Home Assistant",
    CONF_ENTRY_POINT_DESCRIPTION: "Living room",
    CONF_ENTRY_POINT_REMOTE_KEY: "",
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
    with (
        patch(
            "custom_components.loewe_osd.config_flow.async_scan_serial_ports",
            new_callable=AsyncMock,
            return_value=[SERIAL_PORT],
        ) as mock_scan,
        patch(
            "custom_components.loewe_osd.config_flow.LoeweConnection"
        ) as connection_class,
    ):
        result = await _start_user_flow(hass)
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
    assert result["title"] == "Loewe TV"
    assert result["data"] == SERIAL_DATA
    assert result["result"].unique_id is None
    assert mock_serial_inventory.await_count == 2
    mock_start.assert_awaited_once()
    mock_close.assert_awaited_once()


async def test_serial_form_only_lists_available_connections(
    hass: HomeAssistant,
    mocked_user_flow: tuple[dict, AsyncMock, AsyncMock, AsyncMock],
) -> None:
    """Test that the serial field cannot accept a manually entered value."""
    result, _mock_scan, _mock_start, _mock_close = mocked_user_flow
    device_field = next(
        field for field in result["data_schema"].schema if field.schema == CONF_DEVICE
    )
    device_selector = result["data_schema"].schema[device_field]

    assert isinstance(device_selector, SelectSelector)
    assert device_selector.config["options"] == [
        {"value": DEVICE, "label": "Loewe Control Interface (TV123)"}
    ]
    assert device_selector.config["custom_value"] is False


async def test_serial_form_uses_friendly_fallback_labels(
    hass: HomeAssistant,
) -> None:
    """Hide internal local and network paths when metadata has no useful name."""
    ports = [
        SimpleNamespace(
            device="/dev/ttyAMA10",
            interface_description=None,
            description="ttyAMA10",
            manufacturer=None,
            serial_number=None,
        ),
        SimpleNamespace(
            device="/dev/ttyAMA11",
            interface_description=None,
            description="ttyAMA11",
            manufacturer=None,
            serial_number=None,
        ),
        SimpleNamespace(
            device="socket://192.0.2.1:6638",
            interface_description=None,
            description=None,
            manufacturer=None,
            serial_number=None,
        ),
    ]
    with patch(
        "custom_components.loewe_osd.config_flow.async_scan_serial_ports",
        new_callable=AsyncMock,
        return_value=ports,
    ):
        result = await _start_user_flow(hass)

    device_field = next(
        field for field in result["data_schema"].schema if field.schema == CONF_DEVICE
    )
    device_selector = result["data_schema"].schema[device_field]
    assert device_selector.config["options"] == [
        {"value": "/dev/ttyAMA10", "label": "Local serial port"},
        {"value": "/dev/ttyAMA11", "label": "Local serial port (2)"},
        {
            "value": "socket://192.0.2.1:6638",
            "label": "Network serial connection",
        },
    ]


async def test_no_serial_connections_available(hass: HomeAssistant) -> None:
    """Test the empty inventory form cannot accept a connection."""
    with patch(
        "custom_components.loewe_osd.config_flow.async_scan_serial_ports",
        new_callable=AsyncMock,
        return_value=[],
    ):
        result = await _start_user_flow(hass)

    assert result["errors"] == {"base": "serial_connections_not_found"}
    device_field = next(
        field for field in result["data_schema"].schema if field.schema == CONF_DEVICE
    )
    device_selector = result["data_schema"].schema[device_field]
    assert device_selector.config["options"] == []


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
        [SERIAL_PORT],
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
        [SERIAL_PORT],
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


def _menu_subentry_data(
    slot: int, *, remote_key: str = "", name: str = "Home Assistant"
) -> dict:
    """Build stored menu data."""
    return {
        **MENU_INPUT,
        CONF_ENTRY_POINT_SLOT: slot,
        CONF_ENTRY_POINT_NAME: name,
        CONF_ENTRY_POINT_REMOTE_KEY: remote_key,
    }


def _add_entry(
    hass: HomeAssistant, menu_data: list[dict] | None = None
) -> MockConfigEntry:
    """Add a loaded serial entry used by subentry-flow tests."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Loewe TV",
        data=SERIAL_DATA,
        state=ConfigEntryState.LOADED,
        subentries_data=[
            {
                "data": data,
                "subentry_type": SUBENTRY_TYPE_MENU,
                "title": data[CONF_ENTRY_POINT_NAME],
                "unique_id": f"slot_{data[CONF_ENTRY_POINT_SLOT]}",
            }
            for data in menu_data or []
        ],
    )
    entry.add_to_hass(hass)
    return entry


async def _start_menu_flow(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    """Start the native add-subentry flow."""
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE_MENU), context={"source": SOURCE_USER}
    )


async def test_menu_subentry_flow_success(hass: HomeAssistant) -> None:
    """Test adding an OSD menu through Home Assistant's subentry UI."""
    entry = _add_entry(hass)
    result = await _start_menu_flow(hass, entry)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], MENU_INPUT
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Home Assistant"
    assert result["unique_id"] == "slot_0"
    assert result["data"] == {**MENU_INPUT, CONF_ENTRY_POINT_SLOT: 0}
    assert len(entry.get_subentries_of_type(SUBENTRY_TYPE_MENU)) == 1


@pytest.mark.parametrize(
    ("invalid_menu", "field", "error"),
    [
        (
            {**MENU_INPUT, CONF_ENTRY_POINT_NAME: "  "},
            CONF_ENTRY_POINT_NAME,
            "menu_name_required",
        ),
        (
            {**MENU_INPUT, CONF_MENU_TITLE: "  "},
            CONF_MENU_TITLE,
            "menu_title_required",
        ),
        (
            {**MENU_INPUT, CONF_MENU_ENTITY_IDS: []},
            CONF_MENU_ENTITY_IDS,
            "menu_entities_required",
        ),
        (
            {
                **MENU_INPUT,
                CONF_MENU_ENTITY_IDS: [f"sensor.item_{index}" for index in range(11)],
            },
            CONF_MENU_ENTITY_IDS,
            "too_many_menu_entities",
        ),
    ],
)
async def test_menu_errors_recover(
    hass: HomeAssistant,
    invalid_menu: dict,
    field: str,
    error: str,
) -> None:
    """Test each menu validation error and successful recovery."""
    entry = _add_entry(hass)
    result = await _start_menu_flow(hass, entry)

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], invalid_menu
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {field: error}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], MENU_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_menu_subentry_requires_loaded_entry(hass: HomeAssistant) -> None:
    """Test that a menu cannot be added while the TV entry is unavailable."""
    entry = MockConfigEntry(domain=DOMAIN, data=SERIAL_DATA)
    entry.add_to_hass(hass)

    result = await _start_menu_flow(hass, entry)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "entry_not_loaded"


async def test_menu_subentry_aborts_when_both_slots_are_used(
    hass: HomeAssistant,
) -> None:
    """Test that Home Assistant offers no third OSD menu."""
    entry = _add_entry(
        hass, [_menu_subentry_data(0), _menu_subentry_data(1, name="Doorbell")]
    )

    result = await _start_menu_flow(hass, entry)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "all_menu_slots_configured"


@pytest.mark.parametrize(
    ("menu_input", "field", "error"),
    [
        (
            {**MENU_INPUT, CONF_ENTRY_POINT_SLOT: "0"},
            CONF_ENTRY_POINT_SLOT,
            "menu_slot_already_configured",
        ),
        (
            {
                **MENU_INPUT,
                CONF_ENTRY_POINT_SLOT: "1",
                CONF_ENTRY_POINT_REMOTE_KEY: "0:0:11",
            },
            CONF_ENTRY_POINT_REMOTE_KEY,
            "remote_key_already_configured",
        ),
    ],
)
async def test_menu_subentry_rejects_conflicts(
    hass: HomeAssistant, menu_input: dict, field: str, error: str
) -> None:
    """Test slot and remote shortcut uniqueness across menus."""
    entry = _add_entry(hass, [_menu_subentry_data(0, remote_key="0:0:11")])
    result = await _start_menu_flow(hass, entry)

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], menu_input
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {field: error}


async def test_menu_subentry_rejects_invalid_protocol_text(
    hass: HomeAssistant,
) -> None:
    """Test that text exceeding a television command frame is rejected."""
    entry = _add_entry(hass)
    result = await _start_menu_flow(hass, entry)

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {**MENU_INPUT, CONF_ENTRY_POINT_NAME: "x" * 300},
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_menu_configuration"}


async def test_menu_subentry_reconfigure(hass: HomeAssistant) -> None:
    """Test changing a menu while its television slot remains fixed."""
    entry = _add_entry(hass, [_menu_subentry_data(0)])
    subentry = entry.get_subentries_of_type(SUBENTRY_TYPE_MENU)[0]
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE_MENU),
        context={
            "source": SOURCE_RECONFIGURE,
            "subentry_id": subentry.subentry_id,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {**MENU_INPUT, CONF_ENTRY_POINT_NAME: "Living room"},
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    updated = entry.get_subentries_of_type(SUBENTRY_TYPE_MENU)[0]
    assert updated.title == "Living room"
    assert updated.data[CONF_ENTRY_POINT_NAME] == "Living room"
