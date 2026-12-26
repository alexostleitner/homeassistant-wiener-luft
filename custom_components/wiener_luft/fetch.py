"""Source fetching helpers for stations and measurements."""

from __future__ import annotations

import logging
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from homeassistant.core import HomeAssistant

from .const import (
    HTTP_TIMEOUT_SECONDS,
    MEASUREMENTS_URL,
    STATIONS_URL,
)
from .exceptions import FlowFetchError
from .measurements import SelectedMeasurements
from .measurements_parser import parse_lumes_csv
from .station import Station
from .stations_parser import parse_station_geojson

LOGGER = logging.getLogger(__name__)


def _fetch_payload(url: str) -> bytes:
    """Fetch one payload from the configured source URL."""

    retried = False
    while True:
        try:
            with urlopen(url, timeout=HTTP_TIMEOUT_SECONDS) as response:
                return response.read()
        except HTTPError as err:
            err.close()
            if not retried and 500 <= err.code < 600:
                retried = True
                continue
            LOGGER.warning("HTTP error fetching %s: %s %s", url, err.code, err.reason)
            raise FlowFetchError("cannot_connect", {"url": url}) from err
        except (URLError, TimeoutError) as err:
            raise FlowFetchError("cannot_connect", {"url": url}) from err


async def async_fetch_stations(hass: HomeAssistant) -> dict[str, Station]:
    """Fetch and parse station metadata."""

    try:
        stations = parse_station_geojson(
            await hass.async_add_executor_job(_fetch_payload, STATIONS_URL)
        )
    except FlowFetchError:
        raise
    except Exception as err:
        raise FlowFetchError("invalid_response", {"url": STATIONS_URL}) from err

    if not stations:
        raise FlowFetchError("invalid_response", {"url": STATIONS_URL})
    return stations


async def async_fetch_measurements(
    hass: HomeAssistant,
) -> SelectedMeasurements:
    """Fetch and parse current measurements."""

    try:
        return parse_lumes_csv(
            await hass.async_add_executor_job(_fetch_payload, MEASUREMENTS_URL)
        )
    except FlowFetchError:
        raise
    except Exception as err:
        raise FlowFetchError("invalid_response", {"url": MEASUREMENTS_URL}) from err
