# Architecture and verification notes

## Verified environment

The connected, read-only Home Assistant inspection on 2026-12-11 reported:

- Home Assistant OS 18.5 on Raspberry Pi 5 (aarch64).
- Home Assistant Core 2026.12.1 and Python 3.14.10.
- Configuration directory /config.
- No configured ESPHome or Global Caché integration was found.

The inspection API did not expose host serial-device nodes, so visibility of
/dev/ttyAMA10 inside the Core container remains a deployment check. No live
Home Assistant configuration was modified.

## Protocol facts

The implementation follows the official Loewe Control Interface
Specification V4.1.1:

- Default physical settings: 9600 baud, 8 data bits, no parity, one stop bit.
- Commands are line-oriented; CR or LF terminates an input command.
- Responses and notifications use CR/LF and the greater-than prompt.
- The maximum line length is 256 bytes.
- Dynamic menus are defined, populated, then opened.
- Dynamic menus are not supported in deep standby.
- Entry points are lost in standby and must be redefined after the TV becomes
  active.
- Status notifications are enabled to detect that transition.
- IR notifications require explicit enablement and are exposed through the
  Home Assistant event entity.

Source:
https://cdn.loewe.tv/manuals/de/plus/Control%20Interface/control_interface_specification_SL3xx-SL4xx_V4.1.1.pdf

## Transport boundary

The protocol owns framing, serialization, notification parsing, reconnect,
and menu construction. A transport only returns an asynchronous reader/writer
pair.

- Local UART and USB use Home Assistant's serialx 1.15.1 stack.
- ESPHome uses serialx's esphome URL scheme and serial_proxy support.
- Global Caché uses asyncio TCP to the transparent serial stream on port 4999.

Global Caché transmits each received TCP packet atomically relative to other
clients. The protocol therefore performs one writer call per complete Loewe
command. Serial parameters remain configured on the Global Caché device; this
integration does not send set_SERIAL commands.

Sources:

- https://github.com/puddly/serialx
- https://github.com/puddly/serialx/blob/dev/docs/how-to/esphome.md
- https://www.globalcache.com/files/releases/flex-16/API-Flex_TCP_1.6.pdf

## Safety boundary

Development and tests use a simulated TCP endpoint. No command has been sent
to a physical television. The config flow's probe reads status and enables
status and IR notifications, but does not change power, program, volume, or
OSD state.
