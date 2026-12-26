"""Regression tests for config and options flows."""

from __future__ import annotations

import asyncio
import sys
import unittest
from io import BytesIO
from types import MappingProxyType, ModuleType
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from homeassistant_stubs import (
    install_homeassistant_stubs,
    make_entry,
    make_hass,
    make_metric,
    make_station,
)


class RequiredStub:
    def __init__(self, schema: str, default=None) -> None:
        self.schema = schema
        self.default = default

    def __hash__(self) -> int:
        return hash(self.schema)


class SchemaStub:
    def __init__(self, schema) -> None:
        self.schema = schema


install_homeassistant_stubs()
voluptuous = sys.modules.setdefault("voluptuous", ModuleType("voluptuous"))
voluptuous.Required = RequiredStub
voluptuous.Schema = SchemaStub

from custom_components.wiener_luft import (  # noqa: E402
    config_flow as config_flow_module,
)
from custom_components.wiener_luft import (  # noqa: E402
    config_flow_data as config_flow_data_module,
)
from custom_components.wiener_luft import exceptions as exceptions_module  # noqa: E402
from custom_components.wiener_luft import fetch as fetch_module  # noqa: E402
from custom_components.wiener_luft import snapshots as snapshots_module  # noqa: E402
from custom_components.wiener_luft.const import (  # noqa: E402
    MEASUREMENTS_URL,
    SOURCE_SNAPSHOT,
    STATIONS_URL,
)
from custom_components.wiener_luft.models import IntegrationData  # noqa: E402


def read_selector(schema):
    field, selector = next(iter(schema.schema.items()))
    default = field.default() if callable(field.default) else field.default
    return str(field.schema), default, selector.config


def make_flow_data(stations, measurements):
    return IntegrationData(
        stations=stations,
        measurements=measurements,
    )


class ConfigFlowTest(unittest.TestCase):
    def test_fetch_flow_data_returns_stations_and_measurements(self) -> None:
        stations = {"STA1": make_station("STA1", "Alpha")}
        measurements = {("STA1", "PM25"): make_metric(12.3, "1MW")}

        with (
            patch.object(
                config_flow_data_module,
                "async_fetch_stations",
                return_value=stations,
            ),
            patch.object(
                config_flow_data_module,
                "async_fetch_measurements",
                return_value=measurements,
            ),
        ):
            data, error_key, placeholders = asyncio.run(
                config_flow_data_module.async_fetch_flow_data(make_hass())
            )

        self.assertEqual(make_flow_data(stations, measurements), data)
        self.assertIsNone(error_key)
        self.assertIsNone(placeholders)

    def test_fetch_flow_data_returns_station_fetch_error(self) -> None:
        with patch.object(
            config_flow_data_module,
            "async_fetch_stations",
            side_effect=exceptions_module.FlowFetchError(
                "cannot_connect", {"url": STATIONS_URL}
            ),
        ):
            data, error_key, placeholders = asyncio.run(
                config_flow_data_module.async_fetch_flow_data(make_hass())
            )

        self.assertIsNone(data)
        self.assertEqual("stations_cannot_connect", error_key)
        self.assertEqual({"url": STATIONS_URL}, placeholders)

    def test_fetch_flow_data_returns_measurement_fetch_error(self) -> None:
        with (
            patch.object(
                config_flow_data_module,
                "async_fetch_stations",
                return_value={},
            ),
            patch.object(
                config_flow_data_module,
                "async_fetch_measurements",
                side_effect=exceptions_module.FlowFetchError(
                    "invalid_response", {"url": MEASUREMENTS_URL}
                ),
            ),
        ):
            data, error_key, placeholders = asyncio.run(
                config_flow_data_module.async_fetch_flow_data(make_hass())
            )

        self.assertIsNone(data)
        self.assertEqual("measurements_invalid_response", error_key)
        self.assertEqual({"url": MEASUREMENTS_URL}, placeholders)

    def test_load_measurement_names_returns_empty_for_missing_translation(self) -> None:
        self.assertEqual(
            {},
            config_flow_data_module._load_measurement_names_from_file(
                "zz-test-missing"
            ),
        )

    def test_load_measurement_names_fail_for_invalid_translation_structure(
        self,
    ) -> None:
        config_flow_data_module._load_measurement_names_from_file.cache_clear()

        with (
            patch.object(config_flow_data_module.Path, "exists", return_value=True),
            patch.object(
                config_flow_data_module.Path,
                "read_text",
                return_value='{"entity": {}}',
            ),
            self.assertRaisesRegex(ValueError, "missing 'sensor'"),
        ):
            config_flow_data_module._load_measurement_names_from_file("zz-test-invalid")

        config_flow_data_module._load_measurement_names_from_file.cache_clear()

    def test_load_measurement_names_ignores_invalid_sensor_entries(self) -> None:
        config_flow_data_module._load_measurement_names_from_file.cache_clear()

        with (
            patch.object(config_flow_data_module.Path, "exists", return_value=True),
            patch.object(
                config_flow_data_module.Path,
                "read_text",
                return_value=(
                    '{"entity": {"sensor": {'
                    '"pm25": {"name": "PM2.5"}, "o3": {}, "no2": 1}}}'
                ),
            ),
        ):
            names = config_flow_data_module._load_measurement_names_from_file(
                "zz-test-sensors"
            )

        self.assertEqual({"pm25": "PM2.5"}, names)
        config_flow_data_module._load_measurement_names_from_file.cache_clear()

    def test_load_measurement_names_returns_empty_for_non_object_json(self) -> None:
        config_flow_data_module._load_measurement_names_from_file.cache_clear()

        with (
            patch.object(config_flow_data_module.Path, "exists", return_value=True),
            patch.object(
                config_flow_data_module.Path,
                "read_text",
                return_value="[]",
            ),
        ):
            names = config_flow_data_module._load_measurement_names_from_file(
                "zz-test-list"
            )

        self.assertEqual({}, names)
        config_flow_data_module._load_measurement_names_from_file.cache_clear()

    def test_config_flow_returns_options_flow(self) -> None:
        self.assertIsInstance(
            config_flow_module.IntegrationConfigFlow.async_get_options_flow(
                make_entry()
            ),
            config_flow_module.IntegrationOptionsFlow,
        )

    def test_user_step_aborts_when_station_fetch_fails(self) -> None:
        flow = config_flow_module.IntegrationConfigFlow()
        flow.hass = make_hass()

        with patch.object(
            config_flow_module,
            "async_fetch_flow_data",
            return_value=(None, "stations_cannot_connect", {"url": STATIONS_URL}),
        ):
            result = asyncio.run(flow.async_step_user())

        self.assertEqual("abort", result["type"])
        self.assertEqual("stations_cannot_connect", result["reason"])
        self.assertEqual({"url": STATIONS_URL}, result["description_placeholders"])

    def test_user_step_aborts_when_measurement_fetch_fails(self) -> None:
        flow = config_flow_module.IntegrationConfigFlow()
        flow.hass = make_hass()

        with (
            patch.object(
                config_flow_module,
                "async_fetch_flow_data",
                return_value=(
                    None,
                    "measurements_cannot_connect",
                    {"url": MEASUREMENTS_URL},
                ),
            ),
        ):
            result = asyncio.run(flow.async_step_user())

        self.assertEqual("abort", result["type"])
        self.assertEqual("measurements_cannot_connect", result["reason"])
        self.assertEqual({"url": MEASUREMENTS_URL}, result["description_placeholders"])

    def test_user_step_defaults_to_all_stations(self) -> None:
        flow = config_flow_module.IntegrationConfigFlow()
        flow.hass = make_hass()

        with (
            patch.object(
                config_flow_module,
                "async_fetch_flow_data",
                return_value=(
                    make_flow_data(
                        {
                            "STA2": make_station("STA2", "Beta"),
                            "STA1": make_station("STA1", "Alpha"),
                        },
                        {},
                    ),
                    None,
                    None,
                ),
            ),
        ):
            result = asyncio.run(flow.async_step_user())

        field_name, default, selector_config = read_selector(result["data_schema"])
        self.assertEqual("form", result["type"])
        self.assertEqual("user", result["step_id"])
        self.assertEqual({"station_count": "2"}, result["description_placeholders"])
        self.assertEqual("stations", field_name)
        self.assertEqual(["STA1", "STA2"], default)
        self.assertTrue(selector_config["multiple"])
        self.assertEqual(
            [
                {"value": "STA1", "label": "Alpha"},
                {"value": "STA2", "label": "Beta"},
            ],
            selector_config["options"],
        )

    def test_user_step_orders_stations_by_distance(self) -> None:
        flow = config_flow_module.IntegrationConfigFlow()
        flow.hass = make_hass(latitude=48.2, longitude=16.3)

        with (
            patch.object(
                config_flow_module,
                "async_fetch_flow_data",
                return_value=(
                    make_flow_data(
                        {
                            "S3": make_station("S3", "Charlie", latitude=48.25),
                            "S6": make_station("S6", "Zulu", latitude=48.2),
                            "S2": make_station("S2", "Bravo", latitude=48.23),
                            "S5": make_station("S5", "Echo", latitude=48.24),
                            "S1": make_station("S1", "Alpha", latitude=48.21),
                            "S4": make_station("S4", "Mike", latitude=48.22),
                        },
                        {},
                    ),
                    None,
                    None,
                ),
            ),
        ):
            result = asyncio.run(flow.async_step_user())

        _, default, selector_config = read_selector(result["data_schema"])
        self.assertEqual(["S6", "S1", "S4", "S2", "S5"], default)
        self.assertEqual(
            [
                {"value": "S6", "label": "Zulu (0 km)"},
                {"value": "S1", "label": "Alpha (1 km)"},
                {"value": "S4", "label": "Mike (2 km)"},
                {"value": "S2", "label": "Bravo (3 km)"},
                {"value": "S5", "label": "Echo (4 km)"},
                {"value": "S3", "label": "Charlie (6 km)"},
            ],
            selector_config["options"],
        )

    def test_user_step_falls_back_when_station_coordinates_are_missing(self) -> None:
        flow = config_flow_module.IntegrationConfigFlow()
        flow.hass = make_hass(latitude=48.2, longitude=16.3)

        with (
            patch.object(
                config_flow_module,
                "async_fetch_flow_data",
                return_value=(
                    make_flow_data(
                        {
                            "STA2": make_station(
                                "STA2", "Beta", latitude=None, longitude=None
                            ),
                            "STA1": make_station("STA1", "Alpha"),
                        },
                        {},
                    ),
                    None,
                    None,
                ),
            ),
        ):
            result = asyncio.run(flow.async_step_user())

        _, default, selector_config = read_selector(result["data_schema"])
        self.assertEqual(["STA1", "STA2"], default)
        self.assertEqual(
            [
                {"value": "STA1", "label": "Alpha"},
                {"value": "STA2", "label": "Beta"},
            ],
            selector_config["options"],
        )

    def test_measurement_step_marks_partial_availability(self) -> None:
        flow = config_flow_module.IntegrationConfigFlow()
        flow.hass = make_hass()

        with (
            patch.object(
                config_flow_module,
                "async_fetch_flow_data",
                return_value=(
                    make_flow_data(
                        {
                            "STA1": make_station("STA1", "Alpha"),
                            "STA2": make_station("STA2", "Beta"),
                        },
                        {
                            ("STA1", "PM25"): make_metric(12.3, "1MW"),
                            ("STA1", "O3"): make_metric(5.0, "HMW"),
                            ("STA2", "PM25"): make_metric(11.8, "1MW"),
                            ("STA2", "O3"): make_metric(None, None),
                        },
                    ),
                    None,
                    None,
                ),
            ),
        ):
            result = asyncio.run(flow.async_step_user({"stations": ["STA1", "STA2"]}))

        _, default, selector_config = read_selector(result["data_schema"])
        self.assertEqual("measurements", result["step_id"])
        self.assertEqual(["PM25", "O3"], default)
        self.assertEqual(
            [
                {"value": "PM25", "label": "PM2.5 (2/2)"},
                {"value": "O3", "label": "Ozone (1/2)"},
            ],
            selector_config["options"][:2],
        )

    def test_measurement_step_creates_entry(self) -> None:
        flow = config_flow_module.IntegrationConfigFlow()
        flow.hass = make_hass()
        stations = {"STA1": make_station("STA1", "Alpha")}
        measurements = {("STA1", "PM25"): make_metric(12.3, "1MW")}

        with (
            patch.object(
                config_flow_module,
                "async_fetch_flow_data",
                return_value=(make_flow_data(stations, measurements), None, None),
            ),
        ):
            asyncio.run(flow.async_step_user({"stations": ["STA1"]}))
            result = asyncio.run(
                flow.async_step_measurements({"measurements": ["PM25"]})
            )

        self.assertEqual("create_entry", result["type"])
        self.assertEqual(
            {
                "stations": ["STA1"],
                "measurements": ["PM25"],
                SOURCE_SNAPSHOT: snapshots_module.build_availability_snapshot(
                    make_flow_data(stations, measurements)
                ),
            },
            result["data"],
        )

    def test_user_step_requires_station_selection(self) -> None:
        flow = config_flow_module.IntegrationConfigFlow()
        flow.hass = make_hass()

        with (
            patch.object(
                config_flow_module,
                "async_fetch_flow_data",
                return_value=(
                    make_flow_data({"STA1": make_station("STA1", "Alpha")}, {}),
                    None,
                    None,
                ),
            ),
        ):
            result = asyncio.run(flow.async_step_user({"stations": []}))

        self.assertEqual("form", result["type"])
        self.assertEqual({"base": "station_required"}, result["errors"])

    def test_measurement_step_requires_measurement_selection(self) -> None:
        flow = config_flow_module.IntegrationConfigFlow()
        flow.hass = make_hass()

        with (
            patch.object(
                config_flow_module,
                "async_fetch_flow_data",
                return_value=(
                    make_flow_data(
                        {"STA1": make_station("STA1", "Alpha")},
                        {("STA1", "PM25"): make_metric(12.3, "1MW")},
                    ),
                    None,
                    None,
                ),
            ),
        ):
            asyncio.run(flow.async_step_user({"stations": ["STA1"]}))
            result = asyncio.run(flow.async_step_measurements({"measurements": []}))

        self.assertEqual("form", result["type"])
        self.assertEqual({"base": "measurement_required"}, result["errors"])

    def test_measurement_step_aborts_when_data_fetch_fails(self) -> None:
        flow = config_flow_module.IntegrationConfigFlow()
        flow.hass = make_hass()

        with patch.object(
            config_flow_module,
            "async_fetch_flow_data",
            return_value=(
                None,
                "measurements_cannot_connect",
                {"url": MEASUREMENTS_URL},
            ),
        ):
            result = asyncio.run(flow.async_step_measurements())

        self.assertEqual("abort", result["type"])
        self.assertEqual("measurements_cannot_connect", result["reason"])

    def test_measurement_names_fall_back_to_english_for_missing_translations(
        self,
    ) -> None:
        with patch.object(
            config_flow_data_module,
            "_load_measurement_names_from_file",
            side_effect=[{"pm25": "Feinstaub"}, {"pm25": "PM2.5", "o3": "Ozone"}],
        ):
            names = asyncio.run(
                config_flow_data_module.async_get_measurement_names(
                    make_hass(language="de")
                )
            )

        self.assertEqual("Feinstaub", names["PM25"])
        self.assertEqual("Ozone", names["O3"])


class OptionsFlowTest(unittest.TestCase):
    def test_init_aborts_when_data_fetch_fails(self) -> None:
        flow = config_flow_module.IntegrationOptionsFlow()
        flow._config_entry = make_entry()
        flow.hass = make_hass()

        with patch.object(
            config_flow_module,
            "async_fetch_flow_data",
            return_value=(None, "stations_cannot_connect", {"url": STATIONS_URL}),
        ):
            result = asyncio.run(flow.async_step_init())

        self.assertEqual("abort", result["type"])
        self.assertEqual("stations_cannot_connect", result["reason"])

    def test_init_requires_station_selection(self) -> None:
        flow = config_flow_module.IntegrationOptionsFlow()
        flow._config_entry = make_entry()
        flow.hass = make_hass()

        with patch.object(
            config_flow_module,
            "async_fetch_flow_data",
            return_value=(
                make_flow_data({"STA1": make_station("STA1", "Alpha")}, {}),
                None,
                None,
            ),
        ):
            result = asyncio.run(flow.async_step_init({"stations": []}))

        self.assertEqual("form", result["type"])
        self.assertEqual({"base": "station_required"}, result["errors"])

    def test_measurement_step_requires_measurement_selection(self) -> None:
        flow = config_flow_module.IntegrationOptionsFlow()
        flow._config_entry = make_entry()
        flow.hass = make_hass()

        with patch.object(
            config_flow_module,
            "async_fetch_flow_data",
            return_value=(
                make_flow_data(
                    {"STA1": make_station("STA1", "Alpha")},
                    {("STA1", "PM25"): make_metric(12.3, "1MW")},
                ),
                None,
                None,
            ),
        ):
            asyncio.run(flow.async_step_init({"stations": ["STA1"]}))
            result = asyncio.run(flow.async_step_measurements({"measurements": []}))

        self.assertEqual("form", result["type"])
        self.assertEqual({"base": "measurement_required"}, result["errors"])

    def test_measurement_step_aborts_when_data_fetch_fails(self) -> None:
        flow = config_flow_module.IntegrationOptionsFlow()
        flow._config_entry = make_entry()
        flow.hass = make_hass()

        with patch.object(
            config_flow_module,
            "async_fetch_flow_data",
            return_value=(
                None,
                "measurements_cannot_connect",
                {"url": MEASUREMENTS_URL},
            ),
        ):
            result = asyncio.run(flow.async_step_measurements())

        self.assertEqual("abort", result["type"])
        self.assertEqual("measurements_cannot_connect", result["reason"])

    def test_init_uses_existing_explicit_preferences(self) -> None:
        flow = config_flow_module.IntegrationOptionsFlow()
        flow._config_entry = make_entry(
            data=MappingProxyType({"stations": ["STA1"], "measurements": ["PM25"]}),
            options=MappingProxyType({}),
        )
        flow.hass = make_hass()

        with (
            patch.object(
                config_flow_module,
                "async_fetch_flow_data",
                return_value=(
                    make_flow_data(
                        {
                            "STA1": make_station("STA1", "Alpha"),
                            "STA2": make_station("STA2", "Beta"),
                        },
                        {},
                    ),
                    None,
                    None,
                ),
            ),
        ):
            result = asyncio.run(flow.async_step_init())

        _, default, _selector_config = read_selector(result["data_schema"])
        self.assertEqual(["STA1"], default)

    def test_init_falls_back_when_saved_preferences_are_outdated(self) -> None:
        flow = config_flow_module.IntegrationOptionsFlow()
        flow._config_entry = make_entry(
            data=MappingProxyType({"stations": ["STA9"], "measurements": ["ZZ"]}),
            options=MappingProxyType({}),
        )
        flow.hass = make_hass()

        with (
            patch.object(
                config_flow_module,
                "async_fetch_flow_data",
                return_value=(
                    make_flow_data(
                        {
                            "STA1": make_station("STA1", "Alpha"),
                            "STA2": make_station("STA2", "Beta"),
                        },
                        {
                            ("STA1", "PM25"): make_metric(12.3, "1MW"),
                            ("STA2", "O3"): make_metric(5.0, "HMW"),
                        },
                    ),
                    None,
                    None,
                ),
            ),
        ):
            station_result = asyncio.run(flow.async_step_init())
            measurement_result = asyncio.run(
                flow.async_step_init({"stations": ["STA1", "STA2"]})
            )

        _, station_default, _station_selector = read_selector(
            station_result["data_schema"]
        )
        _, measurement_default, measurement_selector = read_selector(
            measurement_result["data_schema"]
        )
        self.assertEqual(["STA1", "STA2"], station_default)
        self.assertEqual(["PM25", "O3"], measurement_default)
        self.assertEqual(
            [
                {"value": "PM25", "label": "PM2.5 (1/2)"},
                {"value": "O3", "label": "Ozone (1/2)"},
            ],
            measurement_selector["options"],
        )

    def test_measurement_step_preserves_selection_when_a_value_is_missing(self) -> None:
        flow = config_flow_module.IntegrationOptionsFlow()
        flow._config_entry = make_entry(
            data={"stations": ["STA1"], "measurements": ["PM25"]},
            options={"stations": ["STA1"], "measurements": ["PM25", "O3"]},
        )
        flow.hass = make_hass()
        data = make_flow_data(
            {"STA1": make_station("STA1", "Alpha")},
            {
                ("STA1", "PM25"): make_metric(12.3, "1MW"),
                ("STA1", "O3"): make_metric(None, None),
            },
        )

        with patch.object(
            config_flow_module,
            "async_fetch_flow_data",
            return_value=(data, None, None),
        ):
            form = asyncio.run(flow.async_step_init({"stations": ["STA1"]}))
            field, defaults, selector = read_selector(form["data_schema"])
            result = asyncio.run(flow.async_step_measurements({field: defaults}))

        self.assertEqual(["PM25", "O3"], defaults)
        self.assertEqual(
            [
                {"value": "PM25", "label": "PM2.5 (1/1)"},
                {"value": "O3", "label": "Ozone (0/1)"},
            ],
            selector["options"],
        )
        self.assertEqual("create_entry", result["type"])
        self.assertEqual(["PM25", "O3"], result["data"]["measurements"])

    def test_measurement_step_preserves_selection_without_current_readings(
        self,
    ) -> None:
        flow = config_flow_module.IntegrationOptionsFlow()
        flow._config_entry = make_entry(
            data={"stations": ["STA1"], "measurements": ["O3"]},
        )
        flow.hass = make_hass()
        data = make_flow_data({"STA1": make_station("STA1", "Alpha")}, {})

        with patch.object(
            config_flow_module,
            "async_fetch_flow_data",
            return_value=(data, None, None),
        ):
            form = asyncio.run(flow.async_step_init({"stations": ["STA1"]}))
            field, defaults, selector = read_selector(form["data_schema"])
            result = asyncio.run(flow.async_step_measurements({field: defaults}))

        self.assertEqual(["O3"], defaults)
        self.assertEqual([{"value": "O3", "label": "Ozone (0/1)"}], selector["options"])
        self.assertEqual("create_entry", result["type"])
        self.assertEqual(["O3"], result["data"]["measurements"])

    def test_measurement_step_persists_snapshot(self) -> None:
        stations = {"STA1": make_station("STA1", "Alpha")}
        measurements = {("STA1", "PM25"): make_metric(12.3, "1MW")}
        flow = config_flow_module.IntegrationOptionsFlow()
        flow._config_entry = make_entry(
            entry_id="entry-1",
            data=MappingProxyType({"stations": ["STA1"], "measurements": ["PM25"]}),
            options=MappingProxyType({}),
        )
        flow.hass = make_hass()

        with (
            patch.object(
                config_flow_module,
                "async_fetch_flow_data",
                return_value=(make_flow_data(stations, measurements), None, None),
            ),
        ):
            asyncio.run(flow.async_step_init({"stations": ["STA1"]}))
            result = asyncio.run(
                flow.async_step_measurements({"measurements": ["PM25"]})
            )

        self.assertEqual("create_entry", result["type"])
        self.assertEqual(
            {
                "stations": ["STA1"],
                "measurements": ["PM25"],
                SOURCE_SNAPSHOT: snapshots_module.build_availability_snapshot(
                    make_flow_data(stations, measurements)
                ),
            },
            result["data"],
        )

    def test_options_flow_uses_reload_base_class(self) -> None:
        self.assertTrue(
            issubclass(
                config_flow_module.IntegrationOptionsFlow,
                config_flow_module.OptionsFlowWithReload,
            )
        )

    def test_fetch_payload_raises_connect_error(self) -> None:
        with (
            patch.object(
                fetch_module,
                "urlopen",
                side_effect=URLError("offline"),
            ),
            self.assertRaises(exceptions_module.FlowFetchError) as err,
        ):
            fetch_module._fetch_payload("https://example.test")

        self.assertEqual("cannot_connect", err.exception.reason)
        self.assertEqual({"url": "https://example.test"}, err.exception.placeholders)

    def test_fetch_payload_retries_server_error_and_returns_response(self) -> None:
        url = "https://example.test"
        server_error = HTTPError(url, 500, "Server error", None, None)

        with patch.object(
            fetch_module, "urlopen", side_effect=[server_error, BytesIO(b"data")]
        ) as urlopen_mock:
            result = fetch_module._fetch_payload(url)

        self.assertEqual(b"data", result)
        self.assertEqual(2, urlopen_mock.call_count)

    def test_fetch_payload_stops_after_second_server_error(self) -> None:
        url = "https://example.test"
        first_error = HTTPError(url, 500, "Server error", None, None)
        second_error = HTTPError(url, 503, "Unavailable", None, None)

        with (
            patch.object(
                fetch_module, "urlopen", side_effect=[first_error, second_error]
            ) as urlopen_mock,
            self.assertLogs(fetch_module.LOGGER.name, level="WARNING") as logs,
            self.assertRaises(exceptions_module.FlowFetchError) as err,
        ):
            fetch_module._fetch_payload(url)

        self.assertEqual(2, urlopen_mock.call_count)
        self.assertEqual("cannot_connect", err.exception.reason)
        self.assertIs(err.exception.__cause__, second_error)
        self.assertIn("503 Unavailable", logs.output[0])

    def test_fetch_payload_does_not_retry_client_error(self) -> None:
        url = "https://example.test"
        client_error = HTTPError(url, 404, "Not found", None, None)

        with (
            patch.object(fetch_module, "urlopen", side_effect=client_error) as mock,
            self.assertRaises(exceptions_module.FlowFetchError) as err,
        ):
            fetch_module._fetch_payload(url)

        self.assertEqual(1, mock.call_count)
        self.assertEqual("cannot_connect", err.exception.reason)
        self.assertIs(err.exception.__cause__, client_error)

    def test_fetch_measurements_invalid_response_includes_url(self) -> None:
        with (
            patch.object(
                fetch_module,
                "_fetch_payload",
                return_value=b"not a valid csv payload",
            ),
            self.assertRaises(exceptions_module.FlowFetchError) as err,
        ):
            asyncio.run(fetch_module.async_fetch_measurements(make_hass()))

        self.assertEqual("invalid_response", err.exception.reason)
        self.assertEqual({"url": MEASUREMENTS_URL}, err.exception.placeholders)
