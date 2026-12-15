# Loewe TV OSD Menu for Home Assistant

`loewe_osd` is a fully local, asynchronous Home Assistant custom integration
that adds interactive on-screen display (OSD) menus to compatible Loewe
televisions through the Control Interface V4 serial protocol. It can show
messages and menus, expose live television status, and turn Home Assistant
entities into a television menu. The initial tested hardware target is the
Loewe SL420 chassis. The implementation follows the
[Loewe Control Interface Specification V4.1.1](https://cdn.loewe.tv/manuals/de/plus/Control%20Interface/control_interface_specification_SL3xx-SL4xx_V4.1.1.pdf),
especially chapter 8.4.17.

## Current functionality

- Any serial connection currently exposed by Home Assistant and supported by
  `serialx`, including local UARTs such as `/dev/ttyAMA10` and USB serial
  adapters.
- Zero, one, or two configurable OSD menus, each assigned to an available
  Loewe Home Automation slot.
- An optional remote-control shortcut for each configured menu.
- Interactive dynamic list menus, message dialogs, and simple messages.
- Entity menus with live Home Assistant state updates.
- A native Home Assistant event entity for `onOpen`, `onClose`, `onKey`,
  `onSelect`, and `onEntry`.
- Connection and television power-mode entities.
- A native notification entity for event-driven messages such as a doorbell.
- Serialized bidirectional communication, prompt synchronization, automatic
  reconnection, and OSD restoration after standby.

The integration does not use a cloud service.

The Loewe icon and wordmark assets are sourced from the
[Home Assistant brands repository](https://github.com/home-assistant/brands/tree/master/custom_integrations/loewe),
matching the branding used by the `loewe` custom integration. LOEWE is a
trademark of its respective owner; its use here identifies the supported
product and does not imply endorsement.

## Prerequisites

1. Run Home Assistant 2026.12.1 or later, as declared in `hacs.json`.
2. Enable the Control Interface on a compatible Loewe television. Development
   and testing currently target the SL420 chassis.
3. Connect the television to Home Assistant with a bidirectional serial
   connection. Wire TX to RX, RX to TX, and connect GND.
4. Confirm that the connection appears under **Settings > Connectivity >
   Serial** before starting setup.

The Loewe defaults are 9600 baud, 8 data bits, no parity, and one stop bit.

<!-- ha-marketplace:exclude-start -->
## Installation

[![Open your Home Assistant instance and add this repository to the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?repository_url=https%3A%2F%2Fgithub.com%2FAleRoe%2Fha-loewe-osd&category=integration)

1. Open **Settings > Marketplace**.
2. Select **Add from link** from the menu in the upper-right corner.
3. Enter `https://github.com/AleRoe/ha-loewe-osd` as the GitHub link and select
   **Add**. Connect a GitHub account when Home Assistant asks you to do so.
4. Open **Loewe TV OSD Menu** in the Marketplace and select **Install**.
5. When Home Assistant opens the integration setup, select an available serial
   connection and enter its serial settings. If setup does not open
   automatically, go to **Settings > Devices & services > Add integration** and
   select **Loewe TV OSD Menu**.

A first installation with this config flow loads without a restart. Home
Assistant may request a restart after an update to an already loaded version.
<!-- ha-marketplace:exclude-end -->

Only one Loewe OSD config entry is supported. To change the connection, remove
the config entry and add it again.

## Connection setup

### Available serial connection

Select one of the serial connections currently listed by Home Assistant under
**Settings > Connectivity > Serial**, then enter its serial parameters. Free-form
device paths are not accepted. The connection must be visible inside the Home
Assistant Core container; stable `/dev/serial/by-id/...` paths are preferable
for USB adapters when available.

The manifest declares Home Assistant's `usb` integration as a dependency
because that integration owns the shared serial-port inventory and serial-port
scanning API that populate this dropdown. This is a software dependency and
does not restrict Loewe OSD to USB hardware: local UARTs and other serial
connections in the inventory are valid.

Setup asks for these values:

| Field | Description |
| --- | --- |
| Serial connection | A currently available connection from Home Assistant's serial inventory, shown by its descriptive hardware name instead of its internal path. |
| Baud rate | The baud rate configured for the television's Control Interface. |
| Parity | No parity (`N`), even parity (`E`), or odd parity (`O`), as configured for the television's Control Interface. |
| Stop bits | The number of stop bits configured for the television's Control Interface. |

### Connection validation

The config flow opens the endpoint, synchronizes with the Loewe prompt, sends a
read-only `status` query, and enables status notifications for that temporary
session. It does not open an OSD menu or change power, program, or volume.

If the endpoint opens but no valid Loewe status is returned, check the serial
parameters, TX/RX direction, common ground, and the television's Control
Interface setting.

If the selected connection is disconnected, the entities become unavailable
and the integration retries with exponential backoff. Reconnecting the same
stable serial identifier restores the session automatically. To use a
different serial connection, remove the config entry and set it up again.

## OSD menu configuration

The serial connection is the single Loewe TV config entry. It is valid without
any menus and still provides status, event, and notification entities.

To configure a menu, open **Settings > Devices & services > Loewe TV OSD
Menu**, select the **Loewe TV** entry, select **Configure**, and then select
**Add OSD menu**. This uses Home Assistant's native config-subentry UI. Each OSD
menu provides:

- **Home Automation slot**: one of the television's currently unused slots,
  `0` or `1`.
- **Name and description**: text displayed in the television's Home Automation
  menu.
- **Remote shortcut**: an optional shortcut selected from the known subsystem
  0 keys.
- **Menu title and entities**: one to ten Home Assistant entities.

Added menus appear as separate items under the TV config entry and can be
reconfigured or deleted with the standard Home Assistant controls. A slot is
fixed for the lifetime of its menu; delete the menu and add it again to choose
the other slot. Deleting a menu disables its Home Automation slot on the TV.
Changes are applied without reloading the serial connection. Both slots can be
configured, although the television can display only one Dynamic Menu at a
time.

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
| Notifications | Sends a non-interactive message using Home Assistant's native `notify.send_message` action. |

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

For ordinary event-driven messages, use Home Assistant's standard notify
action and target the integration's **Notifications** entity:

```yaml
action: notify.send_message
target:
  entity_id: notify.loewe_tv_notifications
data:
  message: Someone is at the door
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

## Automation triggers and conditions

The integration does not provide custom automation trigger or condition
platforms. Use the **OSD event** entity with Home Assistant's standard entity
triggers and conditions to react to `onOpen`, `onClose`, `onKey`, `onSelect`,
and `onEntry`. The event data described above is available from the event
entity when the automation runs.

## Reconnection and standby recovery

The protocol client reconnects with exponential backoff. On each connection it
resynchronizes at the command prompt, reads status, and restores the required
notification subscriptions. When the main TV user interface becomes available,
the runtime redefines all configured entry points and restores an open menu. IR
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
- At most two OSD menus can be configured because the television exposes two
  Home Automation slots.
- Only one Dynamic Menu can be visible at a time.
- Dynamic Menus are unavailable in deep standby.
- The integration does not execute Home Assistant actions when OK is pressed;
  automations can react to the event entity instead.
- Area assignment changes become visible when the menu is reopened or a bound
  entity state changes.

## Removing the integration

1. Go to **Settings > Devices & services** and open **Loewe TV OSD Menu**.
2. Open the integration entry's menu and select **Delete**.
3. Go to **Settings > Marketplace**, open **Loewe TV OSD Menu**, and select
   **Uninstall**.
4. To remove the custom repository from the Marketplace list as well, select
   **Add from link** and remove `AleRoe/ha-loewe-osd` under **Added from
   links**.

Deleting the config entry unloads the integration, closes the serial
connection, removes its entities and state listeners, and attempts to restore
normal television IR handling. It does not modify Home Assistant entities that
were displayed in OSD menus.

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

The current native Windows Python environment cannot run the complete Home
Assistant fixture suite because one of Home Assistant's compiled test
dependencies fails while pytest loads its plugins. The implication is that
config-flow and Home Assistant lifecycle results are authoritative on GitHub
rather than the local Windows quick checks. GitHub also runs Marketplace/HACS
validation and Home Assistant's `hassfest` checks.

See [Architecture and verification notes](docs/architecture.md) for the module
boundaries, protocol state machine, safety behavior, and verified environment.

The automated test suite never opens a physical transport. Installing and
running the integration does transmit the documented status, notification, OSD,
entry-point, and transient IR-control commands to the configured television.
