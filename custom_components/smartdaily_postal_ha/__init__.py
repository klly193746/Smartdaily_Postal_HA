
from .const import DOMAIN

PLATFORMS = ["sensor", "camera"]


async def async_setup_entry(hass, config_entry):
    """Set up smartdaily_postal_ha from a config entry."""
    config_entry.async_on_unload(
        config_entry.add_update_listener(async_reload_entry)
    )
    # Forward the setup to the sensor and camera platforms
    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)
    return True


async def async_reload_entry(hass, config_entry):
    """Reload config entry when options are updated."""
    await hass.config_entries.async_reload(config_entry.entry_id)


async def async_unload_entry(hass, config_entry):
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(config_entry, PLATFORMS)
    if unload_ok and DOMAIN in hass.data:
        hass.data[DOMAIN].pop(config_entry.entry_id, None)
        hass.data[DOMAIN].pop(f"{config_entry.entry_id}_bulletin", None)
    return unload_ok
