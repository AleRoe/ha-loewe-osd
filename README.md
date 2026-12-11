# Loewe OSD for Home Assistant

Local, asynchronous Home Assistant integration for the Loewe Control
Interface V4 dynamic OSD protocol. The initial hardware target is the Loewe
SL420 chassis.

## Current capabilities

- Native serialx transport for Raspberry Pi UARTs such as /dev/ttyAMA10 and
  USB serial adapters.
- Native serialx ESPHome serial_proxy URLs.
- Transparent Global Caché serial-over-TCP transport on port 4999.
- Interactive list menus, message dialogs, simple messages, and two Loewe
  Home Automation entry-point slots, with exactly one slot managed by the
  integration at a time.
- A native Home Assistant event entity for onOpen, onClose, onKey, onSelect,
  and onEntry notifications.
- Connection and television power-mode entities.
- Entity-bound three-column menus that update visible Home Assistant states.
- Serialized command batches, continuous bidirectional reading, exponential
  reconnect, prompt synchronization, and restoration of desired entry
  points/menu after standby.

The implementation is based on Loewe Control Interface Specification V4.1.1,
especially section 8.4.17. No cloud service is used.

## Installation

1. Install this repository as a custom integration through HACS.
2. Restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration → Loewe OSD**.
4. Choose one transport and enter its endpoint.

The config flow synchronizes with the Loewe prompt, performs only a read-only
status query, and enables status notifications. It does not open a menu or
change TV state.

After setup, open the integration and choose **Configure** to enable its one
Home Automation entry point. Select slot 0 or 1 and set its name and optional
description. The choice is persisted across Home Assistant restarts and is
restored when the TV returns from standby. Changing slots disables the old
slot if it was previously managed by this integration; a slot never selected
here is left untouched.

An optional remote shortcut can be selected from the subsystem 0 IR keys in
Appendix 1 of the Loewe specification. While an enabled entry point has a
shortcut, the integration explicitly subscribes with `notify 1 ir`. The first
telegram with the matching control code emits the same `onEntry` event and
`entry_point_id` as the television menu, with `source: remote_key`; the IR
subsystem is intentionally not part of the match. Repeats and release
telegrams are ignored. Native menu selection uses `source: loewe_menu`.

The same options screen can define an automatic OSD menu with one to ten Home
Assistant entities. Activating the configured television entry point or its
remote shortcut opens a three-column menu containing each entity's friendly
name, its Home Assistant room name when assigned, and its live state. Entities
without an assigned room leave the middle column empty. Closing the menu stops
its state listener. Translatable state values use Home Assistant's configured
system language and fall back to the raw state when no translation exists. The
OK key continues
to emit an event only; this initial version does not control the selected entity.
While a dynamic menu is open, the integration temporarily disables direct
physical-remote handling with the protocol's IR receiver status bit and forwards
only cursor up/down, OK, and BACK through the control interface. Normal remote
handling is restored when the menu closes, during unload, and before reconnect
recovery. Loewe also suppresses the television's local front keys while this
temporary receiver lock is active. The EEPROM-persistent `config ir` setting is
intentionally not changed. IR events from every input-channel subsystem are
accepted, while the permitted menu-navigation keys are injected on subsystem 0
where Loewe defines cursor, OK, and BACK.

### Local or USB serial

The Loewe defaults are 9600 baud, 8 data bits, no parity, and one stop bit.
The Raspberry Pi 5 default shown by the flow is /dev/ttyAMA10. Confirm that
the device is exposed to the Home Assistant Core container before setup.

### ESPHome

Configure an ESPHome serial_proxy and use a URL such as:

    esphome://loewe-proxy.local:6053/?port_name=Loewe

Supply the API encryption key separately. The proxy must use the same serial
settings as the television.

### Global Caché

Use the Global Caché host and TCP port 4999. Configure baud rate, parity, and
stop bits in the Global Caché interface itself. Port 4999 is a transparent
byte stream; the integration does not send set_SERIAL configuration commands.

## Actions

- loewe_osd.show_message
- loewe_osd.clear_message
- loewe_osd.show_menu
- loewe_osd.show_entity_menu
- loewe_osd.show_dialog
- loewe_osd.close_menu
- loewe_osd.set_entry_point

`loewe_osd.show_menu` requires `items` to be a list of one to ten rows. Every
row must contain exactly three strings; one- and two-column definitions are
rejected.

show_entity_menu binds up to ten entity IDs. The selected entity ID is
included in the OSD event entity attributes, allowing an automation to react
to onKey without the integration guessing which Home Assistant action is safe.

The integration adds no custom automation conditions or trigger platform.
Automations use the native OSD event entity and its event_type attribute.
Dynamic-menu event parameters are exposed as typed attributes:

- `onEntry`: `entry_point_id` (`0` or `1`)
- `onSelect`: `selected_index`
- `onKey`: `key`

The original protocol arguments remain available in `values` for backward
compatibility.

## Removal

Remove the config entry under **Settings → Devices & services → Loewe OSD**,
then remove the repository through HACS. Removing the entry closes the serial
or TCP session and removes its entities.

## Development

The protocol tests use a simulated asynchronous TV endpoint and never access
real hardware:

    python -m unittest discover -s tests

No commands have been sent to a physical television during development.
