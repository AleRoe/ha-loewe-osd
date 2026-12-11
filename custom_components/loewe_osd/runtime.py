"""Home Assistant runtime for Loewe OSD state and menu restoration."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event

from .const import SIGNAL_EVENT, SIGNAL_UPDATE
from .protocol import (
    LoeweConnection,
    LoeweNotification,
    LoeweStatus,
    entry_point,
    list_menu,
    message_dialog,
    parse_status,
    ProtocolError,
    quoted,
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
    _entry_points: dict[int, str] = field(default_factory=dict, init=False)
    _remove_state_listener: Callable[[], None] | None = field(default=None, init=False)
    _restore_task: asyncio.Task[None] | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        """Create the transport-independent protocol session."""
        self.client = LoeweConnection(
            self.transport.open, self._on_notification, self._on_connection
        )

    async def start(self) -> None:
        """Connect and begin receiving notifications."""
        await self.client.start()

    async def close(self) -> None:
        """Stop listeners and close the connection."""
        if self._remove_state_listener is not None:
            self._remove_state_listener()
            self._remove_state_listener = None
        if self._restore_task is not None:
            self._restore_task.cancel()
        await self.client.close()

    async def show_message(self, message: str) -> None:
        """Show a simple, non-interactive message."""
        self._menu_commands = None
        await self.client.execute(f"msg {quoted(message)}")

    async def clear_message(self) -> None:
        """Close a simple message."""
        await self.client.execute("msg")

    async def show_menu(
        self, title: str, items: Sequence[str] | Sequence[Sequence[str]]
    ) -> None:
        """Open and remember a list menu for standby restoration."""
        self._clear_entity_binding()
        self.selected = 0
        self._menu_title = title
        self._menu_commands = list_menu(title, items)
        await self.client.execute(*self._menu_commands)

    async def show_entity_menu(self, title: str, entity_ids: Sequence[str]) -> None:
        """Open a two-column menu and keep its entity states synchronized."""
        if self._remove_state_listener is not None:
            self._remove_state_listener()
        self.bound_entity_ids = tuple(entity_ids)
        self.selected = 0
        self._menu_title = title
        self._remove_state_listener = async_track_state_change_event(
            self.hass, self.bound_entity_ids, self._on_entity_state
        )
        await self._refresh_entity_menu(open_menu=True)

    async def _refresh_entity_menu(self, *, open_menu: bool) -> None:
        rows: list[tuple[str, str]] = []
        for entity_id in self.bound_entity_ids:
            state = self.hass.states.get(entity_id)
            if state is None:
                rows.append((entity_id, "unknown"))
            else:
                rows.append(
                    (state.attributes.get("friendly_name", entity_id), state.state)
                )
        commands = list_menu(self._menu_title, rows, selected=self.selected)
        self._menu_commands = commands
        if open_menu:
            await self.client.execute(*commands)
        else:
            await self.client.execute(*commands[1:-2], "dmenu status update")

    async def show_dialog(self, title: str, message: str, ok_label: str) -> None:
        """Open and remember an interactive message dialog."""
        self._clear_entity_binding()
        self._menu_commands = message_dialog(title, message, ok_label=ok_label)
        await self.client.execute(*self._menu_commands)

    async def close_menu(self) -> None:
        """Close and undefine the current dynamic menu."""
        self._menu_commands = None
        self._clear_entity_binding()
        await self.client.execute("dmenu status close", "dmenu undefine")

    def _clear_entity_binding(self) -> None:
        """Stop following an entity-bound menu."""
        self.bound_entity_ids = ()
        if self._remove_state_listener is not None:
            self._remove_state_listener()
            self._remove_state_listener = None

    async def set_entry_point(
        self, entry_id: int, name: str | None, description: str = ""
    ) -> None:
        """Define or disable a persistent desired entry point."""
        command = entry_point(entry_id, name, description)
        if name is None:
            self._entry_points.pop(entry_id, None)
        else:
            self._entry_points[entry_id] = command
        await self.client.execute(command)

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
        if connected and self.status is not None and self.status.osd_available:
            self._schedule_restore()
        async_dispatcher_send(self.hass, SIGNAL_UPDATE, self.entry.entry_id)

    @callback
    def _on_notification(self, notification: LoeweNotification) -> None:
        if notification.kind == "status":
            old_osd_available = self.status.osd_available if self.status else False
            self.status = parse_status(notification)
            if self.status.osd_available and not old_osd_available:
                self._schedule_restore()
        elif notification.kind == "onSelect" and notification.values:
            try:
                self.selected = int(notification.values[0])
            except ValueError:
                _LOGGER.debug("Ignoring invalid Loewe selection: %s", notification.raw)

        event_data: dict[str, object] = {
            "event_type": notification.kind,
            "values": list(notification.values),
        }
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
            if self._entry_points:
                await self.client.execute(*self._entry_points.values())
            if self.bound_entity_ids:
                await self._refresh_entity_menu(open_menu=True)
            elif self._menu_commands is not None:
                await self.client.execute(*self._menu_commands)
        except (OSError, TimeoutError, ProtocolError) as err:
            _LOGGER.debug("Loewe OSD restoration deferred: %s", err)
