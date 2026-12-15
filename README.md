# Loewe OSD for Home Assistant

`loewe_osd` is a fully local, asynchronous Home Assistant custom integration
for the Loewe Control Interface V4 dynamic-menu protocol. The initial hardware
target is the Loewe SL420 chassis. The implementation follows the
[Loewe Control Interface Specification V4.1.1](https://cdn.loewe.tv/manuals/de/plus/Control%20Interface/control_interface_specification_SL3xx-SL4xx_V4.1.1.pdf),
especially chapter 8.4.17.

## Current functionality

- Local and USB serial connections through `serialx`, including Raspberry Pi
  UARTs such as `/dev/ttyAMA10`.
- A configurable Loewe Home Automation entry point in slot 0 or 1. The
  integration manages only one enabled slot at a time.
- An optional remote-control shortcut that opens the configured menu.
- Interactive dynamic list menus, message dialogs, and simple messages.
- Entity menus with live Home Assistant state updates.
- A native Home Assistant event entity for `onOpen`, `onClose`, `onKey`,
  `onSelect`, and `onEntry`.
- Connection and television power-mode entities.
- Serialized bidirectional communication, prompt synchronization, automatic
  reconnection, and OSD restoration after standby.

The integration does not use a cloud service.

The Loewe icon and wordmark assets are sourced from the
[Home Assistant brands repository](https://github.com/home-assistant/brands/tree/master/custom_integrations/loewe),
matching the branding used by the `loewe` custom integration. LOEWE is a
trademark of its respective owner; its use here identifies the supported
product and does not imply endorsement.

## Requirements

- Home Assistant 2026.12.1 or later, as declared in `hacs.json`.
- A Loewe television with the Control Interface enabled. Development currently
  targets the SL420 chassis.
- A bidirectional serial connection with TX, RX, and GND wired correctly.

The Loewe defaults are 9600 baud, 8 data bits, no parity, and one stop bit.

## Installation

1. Add this repository to HACS as a custom integration repository.
2. Install **Loewe OSD**.
3. Restart Home Assistant.
4. Open **Settings > Devices & services > Add integration > Loewe OSD**.
5. Select an available serial connection and enter its serial settings.

Only one Loewe OSD config entry is supported. To change the connection, remove
the config entry and add it again.

## Connection setup

### Available serial connection

Select one of the serial connections currently listed by Home Assistant under
**Settings > Connectivity > Serial**, then enter its serial parameters. Free-form
device paths are not accepted. The connection must be visible inside the Home
Assistant Core container; stable `/dev/serial/by-id/...` paths are preferable
for USB adapters when available.

### Connection validation

The config flow opens the endpoint, synchronizes with the Loewe prompt, sends a
read-only `status` query, and enables status notifications for that temporary
session. It does not open an OSD menu or change power, program, or volume.

If the endpoint opens but no valid Loewe status is returned, check the serial
parameters, TX/RX direction, common ground, and the television's Control
Interface setting.

## Entry point and automatic menu

After setup, select **Configure** on the integration. The options flow provides:

- **Enabled**: show or hide the integration's Home Automation entry point.
- **Slot**: use Loewe entry-point index 0 or 1.
- **Name and description**: text displayed in the television menu.
- **Remote-Key**: optional shortcut selected from the known subsystem 0 keys.
- **Automatic OSD menu**: open an entity menu from the entry point or shortcut.
- **Menu title and entities**: select one to ten Home Assistant entities.

Changing from slot 0 to slot 1, or back, disables the previously managed slot.
A slot never selected by this integration is left untouched. Option changes are
applied to the active runtime without reloading the transport.

The shortcut matches the first telegram by command value; the received IR
subsystem is deliberately not part of the match. Repeat and release telegrams
are ignored. Both a native Loewe entry selection and the shortcut produce an
`onEntry` event with the configured index. The event `source` is respectively
`loewe_menu` or `remote_key`.

## Entity menu layout

Every list menu has exactly three columns. Automatic and
`loewe_osd.show_entity_menu` menus use this fixed layout:

1. Entity friendly name.
2. Effective Home Assistant area name, or an empty string when no area exists.
3. Current entity state.

An entity's own area takes precedence; otherwise it inherits the effective
area of its device. Translatable states use Home Assistant's configured system
language. States without a backend translation and numeric values remain in
their raw form.

While the menu is open, state changes update the visible rows without reopening
the menu. `onSelect` tracks the selected row, and emitted menu events include
the corresponding `entity_id`. Pressing OK emits an event but does not directly
control the selected entity.

## Remote-control ownership while a menu is open

An interactive menu temporarily takes ownership of remote-control input:

1. The integration explicitly enables IR notifications.
2. It sends `ir 0 0 0 16` to stop normal handling of the physical IR receiver.
3. Only cursor up, cursor down, OK, and BACK are accepted.
4. Accepted keys from any received subsystem are reinjected on subsystem 0,
   where Loewe defines the Dynamic Menu navigation codes.
5. Volume, channel, power, and all other keys are discarded until the menu
   closes.

Normal IR handling is restored with `ir 0 0 0 0` when the menu closes, the
integration unloads, the TV enters standby, or reconnect recovery runs. The
television also disables its local front-panel keys during this temporary lock.
The integration never changes the EEPROM-persistent `config ir` setting.

## Entities

| Entity | Purpose |
| --- | --- |
| Connection binary sensor | Reports whether the protocol session is connected. |
| Power mode sensor | Exposes the Loewe power mode plus sub-mode, PIP, and recording attributes. |
| OSD event entity | Emits interactive Dynamic Menu and entry-point events. |

All entities belong to one Loewe SL420 device and become unavailable when the
transport is disconnected.

## Actions

| Action | Purpose |
| --- | --- |
| `loewe_osd.show_message` | Show a non-interactive text message. |
| `loewe_osd.clear_message` | Clear the non-interactive message. |
| `loewe_osd.show_menu` | Open a custom list with one to ten explicit three-column rows. |
| `loewe_osd.show_entity_menu` | Open a live menu for one to ten entities. |
| `loewe_osd.show_dialog` | Open an interactive message dialog. |
| `loewe_osd.close_menu` | Close and undefine the current Dynamic Menu. |
| `loewe_osd.set_entry_point` | Define or disable the integration's managed entry point. |

`show_menu` deliberately accepts only rows containing exactly three strings;
one- and two-column definitions are rejected.

Action fields:

- `show_message`: `message` is the required text to display.
- `show_menu`: `title` is required; `items` contains one to ten rows of exactly
  three strings.
- `show_entity_menu`: `title` defaults to `Home Assistant`; `entity_ids`
  contains one to ten entities.
- `show_dialog`: `title` and `message` are required; `ok_label` defaults to
  `OK`.
- `set_entry_point`: `entry_id` is `0` or `1`; `name` defines the entry and is
  omitted to disable it; `description` is optional secondary text.
- `clear_message` and `close_menu` have no fields.

```yaml
action: loewe_osd.show_menu
data:
  title: Home Assistant
  items:
    - [Kitchen light, Kitchen, "On"]
    - [Outside temperature, "", "8.4"]
```

```yaml
action: loewe_osd.show_entity_menu
data:
  title: Home Assistant
  entity_ids:
    - light.kitchen
    - sensor.outside_temperature
```

## Event data

The OSD event entity supports these event types:

| Event type | Typed data |
| --- | --- |
| `onEntry` | `entry_point_id`; `source`; shortcut events also include `ir_system`, `ir_subsystem`, and `ir_command`. |
| `onSelect` | `selected_index`; entity menus also include `entity_id` and `selected`. |
| `onKey` | `key`; entity menus also include `entity_id` and `selected`. |
| `onOpen` | The menu-open notification. |
| `onClose` | The menu-close notification. |

The original protocol arguments remain available in `values`. Raw remote
keypresses are not published as general Home Assistant events.

## Reconnection and standby recovery

The protocol client reconnects with exponential backoff. On each connection it
resynchronizes at the command prompt, reads status, and restores the required
notification subscriptions. When the main TV user interface becomes available,
the runtime redefines the managed entry point and restores an open menu. IR
handling is defensively re-enabled before restoration.

## Troubleshooting

- **Serial connection unavailable:** Check **Settings > Connectivity > Serial**
  and select a connection shown there. Prefer `/dev/serial/by-id/...` for USB
  adapters when available.
- **Permission denied:** Verify that Home Assistant OS or the Core container can
  access the serial device.
- **Serial port busy:** Stop the integration, add-on, console, or other process
  that currently owns the port.
- **Endpoint opened but no status was received:** Recheck baud rate, parity,
  stop bits, TX/RX direction, ground, and the TV's Control Interface setting.
- **Menu unavailable after standby:** Wait until the TV reports `tv`, `radio`,
  or `audio`; Dynamic Menus are not available in deep standby.

## Known limitations

- The initial supported hardware target is the Loewe SL420 chassis.
- Only one television/config entry is supported.
- Only one of entry-point slot 0 or 1 is enabled by the integration at a time.
- Dynamic Menus are unavailable in deep standby.
- The integration does not execute Home Assistant actions when OK is pressed;
  automations can react to the event entity instead.
- Area assignment changes become visible when the menu is reopened or a bound
  entity state changes.

## Removal

Remove the config entry under **Settings > Devices & services > Loewe OSD**,
then remove the repository through HACS. Unloading closes the connection,
removes the entities, stops state listeners, and attempts to restore normal IR
handling.

## Development and architecture

The automated tests use a simulated asynchronous television endpoint and do
not access physical hardware. Windows development does not require Docker.
Run the dependency-light checks locally with:

```powershell
python -m pip install "ruff>=0.14,<1.0"
ruff format --check .
ruff check .
python -m unittest tests.test_metadata tests.test_protocol
```

The complete suite runs automatically on GitHub's Linux runners for every push
and pull request, and can be started manually from the Actions tab. It installs
the pinned `pytest-homeassistant` environment, runs Ruff and all tests, and
enforces 100% line coverage for `config_flow.py`.

Native Windows cannot run the Home Assistant fixture suite because Core imports
Unix-only modules such as `fcntl`. The implication is that config-flow and
Home Assistant lifecycle results are authoritative on GitHub rather than the
local Windows quick checks. GitHub also runs HACS Marketplace validation and
Home Assistant's `hassfest` checks.

See [Architecture and verification notes](docs/architecture.md) for the module
boundaries, protocol state machine, safety behavior, and verified environment.

The automated test suite never opens a physical transport. Installing and
running the integration does transmit the documented status, notification, OSD,
entry-point, and transient IR-control commands to the configured television.
