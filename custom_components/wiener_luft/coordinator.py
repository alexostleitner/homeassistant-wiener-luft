"""Data fetch coordinator and refresh logic."""

from __future__ import annotations

import logging
from datetime import datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    MEASUREMENT_UPDATE_INTERVAL,
    NAME,
    SOURCE_SNAPSHOT,
    STALE_AFTER,
    STATION_RETRY_INTERVAL,
    STATION_SNAPSHOT,
    STATION_UPDATE_INTERVAL,
)
from .exceptions import FlowFetchError
from .fetch import async_fetch_measurements, async_fetch_stations
from .measurements import MeasurementKey, SelectedMeasurements
from .models import IntegrationData
from .snapshots import (
    build_station_snapshot,
    restore_availability_snapshot,
    restore_station_snapshot,
)
from .station import Station

LOGGER = logging.getLogger(__name__)


class IntegrationCoordinator(DataUpdateCoordinator[IntegrationData]):
    """Coordinate data refreshes."""

    def __init__(
        self, hass: HomeAssistant, config_entry: ConfigEntry | None = None
    ) -> None:
        super().__init__(
            hass,
            LOGGER,
            name=NAME,
            update_interval=MEASUREMENT_UPDATE_INTERVAL,
            config_entry=config_entry,
            always_update=False,
        )
        self._cached_stations: dict[str, Station] = {}
        self._stations_last_refresh_attempt: datetime | None = None
        self._stations_refresh_interval = STATION_UPDATE_INTERVAL

    async def _async_setup(self) -> None:
        """Load station metadata before the first measurement update."""

        if self.config_entry is not None:
            self._cached_stations = (
                restore_station_snapshot(self.config_entry.data.get(STATION_SNAPSHOT))
                or self._cached_stations
            )
        await self.async_refresh_stations(force=True)

    async def async_refresh_stations(self, force: bool = False) -> bool:
        """Refresh station metadata, retrying failures sooner."""

        now = dt_util.utcnow()
        if (
            not force
            and self._stations_last_refresh_attempt is not None
            and now - self._stations_last_refresh_attempt
            < self._stations_refresh_interval
        ):
            return False

        self._stations_last_refresh_attempt = now
        try:
            self._cached_stations = await async_fetch_stations(self.hass)
        except FlowFetchError as err:
            self._stations_refresh_interval = STATION_RETRY_INTERVAL
            if not self._cached_stations:
                # UpdateFailedUnreachable needs HA 2026.12 and distinct connection
                # errors; retain UpdateFailed for older versions and other errors.
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key=f"stations_{err.reason}",
                ) from err
            LOGGER.warning(
                "Could not refresh station metadata (%s); keeping cached data",
                err.reason,
            )
            return False

        self._stations_refresh_interval = STATION_UPDATE_INTERVAL
        if self.config_entry is not None:
            data = dict(self.config_entry.data)
            snapshot = build_station_snapshot(self._cached_stations)
            if data.get(STATION_SNAPSHOT) != snapshot:
                LOGGER.debug(
                    "Persisting station snapshot for entry %s",
                    self.config_entry.entry_id,
                )
                data[STATION_SNAPSHOT] = snapshot
                self.hass.config_entries.async_update_entry(
                    self.config_entry, data=data
                )
        return True

    async def _async_update_data(self) -> IntegrationData:
        """Fetch current measurements and combine them with cached stations."""

        station_refresh_succeeded = await self.async_refresh_stations()
        measurements = await self._async_fetch_measurements()
        now = dt_util.utcnow()
        integration_data = IntegrationData(
            stations=self._cached_stations,
            measurements=measurements,
            stale_measurements=_stale_measurement_keys(measurements, now),
        )
        if station_refresh_succeeded:
            self._log_source_changes(integration_data)

        return integration_data

    async def _async_fetch_measurements(self) -> SelectedMeasurements:
        """Fetch current measurements with the coordinator error boundary."""

        try:
            return await async_fetch_measurements(self.hass)
        except FlowFetchError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key=f"measurements_{err.reason}",
            ) from err

    def _log_source_changes(self, integration_data: IntegrationData) -> None:
        """Log source differences after a successful station refresh."""

        self._log_unknown_station_codes(integration_data)
        self._log_new_source_items(integration_data)

    def _log_unknown_station_codes(self, integration_data: IntegrationData) -> None:
        """Log stations present in measurements but missing from station metadata."""

        for station_code in integration_data.unknown_station_codes():
            LOGGER.warning(
                "Wiener Luftmessnetz CSV contains unknown station code %s that is not "
                + "present in station metadata",
                station_code,
            )

    def _log_new_source_items(self, integration_data: IntegrationData) -> None:
        """Log source items that were not present in the last stored snapshot."""

        if self.config_entry is None:
            return

        merged_entry_data = dict(self.config_entry.data)
        merged_entry_data.update(self.config_entry.options)
        previous_source_items = restore_availability_snapshot(
            merged_entry_data.get(SOURCE_SNAPSHOT)
        )
        if previous_source_items is None:
            return

        current_station_codes, current_measurement_keys = (
            integration_data.availability_items()
        )
        previous_station_codes, previous_measurement_keys = previous_source_items
        new_station_codes = current_station_codes - previous_station_codes
        new_measurement_keys = current_measurement_keys - previous_measurement_keys
        if not new_station_codes and not new_measurement_keys:
            return

        LOGGER.info(
            "Wiener Luftmessnetz exposes %d new station(s) and %d new "
            + "station/measurement combination(s) since the last saved "
            + "configuration. Open the integration options to review and save "
            + "the updated snapshot.",
            len(new_station_codes),
            len(new_measurement_keys),
        )


def _stale_measurement_keys(
    measurements: SelectedMeasurements,
    now: datetime,
) -> frozenset[MeasurementKey]:
    """Return the measurement keys that should currently be treated as stale."""

    return frozenset(
        key
        for key, reading in measurements.items()
        if reading.measured_at is not None and now - reading.measured_at > STALE_AFTER
    )
