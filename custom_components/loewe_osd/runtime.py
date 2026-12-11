"""Home Assistant runtime for Loewe OSD state and menu restoration."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import area_registry as ar, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.translation import async_translate_state

from .const import (
    CONF_ENTRY_POINT_DESCRIPTION,
    CONF_ENTRY_POINT_ENABLED,
    CONF_ENTRY_POINT_MANAGED_SLOTS,
    CONF_ENTRY_POINT_NAME,
    CONF_ENTRY_POINT_REMOTE_KEY,
    CONF_ENTRY_POINT_SLOT,
    CONF_MENU_ENABLED,
    CONF_MENU_ENTITY_IDS,
    CONF_MENU_TITLE,
    DEFAULT_ENTRY_POINT_NAME,
    DEFAULT_MENU_TITLE,
    SIGNAL_EVENT,
    SIGNAL_UPDATE,
)
from .protocol import (
    IR_RECEIVER_DISABLE_COMMAND,
    IR_RECEIVER_ENABLE_COMMAND,
    IR_KEYS_BY_VALUE,
    LoeweConnection,
    LoeweNotification,
    LoeweStatus,
    ProtocolError,
    entity_menu_row,
    entry_event_from_ir,
    event_parameters,
    list_menu,
    menu_ir_passthrough,
    message_dialog,
    parse_ir,
    parse_status,
    quoted,
    single_entry_point,
)
from .transport import StreamTransport

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class LoeweRuntime:
    """Own the protocol session and desired OSD state for one TV."""

    hass: HomeAssistant
    entry: ConfigEntry
    transport: StreamTransport
    client: LoeweConnection = field(init=False)
    connected: bool = field(default=False, init=False)
    status: LoeweStatus | None = field(default=None, init=False)
    selected: int = field(default=0, init=False)
    bound_entity_ids: tuple[str, ...] = field(default=(), init=False)
    _menu_commands: tuple[str, ...] | None = field(default=None, init=False)
    _menu_title: str = field(default="Home Assistant", init=False)
    _entry_point_commands: tuple[str, ...] = field(default=(), init=False)
    _entry_point_id: int = field(default=0, init=False)
    _remote_key: str = field(default="", init=False)
    _configured_menu_enabled: bool = field(default=False, init=False)
    _configured_menu_title: str = field(default=DEFAULT_MENU_TITLE, init=False)
    _configured_menu_entity_ids: tuple[str, ...] = field(default=(), init=False)
    _configured_menu_active: bool = field(default=False, init=False)
    _menu_ir_locked: bool = field(default=False, init=False)
    _menu_ir_control_lock: asyncio.Lock = field(
        default_factory=asyncio.Lock, init=False
    )
    _remove_state_listener: Callable[[], None] | None = field(default=None, init=False)
    _restore_task: asyncio.Task[None] | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        """Create the transport-independent protocol session."""
        self._entry_point_commands = _entry_point_commands(self.entry.options)
        self._entry_point_id = _entry_point_id(self.entry.options)
        self._remote_key = _remote_key(self.entry.options)
        self._set_menu_options(self.entry.options)
        self.client = LoeweConnection(
            self.transport.open,
            self._on_notification,
            self._on_connection,
            ir_notifications=bool(self._remote_key),
        )

    async def start(self) -> None:
        """Connect and begin receiving notifications."""
        await self.client.start()
        # Recover defensively if a previous process ended while it owned the
        # temporary receiver lock.
        await self.client.execute(IR_RECEIVER_ENABLE_COMMAND)

    async def close(self) -> None:
        """Stop listeners and close the connection."""
        if self._remove_state_listener is not None:
            self._remove_state_listener()
            self._remove_state_listener = None
        if self._restore_task is not None:
            self._restore_task.cancel()
        try:
            await self._release_menu_ir()
        except (OSError, TimeoutError, ProtocolError) as err:
            _LOGGER.warning(
                "Could not re-enable Loewe IR receiver while unloading: %s", err
            )
        await self.client.close()

    async def show_message(self, message: str) -> None:
        """Show a simple, non-interactive message."""
        self._clear_entity_binding()
        self._configured_menu_active = False
        self._menu_commands = None
        await self._release_menu_ir()
        await self.client.execute(f"msg {quoted(message)}")

    async def clear_message(self) -> None:
        """Close a simple message."""
        await self.client.execute("msg")

    async def show_menu(
        self, title: str, items: Sequence[Sequence[str]]
    ) -> None:
        """Open and remember a list menu for standby restoration."""
        self._clear_entity_binding()
        self._configured_menu_active = False
        self.selected = 0
        self._menu_title = title
        self._menu_commands = list_menu(title, items)
        await self._open_dynamic_menu(self._menu_commands)

    async def show_entity_menu(
        self,
        title: str,
        entity_ids: Sequence[str],
        *,
        configured: bool = False,
    ) -> None:
        """Open a three-column menu and keep its entity states synchronized."""
        if self._remove_state_listener is not None:
            self._remove_state_listener()
        self.bound_entity_ids = tuple(entity_ids)
        self._configured_menu_active = configured
        self.selected = 0
        self._menu_title = title
        self._remove_state_listener = async_track_state_change_event(
            self.hass, self.bound_entity_ids, self._on_entity_state
        )
        await self._refresh_entity_menu(open_menu=True)

    async def _refresh_entity_menu(self, *, open_menu: bool) -> None:
        rows: list[tuple[str, str, str]] = []
        for entity_id in self.bound_entity_ids:
            state = self.hass.states.get(entity_id)
            area_name = self._entity_area_name(entity_id)
            if state is None:
                rows.append(entity_menu_row(entity_id, area_name, "unknown"))
            else:
                rows.append(
                    entity_menu_row(
                        state.attributes.get("friendly_name", entity_id),
                        area_name,
                        self._localized_state_value(state),
                    )
                )
        commands = list_menu(self._menu_title, rows, selected=self.selected)
        self._menu_commands = commands
        if open_menu:
            await self._open_dynamic_menu(commands)
        else:
            await self.client.execute(*commands[1:-2], "dmenu status update")

    def _entity_area_name(self, entity_id: str) -> str:
        """Return the entity's effective Home Assistant area name."""
        entity_entry = er.async_get(self.hass).async_get(entity_id)
        if entity_entry is None:
            return ""
        area_id = er.async_get_effective_area_id(self.hass, entity_entry)
        if area_id is None:
            return ""
        area = ar.async_get(self.hass).async_get_area(area_id)
        return area.name if area is not None else ""

    def _localized_state_value(self, state: State) -> str:
        """Return the state using Home Assistant's configured language."""
        entity_entry = er.async_get(self.hass).async_get(state.entity_id)
        return async_translate_state(
            self.hass,
            state.state,
            state.domain,
            None if entity_entry is None else entity_entry.platform,
            None if entity_entry is None else entity_entry.translation_key,
            state.attributes.get("device_class"),
        )

    async def show_dialog(self, title: str, message: str, ok_label: str) -> None:
        """Open and remember an interactive message dialog."""
        self._clear_entity_binding()
        self._configured_menu_active = False
        self._menu_commands = message_dialog(title, message, ok_label=ok_label)
        await self._open_dynamic_menu(self._menu_commands)

    async def _open_dynamic_menu(self, commands: Sequence[str]) -> None:
        """Open a menu and then take temporary ownership of remote IR input."""
        await self.client.execute(*commands)
        try:
            await self._capture_menu_ir()
        except (OSError, TimeoutError, ProtocolError):
            # Never leave an interactive menu visible when input filtering
            # could not be established.
            try:
                await self.client.execute("dmenu status close", "dmenu undefine")
            finally:
                self._menu_commands = None
                self._clear_entity_binding()
                self._configured_menu_active = False
            raise

    async def _capture_menu_ir(self) -> None:
        """Disable physical IR handling and receive keys over the interface."""
        async with self._menu_ir_control_lock:
            if self._menu_ir_locked:
                return
            await self.client.set_ir_notifications(True)
            try:
                await self.client.execute(IR_RECEIVER_DISABLE_COMMAND)
            except (OSError, TimeoutError, ProtocolError):
                await self.client.set_ir_notifications(bool(self._remote_key))
                raise
            self._menu_ir_locked = True

    async def _release_menu_ir(self) -> None:
        """Restore normal remote control handling after the menu closes."""
        async with self._menu_ir_control_lock:
            if not self._menu_ir_locked:
                return
            await self.client.execute(IR_RECEIVER_ENABLE_COMMAND)
            self._menu_ir_locked = False
            await self.client.set_ir_notifications(bool(self._remote_key))

    async def _async_release_menu_ir(self) -> None:
        """Restore IR handling and contain callback task failures."""
        try:
            await self._release_menu_ir()
        except (OSError, TimeoutError, ProtocolError) as err:
            _LOGGER.warning("Could not re-enable Loewe IR receiver: %s", err)

    async def _async_forward_menu_ir(self, command: str) -> None:
        """Forward one menu-relevant physical key through the control link."""
        try:
            await self.client.execute(command)
        except (OSError, TimeoutError, ProtocolError) as err:
            _LOGGER.warning("Could not forward Loewe OSD key: %s", err)

    async def close_menu(self) -> None:
        """Close and undefine the current dynamic menu."""
        self._menu_commands = None
        self._clear_entity_binding()
        self._configured_menu_active = False
        try:
            await self.client.execute("dmenu status close", "dmenu undefine")
        finally:
            await self._release_menu_ir()

    def _clear_entity_binding(self) -> None:
        """Stop following an entity-bound menu."""
        self.bound_entity_ids = ()
        if self._remove_state_listener is not None:
            self._remove_state_listener()
            self._remove_state_listener = None

    async def set_entry_point(
        self, entry_id: int, name: str | None, description: str = ""
    ) -> None:
        """Persist and apply the integration's single desired entry point."""
        managed_slots = _managed_slots(self.entry.options)
        managed_slots.add(entry_id)
        options = {
            **self.entry.options,
            CONF_ENTRY_POINT_ENABLED: name is not None,
            CONF_ENTRY_POINT_SLOT: entry_id,
            CONF_ENTRY_POINT_NAME: name or self.entry.options.get(
                CONF_ENTRY_POINT_NAME, DEFAULT_ENTRY_POINT_NAME
            ),
            CONF_ENTRY_POINT_DESCRIPTION: description,
            CONF_ENTRY_POINT_MANAGED_SLOTS: sorted(managed_slots),
        }
        await self.apply_entry_point_options(options, retain_on_error=False)
        self.hass.config_entries.async_update_entry(self.entry, options=options)

    async def apply_options(self, options: Mapping[str, object]) -> None:
        """Apply all persisted options to the active runtime."""
        menu_was_active = self._configured_menu_active
        self._set_menu_options(options)
        await self.apply_entry_point_options(options)
        if not menu_was_active:
            return
        if self._configured_menu_enabled and self._configured_menu_entity_ids:
            await self._open_configured_menu()
        else:
            await self.close_menu()

    def _set_menu_options(self, options: Mapping[str, object]) -> None:
        """Cache the configured automatic menu definition."""
        self._configured_menu_enabled = bool(options.get(CONF_MENU_ENABLED, False))
        self._configured_menu_title = str(
            options.get(CONF_MENU_TITLE, DEFAULT_MENU_TITLE)
        )
        values = options.get(CONF_MENU_ENTITY_IDS, [])
        self._configured_menu_entity_ids = (
            tuple(str(value) for value in values[:10])
            if isinstance(values, (list, tuple))
            else ()
        )

    async def _open_configured_menu(self) -> None:
        """Open the configured entity menu after its entry event."""
        await self.show_entity_menu(
            self._configured_menu_title,
            self._configured_menu_entity_ids,
            configured=True,
        )

    async def _async_open_configured_menu(self) -> None:
        """Open the configured menu and contain callback task failures."""
        try:
            await self._open_configured_menu()
        except (OSError, TimeoutError, ProtocolError, ValueError) as err:
            _LOGGER.warning("Could not open configured Loewe OSD menu: %s", err)

    async def apply_entry_point_options(
        self,
        options: Mapping[str, object],
        *,
        retain_on_error: bool = True,
    ) -> None:
        """Apply persisted options now, or defer them until OSD is available."""
        commands = _entry_point_commands(options)
        entry_point_id = _entry_point_id(options)
        remote_key = _remote_key(options)
        commands_changed = commands != self._entry_point_commands
        remote_key_changed = remote_key != self._remote_key
        if not commands_changed and not remote_key_changed:
            return
        previous_commands = self._entry_point_commands
        previous_entry_point_id = self._entry_point_id
        previous_remote_key = self._remote_key
        self._entry_point_commands = commands
        self._entry_point_id = entry_point_id
        self._remote_key = remote_key
        try:
            if remote_key_changed:
                await self.client.set_ir_notifications(bool(remote_key))
            if (
                commands_changed
                and self.connected
                and self.status is not None
                and self.status.osd_available
            ):
                await self.client.execute(*commands)
        except (OSError, TimeoutError, ProtocolError):
            if not retain_on_error:
                self._entry_point_commands = previous_commands
                self._entry_point_id = previous_entry_point_id
                self._remote_key = previous_remote_key
            raise

    @callback
    def _on_entity_state(self, _event: Event[EventStateChangedData]) -> None:
        """Refresh visible bound states without blocking the event callback."""
        if self.status is None or not self.status.osd_available:
            return
        self.hass.async_create_task(
            self._refresh_entity_menu(open_menu=False),
            "Update Loewe entity menu",
        )

    @callback
    def _on_connection(self, connected: bool) -> None:
        self.connected = connected
        if not connected:
            # The physical receiver state is unknown after a lost connection.
            # Reconnect recovery enables it before restoring a menu.
            self._menu_ir_locked = False
        if connected and self.status is not None and self.status.osd_available:
            self._schedule_restore()
        async_dispatcher_send(self.hass, SIGNAL_UPDATE, self.entry.entry_id)

    @callback
    def _on_notification(self, notification: LoeweNotification) -> None:
        event_source: str | None = None
        ir_data: dict[str, object] = {}
        if notification.kind == "ir":
            try:
                ir_event = parse_ir(notification)
            except ValueError:
                _LOGGER.debug(
                    "Ignoring invalid Loewe IR event: %s", notification.raw
                )
                return
            if self._menu_ir_locked:
                command = menu_ir_passthrough(ir_event)
                if command is not None and self._menu_commands is not None:
                    self.hass.async_create_task(
                        self._async_forward_menu_ir(command),
                        "Forward Loewe OSD key",
                    )
                return
            entry_notification = entry_event_from_ir(
                notification, self._remote_key, self._entry_point_id
            )
            if entry_notification is None:
                return
            notification = entry_notification
            event_source = "remote_key"
            ir_data = {
                "ir_system": ir_event.system,
                "ir_subsystem": ir_event.subsystem,
                "ir_command": ir_event.command,
            }
        elif notification.kind == "onEntry":
            event_source = "loewe_menu"

        parameters = event_parameters(notification)
        if notification.kind == "status":
            old_osd_available = self.status.osd_available if self.status else False
            self.status = parse_status(notification)
            if self.status.osd_available and not old_osd_available:
                self._schedule_restore()
            elif not self.status.osd_available and self._menu_ir_locked:
                self.hass.async_create_task(
                    self._async_release_menu_ir(),
                    "Restore Loewe remote control in standby",
                )
        elif notification.kind == "onSelect":
            selected_index = parameters.get("selected_index")
            if isinstance(selected_index, int):
                self.selected = selected_index
            else:
                _LOGGER.debug("Ignoring invalid Loewe selection: %s", notification.raw)
        elif notification.kind == "onClose":
            self._menu_commands = None
            self._clear_entity_binding()
            self._configured_menu_active = False
            self.hass.async_create_task(
                self._async_release_menu_ir(),
                "Restore Loewe remote control",
            )

        if (
            notification.kind == "onEntry"
            and self._configured_menu_enabled
            and self._configured_menu_entity_ids
            and parameters.get("entry_point_id") == self._entry_point_id
        ):
            self.hass.async_create_task(
                self._async_open_configured_menu(),
                "Open configured Loewe OSD menu",
            )

        event_data: dict[str, object] = {
            "values": list(notification.values),
            **parameters,
            **ir_data,
        }
        if event_source is not None:
            event_data["source"] = event_source
        if self.bound_entity_ids and self.selected < len(self.bound_entity_ids):
            event_data["entity_id"] = self.bound_entity_ids[self.selected]
            event_data["selected"] = self.selected
        async_dispatcher_send(
            self.hass, SIGNAL_EVENT, self.entry.entry_id, notification.kind, event_data
        )
        async_dispatcher_send(self.hass, SIGNAL_UPDATE, self.entry.entry_id)

    @callback
    def _schedule_restore(self) -> None:
        if self._restore_task is not None and not self._restore_task.done():
            return
        self._restore_task = self.hass.async_create_task(
            self._restore_osd(), "Restore Loewe OSD after standby"
        )

    async def _restore_osd(self) -> None:
        """Restore entry points and the last open menu after standby."""
        try:
            await self.client.execute(IR_RECEIVER_ENABLE_COMMAND)
            self._menu_ir_locked = False
            if self._entry_point_commands:
                await self.client.execute(*self._entry_point_commands)
            if self.bound_entity_ids:
                await self._refresh_entity_menu(open_menu=True)
            elif self._menu_commands is not None:
                await self._open_dynamic_menu(self._menu_commands)
        except (OSError, TimeoutError, ProtocolError) as err:
            _LOGGER.debug("Loewe OSD restoration deferred: %s", err)


def _managed_slots(options: Mapping[str, object]) -> set[int]:
    """Return only valid entry-point slots previously managed by this integration."""
    values = options.get(CONF_ENTRY_POINT_MANAGED_SLOTS, [])
    if not isinstance(values, (list, tuple, set)):
        return set()
    return {int(value) for value in values if str(value) in {"0", "1"}}


def _entry_point_commands(options: Mapping[str, object]) -> tuple[str, ...]:
    """Build commands for exactly one configured entry point."""
    if CONF_ENTRY_POINT_SLOT not in options:
        return ()
    slot = int(options[CONF_ENTRY_POINT_SLOT])
    if slot not in (0, 1):
        return ()
    managed_slots = _managed_slots(options)
    managed_slots.add(slot)
    return single_entry_point(
        slot,
        bool(options.get(CONF_ENTRY_POINT_ENABLED, False)),
        str(options.get(CONF_ENTRY_POINT_NAME, DEFAULT_ENTRY_POINT_NAME)),
        str(options.get(CONF_ENTRY_POINT_DESCRIPTION, "")),
        sorted(managed_slots),
    )


def _entry_point_id(options: Mapping[str, object]) -> int:
    """Return a valid configured entry-point ID."""
    try:
        entry_point_id = int(options.get(CONF_ENTRY_POINT_SLOT, 0))
    except (TypeError, ValueError):
        return 0
    return entry_point_id if entry_point_id in (0, 1) else 0


def _remote_key(options: Mapping[str, object]) -> str:
    """Return the active remote shortcut, or empty when the entry is disabled."""
    if not bool(options.get(CONF_ENTRY_POINT_ENABLED, False)):
        return ""
    value = str(options.get(CONF_ENTRY_POINT_REMOTE_KEY, ""))
    return value if value in IR_KEYS_BY_VALUE else ""
