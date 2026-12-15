# Bronze quality review

Reviewed on 2026-12-15 against Home Assistant's current
[Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/rules/).
This is a repository audit, not an official Home Assistant quality-tier claim.

## Result

The implementation satisfies or is exempt from all 20 Bronze rules. The two
previous blockers are now closed: local brand assets are bundled, and executable
Home Assistant flow tests cover all lines and recovery paths in `config_flow.py`.

## Rule-by-rule evidence

| Rule | Status | Evidence or exemption |
| --- | --- | --- |
| `action-setup` | Done | `async_setup` calls the callback-based registrar in `services.py`; unloaded-entry calls raise `ServiceValidationError`. |
| `appropriate-polling` | Exempt | The manifest declares `local_push`; the integration does not poll. |
| `brands` | Done | `brand/` contains the light and dark Loewe icon and logo assets at standard and 2× resolutions, with automated PNG metadata checks. |
| `common-modules` | Done | Shared entity behavior is in `entity.py`; the push design does not use a coordinator. |
| `config-flow` | Done | `manifest.json` enables the UI flow; fields are translated, described, and use selectors. |
| `config-flow-test-coverage` | Done | Official Home Assistant fixtures drive the serial and multi-step menu options flows through success, every mapped failure, recovery, shortcut conflicts, disabling, and independent slot updates; CI enforces 100% line coverage. |
| `dependency-transparency` | Done | `serialx>=1.15.1` follows Home Assistant's shared dependency version; it is Apache-2.0 licensed, published on PyPI with provenance, and developed publicly. |
| `docs-actions` | Done | README documents every action and field. |
| `docs-conditions` | Exempt | The integration provides no custom automation conditions. |
| `docs-high-level-description` | Done | README identifies the Loewe Control Interface and supported SL420 target. |
| `docs-installation-instructions` | Done | README documents prerequisites, HACS installation, restart, and UI setup. |
| `docs-removal-instructions` | Done | README has a Removal section and describes cleanup behavior. |
| `docs-triggers` | Exempt | The integration provides no custom automation trigger platform; its event entity is documented. |
| `entity-event-setup` | Done | Dispatcher subscriptions are created in `async_added_to_hass` and registered with `async_on_remove`. |
| `entity-unique-id` | Done | Each entity uses the config-entry ID plus a platform-specific suffix. |
| `has-entity-name` | Done | The common base entity sets `_attr_has_entity_name = True`; names use translation keys. |
| `runtime-data` | Done | `LoeweRuntime` is stored in typed `ConfigEntry.runtime_data`. |
| `test-before-configure` | Done | The flow opens the serial connection, synchronizes, requests status, and closes it before creating an entry. |
| `test-before-setup` | Done | Setup starts the protocol session and raises `ConfigEntryNotReady` for retryable failures. |
| `unique-config-entry` | Exempt | The integration supports only one entry and declares `single_config_entry`; duplicate rejection is tested through the public flow API. |

## Development-checklist deviations

These do not change the 20-of-20 Bronze result, but they prevent the repository
from being ready for submission to Home Assistant Core:

- The Loewe protocol implementation lives in `protocol.py` inside the
  integration instead of a separately published Python library. The implication
  is that device communication cannot be independently released, reused, and
  supply-chain reviewed as required by the Core development checklist.
- Removing legacy transports is intentionally backward incompatible. Entries
  created with the former ESPHome or Global Cache transports will fail to load
  and must be removed and recreated using a serial connection from Home
  Assistant's inventory.
