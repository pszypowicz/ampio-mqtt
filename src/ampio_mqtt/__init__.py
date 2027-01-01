"""Async client for the Ampio Smart Home MQTT (DB-object) protocol."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Static visibility for the lazily served names below, so type
    # checkers accept them in `__all__` and resolve their types. The
    # runtime import stays inside `__getattr__`.
    from ._logic_writer import LogicWriter, WriteResult
    from .discovery import DiscoveryResult, discover

from ._address import ModuleAddress
from ._protocol import parse_module_address
from .classification import (
    INPUT_KIND_KEYS,
    OUTPUT_KIND_KEYS,
    SENSOR_KIND_KEY_PREFIXES,
    SENSOR_KIND_KEYS,
    THERMOSTAT_KIND_KEYS,
    InputKind,
    ObjectKind,
    OutputKind,
    SensorKind,
    ThermostatKind,
)
from .client import HEATING_MODES, MAX_PANEL_FIELD, AmpioAdminClient, AmpioClient
from .errors import (
    AmpioAuthError,
    AmpioConnectionError,
    AmpioError,
    AmpioNotConfigured,
    AmpioProtocolError,
    AmpioTimeoutError,
    AmpioUnsupported,
    AmpioValueError,
)
from .events import (
    AuthFailed,
    AvailabilityChanged,
    BusEventRaised,
    ClientEvent,
    ConnectionDied,
    ModuleRemoved,
    ModuleUpdated,
    NotConfigured,
    ObjectAdded,
    ObjectRemoved,
    ObjectUpdated,
    RecordSweepCompleted,
    StoreEvent,
)
from .models import (
    AccessTier,
    AmpioModule,
    AmpioObject,
    AmpioScene,
    AmpioServerInfo,
    CoverParameters,
    DesignerRecord,
    LockRefusal,
    LockTarget,
    ModuleFunction,
    ModuleRecord,
    PanelLightSignal,
    PanelSettings,
    RecordSweep,
    ThermostatState,
    format_mac,
)

__all__ = [
    "HEATING_MODES",
    "INPUT_KIND_KEYS",
    "MAX_PANEL_FIELD",
    "OUTPUT_KIND_KEYS",
    "SENSOR_KIND_KEYS",
    "SENSOR_KIND_KEY_PREFIXES",
    "THERMOSTAT_KIND_KEYS",
    "AccessTier",
    "AmpioAdminClient",
    "AmpioAuthError",
    "AmpioClient",
    "AmpioConnectionError",
    "AmpioError",
    "AmpioModule",
    "AmpioNotConfigured",
    "AmpioObject",
    "AmpioProtocolError",
    "AmpioScene",
    "AmpioServerInfo",
    "AmpioTimeoutError",
    "AmpioUnsupported",
    "AmpioValueError",
    "AuthFailed",
    "AvailabilityChanged",
    "BusEventRaised",
    "ClientEvent",
    "ConnectionDied",
    "CoverParameters",
    "DesignerRecord",
    "DiscoveryResult",
    "InputKind",
    "LockRefusal",
    "LockTarget",
    "LogicWriter",
    "ModuleAddress",
    "ModuleFunction",
    "ModuleRecord",
    "ModuleRemoved",
    "ModuleUpdated",
    "NotConfigured",
    "ObjectAdded",
    "ObjectKind",
    "ObjectRemoved",
    "ObjectUpdated",
    "OutputKind",
    "PanelLightSignal",
    "PanelSettings",
    "RecordSweep",
    "RecordSweepCompleted",
    "SensorKind",
    "StoreEvent",
    "ThermostatKind",
    "ThermostatState",
    "WriteResult",
    "discover",
    "format_mac",
    "parse_module_address",
]

__version__ = "0.83.2"


def __getattr__(name: str) -> object:
    """Load two surfaces lazily, because importing the package must not load what
    they need: the discovery one the optional zeroconf dependency (the
    ``ampio-mqtt[discovery]`` extra), and the logic writer the logic package."""
    if name in ("discover", "DiscoveryResult"):
        from . import discovery

        return getattr(discovery, name)
    if name in ("LogicWriter", "WriteResult"):
        from . import _logic_writer

        return getattr(_logic_writer, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
