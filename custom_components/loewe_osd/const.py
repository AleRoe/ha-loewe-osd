"""Constants for the Loewe OSD integration."""

DOMAIN = "loewe_osd"
PLATFORMS = ["binary_sensor", "event", "sensor"]

CONF_TRANSPORT = "transport"
CONF_DEVICE = "device"
CONF_BAUDRATE = "baudrate"
CONF_PARITY = "parity"
CONF_STOPBITS = "stopbits"
CONF_HOST = "host"
CONF_PORT = "port"
CONF_AUTH_KEY = "auth_key"

TRANSPORT_SERIAL = "serial"
TRANSPORT_ESPHOME = "esphome"
TRANSPORT_GLOBAL_CACHE = "global_cache"

DEFAULT_BAUDRATE = 9600
DEFAULT_PARITY = "N"
DEFAULT_STOPBITS = 1
DEFAULT_GLOBAL_CACHE_PORT = 4999

SIGNAL_UPDATE = f"{DOMAIN}_update"
SIGNAL_EVENT = f"{DOMAIN}_event"
