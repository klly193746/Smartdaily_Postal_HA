"""Lightweight Home Assistant module stubs for local unit tests."""

import importlib.util
import logging
import sys
import types


def _install_homeassistant_stubs():
    ha = types.ModuleType("homeassistant")
    core = types.ModuleType("homeassistant.core")
    core._LOGGER = logging.getLogger("homeassistant.core")

    const = types.ModuleType("homeassistant.const")
    const.CONF_API_KEY = "api_key"

    util = types.ModuleType("homeassistant.util")

    def Throttle(min_time):
        def decorator(func):
            return func

        return decorator

    util.Throttle = Throttle

    helpers = types.ModuleType("homeassistant.helpers")
    helpers_event = types.ModuleType("homeassistant.helpers.event")
    helpers_event.async_track_time_interval = lambda *args, **kwargs: None

    helpers_entity = types.ModuleType("homeassistant.helpers.entity")

    class Entity:
        pass

    helpers_entity.Entity = Entity

    helpers_coordinator = types.ModuleType("homeassistant.helpers.update_coordinator")

    class UpdateFailed(Exception):
        pass

    class CoordinatorEntity:
        def __init__(self, coordinator):
            self.coordinator = coordinator

    class DataUpdateCoordinator:
        def __init__(self, hass, logger, *, name, update_interval=None):
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.data = None
            self.last_update_success = True

    helpers_coordinator.UpdateFailed = UpdateFailed
    helpers_coordinator.CoordinatorEntity = CoordinatorEntity
    helpers_coordinator.DataUpdateCoordinator = DataUpdateCoordinator

    sys.modules.update(
        {
            "homeassistant": ha,
            "homeassistant.core": core,
            "homeassistant.const": const,
            "homeassistant.util": util,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.event": helpers_event,
            "homeassistant.helpers.entity": helpers_entity,
            "homeassistant.helpers.update_coordinator": helpers_coordinator,
        }
    )


if importlib.util.find_spec("homeassistant") is None:
    _install_homeassistant_stubs()
