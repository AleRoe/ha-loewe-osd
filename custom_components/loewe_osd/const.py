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
CONF_ENTRY_POINT_ENABLED = "entry_point_enabled"
CONF_ENTRY_POINT_SLOT = "entry_point_slot"
CONF_ENTRY_POINT_NAME = "entry_point_name"
CONF_ENTRY_POINT_DESCRIPTION = "entry_point_description"
CONF_ENTRY_POINT_MANAGED_SLOTS = "entry_point_managed_slots"
CONF_ENTRY_POINT_REMOTE_KEY = "entry_point_remote_key"
CONF_MENU_ENABLED = "menu_enabled"
CONF_MENU_TITLE = "menu_title"
CONF_MENU_ENTITY_IDS = "menu_entity_ids"

TRANSPORT_SERIAL = "serial"
TRANSPORT_ESPHOME = "esphome"
TRANSPORT_GLOBAL_CACHE = "global_cache"

DEFAULT_BAUDRATE = 9600
DEFAULT_PARITY = "N"
DEFAULT_STOPBITS = 1
DEFAULT_GLOBAL_CACHE_PORT = 4999
DEFAULT_ENTRY_POINT_NAME = "Home Assistant"
DEFAULT_MENU_TITLE = "Home Assistant"

SIGNAL_UPDATE = f"{DOMAIN}_update"
SIGNAL_EVENT = f"{DOMAIN}_event"
