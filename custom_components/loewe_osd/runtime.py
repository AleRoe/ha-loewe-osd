"""Home Assistant runtime for Loewe OSD state and menu restoration."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.translation import async_translate_state

from .const import (
    CONF_ENTRY_POINT_DESCRIPTION,
    CONF_ENTRY_POINT_NAME,
    CONF_ENTRY_POINT_REMOTE_KEY,
    CONF_MENU_ENABLED,
    CONF_MENU_ENTITY_IDS,
    CONF_MENU_TITLE,
    CONF_MENUS,
    SIGNAL_EVENT,
    SIGNAL_UPDATE,
)
from .protocol import (
    IR_RECEIVER_DISABLE_COMMAND,
    IR_RECEIVER_ENABLE_COMMAND,
    LoeweConnection,
    LoeweNotification,
    LoeweStatus,
    ProtocolError,
    entity_menu_row,
    entry_event_from_ir,
    entry_point,
    event_parameters,
    list_menu,
    menu_ir_passthrough,
    message_dialog,
    parse_ir,
    parse_status,
    quoted,
)
from .transport import StreamTransport

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class MenuConfig:
    """One OSD menu stored in the TV config entry options."""

    slot: int
    name: str
    description: str
    remote_key: str
    title: str
    entity_ids: tuple[str, ...]

    @classmethod
    def from_options(cls, slot: int, data: Mapping[str, object]) -> MenuConfig:
        """Create a runtime menu definition from validated options."""
        return cls(
            slot=slot,
            name=str(data[CONF_ENTRY_POINT_NAME]),
            description=str(data.get(CONF_ENTRY_POINT_DESCRIPTION, "")),
            remote_key=str(data.get(CONF_ENTRY_POINT_REMOTE_KEY, "")),
            title=str(data[CONF_MENU_TITLE]),
            entity_ids=tuple(str(value) for value in data[CONF_MENU_ENTITY_IDS]),
        )

    @property
    def command(self) -> str:
        """Return the television command defining this Home Automation entry."""
        return entry_point(self.slot, self.name, self.description)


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
    _menus: dict[int, MenuConfig] = field(default_factory=dict, init=False)
    _entry_point_commands: tuple[str, ...] = field(default=(), init=False)
    _pending_entry_point_commands: tuple[str, ...] = field(default=(), init=False)
    _active_configured_slot: int | None = field(default=None, init=False)
    _menu_ir_locked: bool = field(default=False, init=False)
    _menu_ir_control_lock: asyncio.Lock = field(
        default_factory=asyncio.Lock, init=False
    )
    _remove_state_listener: Callable[[], None] | None = field(default=None, init=False)
    _restore_task: asyncio.Task[None] | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        """Create the transport-independent protocol session."""
        self._menus = _menu_configs(self.entry.options)
        self._entry_point_commands = tuple(
            menu.command for menu in self._menus.values()
        )
        self._pending_entry_point_commands = self._entry_point_commands
        self.client = LoeweConnection(
            self.transport.open,
            self._on_notification,
            self._on_connection,
            ir_notifications=self._remote_notifications_required(),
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
        self._active_configured_slot = None
        self._menu_commands = None
        await self._release_menu_ir()
        await self.client.execute(f"msg {quoted(message)}")

    async def clear_message(self) -> None:
        """Close a simple message."""
        await self.client.execute("msg")

    async def show_menu(self, title: str, items: Sequence[Sequence[str]]) -> None:
        """Open and remember a list menu for standby restoration."""
        self._clear_entity_binding()
        self._active_configured_slot = None
        self.selected = 0
        self._menu_title = title
        self._menu_commands = list_menu(title, items)
        await self._open_dynamic_menu(self._menu_commands)

    async def show_entity_menu(
        self,
        title: str,
        entity_ids: Sequence[str],
        *,
        configured_slot: int | None = None,
    ) -> None:
        """Open a three-column menu and keep its entity states synchronized."""
        if self._remove_state_listener is not None:
            self._remove_state_listener()
        self.bound_entity_ids = tuple(entity_ids)
        self._active_configured_slot = configured_slot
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
        self._active_configured_slot = None
        self._menu_commands = message_dialog(title, message, ok_label=ok_label)
        await self._open_dynamic_menu(self._menu_commands)

    async def _open_dynamic_menu(self, commands: Sequence[str]) -> None:
        """Open a menu and then take temporary ownership of remote IR input."""
        await self.client.execute(*commands)
        try:
            await self._capture_menu_ir()
        except OSError, TimeoutError, ProtocolError:
            # Never leave an interactive menu visible when input filtering
            # could not be established.
            try:
                await self.client.execute("dmenu status close", "dmenu undefine")
            finally:
                self._menu_commands = None
                self._clear_entity_binding()
                self._active_configured_slot = None
            raise

    async def _capture_menu_ir(self) -> None:
        """Disable physical IR handling and receive keys over the interface."""
        async with self._menu_ir_control_lock:
            if self._menu_ir_locked:
                return
            await self.client.set_ir_notifications(True)
            try:
                await self.client.execute(IR_RECEIVER_DISABLE_COMMAND)
            except OSError, TimeoutError, ProtocolError:
                await self.client.set_ir_notifications(
                    self._remote_notifications_required()
                )
                raise
            self._menu_ir_locked = True

    async def _release_menu_ir(self) -> None:
        """Restore normal remote control handling after the menu closes."""
        async with self._menu_ir_control_lock:
            if not self._menu_ir_locked:
                return
            await self.client.execute(IR_RECEIVER_ENABLE_COMMAND)
            self._menu_ir_locked = False
            await self.client.set_ir_notifications(
                self._remote_notifications_required()
            )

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
        self._active_configured_slot = None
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

    def _remote_notifications_required(self) -> bool:
        """Return whether any configured shortcut needs IR notifications."""
        return self._menu_ir_locked or any(
            menu.remote_key for menu in self._menus.values()
        )

    async def apply_options(self) -> None:
        """Apply menu option changes without reloading the serial session."""
        previous_menus = self._menus
        menus = _menu_configs(self.entry.options)
        commands: list[str] = []
        for slot in previous_menus.keys() - menus.keys():
            commands.append(entry_point(slot, None))
        for slot, menu in menus.items():
            if previous_menus.get(slot) != menu:
                commands.append(menu.command)

        active_slot = self._active_configured_slot
        self._menus = menus
        self._entry_point_commands = tuple(menu.command for menu in menus.values())
        self._pending_entry_point_commands = (
            *self._pending_entry_point_commands,
            *commands,
        )
        await self.client.set_ir_notifications(self._remote_notifications_required())

        if (
            commands
            and self.connected
            and self.status is not None
            and self.status.osd_available
        ):
            await self.client.execute(*commands)
            self._pending_entry_point_commands = ()

        if active_slot is None:
            return
        if active_slot not in menus:
            await self.close_menu()
        elif previous_menus.get(active_slot) != menus[active_slot]:
            await self._open_configured_menu(active_slot)

    async def _open_configured_menu(self, slot: int) -> None:
        """Open the configured entity menu for one television entry point."""
        menu = self._menus[slot]
        await self.show_entity_menu(
            menu.title,
            menu.entity_ids,
            configured_slot=slot,
        )

    async def _async_open_configured_menu(self, slot: int) -> None:
        """Open the configured menu and contain callback task failures."""
        try:
            await self._open_configured_menu(slot)
        except (OSError, TimeoutError, ProtocolError, ValueError) as err:
            _LOGGER.warning("Could not open configured Loewe OSD menu: %s", err)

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
                _LOGGER.debug("Ignoring invalid Loewe IR event: %s", notification.raw)
                return
            if self._menu_ir_locked:
                command = menu_ir_passthrough(ir_event)
                if command is not None and self._menu_commands is not None:
                    self.hass.async_create_task(
                        self._async_forward_menu_ir(command),
                        "Forward Loewe OSD key",
                    )
                return
            entry_notification = None
            for menu in self._menus.values():
                entry_notification = entry_event_from_ir(
                    notification, menu.remote_key, menu.slot
                )
                if entry_notification is not None:
                    break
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
            self._active_configured_slot = None
            self.hass.async_create_task(
                self._async_release_menu_ir(),
                "Restore Loewe remote control",
            )

        entry_point_id = parameters.get("entry_point_id")
        if notification.kind == "onEntry" and entry_point_id in self._menus:
            self.hass.async_create_task(
                self._async_open_configured_menu(entry_point_id),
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
            entry_point_commands = (
                *self._pending_entry_point_commands,
                *self._entry_point_commands,
            )
            if entry_point_commands:
                await self.client.execute(*entry_point_commands)
                self._pending_entry_point_commands = ()
            if self.bound_entity_ids:
                await self._refresh_entity_menu(open_menu=True)
            elif self._menu_commands is not None:
                await self._open_dynamic_menu(self._menu_commands)
        except (OSError, TimeoutError, ProtocolError) as err:
            _LOGGER.debug("Loewe OSD restoration deferred: %s", err)


def _menu_configs(options: Mapping[str, object]) -> dict[int, MenuConfig]:
    """Return enabled menu options keyed by their television slot."""
    raw_menus = options.get(CONF_MENUS, {})
    if not isinstance(raw_menus, Mapping):
        return {}
    menus: dict[int, MenuConfig] = {}
    for slot in (0, 1):
        data = raw_menus.get(str(slot), {})
        if isinstance(data, Mapping) and data.get(CONF_MENU_ENABLED, False):
            menus[slot] = MenuConfig.from_options(slot, data)
    return menus
