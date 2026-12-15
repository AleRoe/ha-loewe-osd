# Loewe OSD architecture and verification

This document describes the implemented `loewe_osd` architecture. It is not a
roadmap: behavior listed here exists in the current repository unless it is
explicitly marked as a limitation.

## Scope and design constraints

- Integration domain: `loewe_osd`.
- Initial device target: Loewe SL420.
- Protocol baseline: Loewe Control Interface Specification V4.1.1, with Dynamic
  Menus from chapter 8.4.17 and IR handling from chapter 8.4.3.
- Home Assistant model: one UI-configured config entry with options, native
  entities, and registered actions.
- Execution: fully local and asynchronous.
- Transport independence: protocol and runtime logic operate on an asynchronous
  reader/writer pair rather than a concrete serial implementation.

## Component map

```mermaid
flowchart LR
    UI[Config and options flows] --> Entry[ConfigEntry]
    Actions[Home Assistant actions] --> Runtime[LoeweRuntime]
    Entry --> Runtime
    Runtime --> Protocol[LoeweConnection and command builders]
    Protocol --> Transport[StreamTransport]
    Transport --> TV[Loewe Control Interface]
    Runtime --> Dispatch[HA dispatcher]
    Dispatch --> Entities[Connection, power mode, OSD event]
    State[HA state and registries] --> Runtime
```

| Module | Responsibility |
| --- | --- |
| `config_flow.py` | Select and validate an available serial connection; configure the managed entry point, shortcut, and automatic menu. |
| `transport.py` | Open local/USB serial, ESPHome serial proxy, or transparent TCP byte streams. |
| `protocol.py` | Frame commands, synchronize prompts, serialize exchanges, parse notifications, reconnect, and build protocol commands. |
| `runtime.py` | Own desired OSD state, bind HA entities to rows, filter IR input, dispatch updates/events, and restore state. |
| `__init__.py` | Register actions and manage config-entry setup, runtime data, updates, and unload. |
| `entity.py` and platforms | Expose push-updated connection, power-mode, and OSD event entities. |

`ConfigEntry.runtime_data` stores the single `LoeweRuntime`. Entities do not
perform I/O in their properties; runtime callbacks update cached state and
notify them through the Home Assistant dispatcher.

## Config-entry lifecycle

### Initial validation

The config flow creates a temporary `LoeweConnection` and performs this probe:

1. Open the selected endpoint.
2. Send Return and wait for an initial `>` prompt.
3. Send `status` and require a four-field Loewe status response.
4. Send `notify 1 status` for the temporary session.
5. Close the temporary session and create the config entry only on success.

The probe does not open an OSD menu or change power, program, or volume. It does
transmit the prompt synchronization, status query, and temporary notification
subscription required to verify a genuine Loewe endpoint.

Local serial errors are mapped to separate not-found, permission-denied, and
busy messages. Other protocol failures use `cannot_connect`.

### Runtime setup and unload

Setup builds the configured transport, creates `LoeweRuntime`, starts its
reconnecting protocol session, stores it in `entry.runtime_data`, and forwards
the three entity platforms. A failed initial session raises
`ConfigEntryNotReady`.

On successful startup, the runtime sends `ir 0 0 0 0` as crash recovery so a
receiver lock left by an interrupted earlier process cannot persist in the
active session. Unload removes platforms and listeners, attempts the same IR
recovery when required, and closes the stream.

Options updates are applied to the live runtime without reloading the transport.
Desired commands remain cached for retry after reconnect or an OSD availability
transition.

## Transport boundary

`StreamTransport.open()` returns an `asyncio.StreamReader` and
`asyncio.StreamWriter`. The upper layers do not depend on transport-specific
methods.

### Serial

`SerialTransport` uses `serialx[esphome]` 1.15.1 for both local/USB endpoints
and ESPHome `serial_proxy` URLs. It maps configured parity and stop bits to
`serialx` enums and passes the optional ESPHome encryption key only for that
transport. New setup uses Home Assistant's serial-port selector and rejects a
submitted path unless it is present in the current USB integration serial
inventory, which is also displayed under **Settings > Connectivity > Serial**.
It does not accept arbitrary device paths or TCP endpoints. Existing config
entries retain runtime support for a previously stored ESPHome transport.

### Legacy Global Cache

`TcpTransport` opens the configured host and TCP port with
`asyncio.open_connection`. Port 4999 is treated as a transparent serial stream;
serial parameters remain configured on the Global Cache device. The protocol
writes each complete Loewe command with one writer call so command bytes remain
together at the bridge boundary. This transport remains supported for existing
config entries but cannot be selected when creating a new entry.

## Protocol session

### Framing and prompt synchronization

- Outbound commands are UTF-8, terminated by CR, and limited to a 255-byte
  payload so the terminated line fits the 256-byte protocol limit.
- Quoted values escape quotes, backslashes, CR, LF, and tab.
- The reader accepts CR/LF, LF/CR, or individual CR/LF terminators because the
  target SL420 has been observed using an order different from the document.
- A bare `>` completes the active exchange only after the expected response or
  Dynamic Menu event has arrived.
- A 256-byte bound applies to response lines and diagnostic capture. More than
  64 response lines without a prompt is treated as lost synchronization.

A single `asyncio.Lock` serializes command batches and prevents action calls,
menu refreshes, and recovery tasks from interleaving protocol exchanges.

### Startup and reconnect

Each connection attempt performs prompt synchronization, an immediate `status`
query, and `notify 1 status` or `notify 1 status ir` according to desired IR
subscription state. The notification command receives a longer wake-up timeout
because the television's main controller can respond slowly after standby.

After a disconnect, the client closes the old stream and retries with
exponential backoff from 1 to 30 seconds. The desired subscription state is
reapplied on the new stream. Bounded timeout diagnostics report byte count,
hexadecimal data, and printable data without allowing an unbounded log payload.

## Home Assistant state model

The integration creates one device and three entities:

- A connectivity binary sensor whose availability and state follow the protocol
  connection.
- A power-mode sensor populated from `status`, with sub-mode, PIP, and recording
  attributes.
- An event entity for `onOpen`, `onClose`, `onKey`, `onSelect`, and `onEntry`.

Entity and event dispatcher handlers are event-loop callbacks. This avoids the
thread-safety violation caused by calling `async_write_ha_state` from an executor
thread.

## Entry-point model

The television exposes entry-point indices 0 and 1, but this integration manages
one enabled entry point at a time. Options retain the set of slots previously
managed by the integration. When the user changes index, the runtime disables
the stale managed slot before defining the selected slot. Slots never selected
by the integration are not modified.

An optional shortcut is selected from Appendix 1 keys with subsystem 0. At
runtime the first-press telegram is matched by command value only, not by
subsystem, because the TV can report a different subsystem for the active input.
The shortcut is converted to the same typed `onEntry` event as the Loewe menu.
It does not expose general remote-control events.

## Dynamic Menu model

### Strict three-column lists

`list_menu()` accepts one to ten rows and requires exactly three strings per
row. Older one- and two-column formats are intentionally rejected. Commands are
validated as a complete batch before the first byte is written.

Entity menus map columns as follows:

1. Friendly name, falling back to the entity ID.
2. Effective HA area name, falling back to an empty string.
3. Localized state, falling back to the raw state.

Effective area resolution uses the entity's own area first and then the device's
effective area. State localization uses Home Assistant's configured system
language, entity platform and translation key, and device class.

`async_track_state_change_event` watches the selected entity IDs while an entity
menu is open. A state change rebuilds the row content and sends
`dmenu status update` without reopening the menu. `onSelect` updates the current
row index so later events can include its `entity_id`.

### Opening and restoration

Menu commands define, populate, label, and open the menu as one serialized
batch. The protocol waits for `onOpen` before completing the open command. Only
after that does the runtime take ownership of IR input, so filtering is not
activated while the television is still processing the open command.

The runtime retains the last menu definition. When status changes from an
OSD-unavailable mode to `tv`, `radio`, or `audio`, it schedules restoration of
the managed entry point and any still-open menu. Restoration first enables the
physical IR receiver defensively, then rebuilds the menu and reacquires IR input.

## IR ownership while a menu is open

The transient IR mechanism from chapter 8.4.3 is used instead of the persistent
`config ir` setting:

1. Ensure `notify 1 ir` is active.
2. Send `ir 0 0 0 16` to disable normal physical-remote handling.
3. Consume every incoming IR notification while the menu owns input.
4. Forward only command 32 (up), 33 (down), 38 (OK), and 63 (BACK).
5. Strip receiver-disabled bit 4 from the received status and inject the allowed
   key on system 0, subsystem 0.
6. Discard all other key commands.
7. Send `ir 0 0 0 0` when releasing ownership.

The receiver lock also disables the television's local front-panel keys; their
events are not provided as IR notifications by the Loewe protocol. Release runs
on `onClose`, explicit close, replacement by a simple message, unload, standby,
and reconnect recovery. If no remote shortcut is configured, IR notifications
are unsubscribed after release; otherwise they remain enabled for shortcut
detection.

If IR capture fails after a menu has opened, the runtime closes and undefines
the menu instead of leaving an interactive menu visible without input filtering.

## Events and actions

Protocol notifications are converted to typed event data:

- `onEntry` adds `entry_point_id` and `source`.
- `onSelect` adds `selected_index`.
- `onKey` adds `key`.
- Shortcut-generated entry events add IR system, subsystem, and command.
- Bound entity menus add `entity_id` and `selected` for the current row.
- Original protocol parameters remain in `values`.

Seven actions are registered during `async_setup`: simple message show/clear,
custom menu, entity menu, dialog, menu close, and entry-point update. Schemas
validate row count, strict three-column content, entity count, and entry index
before runtime I/O. Protocol, transport, timeout, and validation failures become
translated `HomeAssistantError` action failures.

## Safety and failure boundaries

- The config-flow probe is limited to synchronization, status, and status
  subscription.
- Dynamic Menu and IR commands run only after setup or explicit action/option
  behavior requires them.
- The integration never changes EEPROM-persistent `config ir`.
- IR release is attempted on every normal lifecycle exit and before restoration.
- A failed transport does not block Home Assistant's event loop.
- Command and response buffers are bounded.
- No cloud endpoint is contacted.

Automated protocol tests use a simulated asynchronous TV endpoint and never
open a physical transport. A deployed integration does transmit the documented
status, notification, OSD, entry-point, and transient IR-control commands.

## Known limitations and implications

- **SL420-first validation:** Other SL3xx/SL4xx models may implement the same
  specification differently; they require hardware verification.
- **Single config entry:** A second television cannot be configured without an
  architectural change to action routing and unique runtime selection.
- **One managed entry point:** Index 0 or 1 is selectable, but two independent
  menu configurations are not supported.
- **No direct entity control:** OK produces an event only; automations must
  decide what action is safe for the selected entity.
- **System-language localization:** The OSD is not associated with a logged-in
  HA user, so it uses the global backend language rather than a per-user
  frontend language.
- **Area updates are not separately observed:** A changed area name or
  assignment appears after a bound state changes or the menu is reopened.
- **Deep standby:** Dynamic Menus cannot be displayed until status reports an
  OSD-capable mode.

## Verified environment

A read-only inspection on 2026-12-11 reported:

- Home Assistant OS 18.5 on Raspberry Pi 5 (`aarch64`).
- Home Assistant Core 2026.12.1 with Python 3.14.10.
- Configuration directory `/config`.
- No configured ESPHome or Global Cache integration was present at inspection
  time.

The inspection interface did not expose host serial-device nodes. Visibility of
`/dev/ttyAMA10` or a USB `/dev/serial/by-id/...` path inside Home Assistant Core
therefore remains a deployment check. No live Home Assistant configuration was
modified by that inspection.

## References

- [Loewe Control Interface Specification V4.1.1](https://cdn.loewe.tv/manuals/de/plus/Control%20Interface/control_interface_specification_SL3xx-SL4xx_V4.1.1.pdf)
- [`serialx` repository](https://github.com/puddly/serialx)
- [`serialx` ESPHome transport documentation](https://github.com/puddly/serialx/blob/dev/docs/how-to/esphome.md)
- [Global Cache Unified TCP API](https://www.globalcache.com/files/docs/api-gc-unifiedtcp.pdf)
