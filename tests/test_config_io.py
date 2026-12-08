from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from config_io import (
    CONFIG_VERSION,
    atomic_write_json,
    load_config_with_backup,
    migrate_config,
    validate_config,
)


class ConfigIOTests(unittest.TestCase):
    def test_mode_migration(self) -> None:
        migrated = migrate_config(
            {
                "channels": [
                    {},
                    {"channel_mode": "pfeiffer_rs485"},
                ]
            }
        )

        self.assertEqual(
            migrated["channels"][1]["channel_mode"],
            "rs485_device",
        )
        self.assertEqual(
            migrated["config_version"],
            CONFIG_VERSION,
        )


    def test_legacy_graph_time_modes_migrate(self) -> None:
        migrated = migrate_config(
            {
                "channels": [
                    {"graph_time_mode": "rolling_30"},
                    {"graph_time_mode": "full"},
                ]
            }
        )
        self.assertEqual(migrated["channels"][0]["graph_time_mode"], "30")
        self.assertEqual(migrated["channels"][1]["graph_time_mode"], "3600")

    def test_semantic_enum_validation(self) -> None:
        invalid_configs = (
            {"input_mode": "banana"},
            {"display_mode": "banana"},
            {"ui_theme": "banana"},
            {"recording_mode": "banana"},
            {"channels": [{"channel_mode": "banana"}]},
            {"channels": [{"measurement_source": "banana"}]},
            {"channels": [{"custom_mapping_mode": "banana"}]},
            {"channels": [{"rs485_protocol": "banana"}]},
            {"channels": [{"rs485_address_mode": "banana"}]},
        )
        for data in invalid_configs:
            with self.subTest(data=data), self.assertRaises(ValueError):
                validate_config(migrate_config(data))

    def test_rs485_channel_settings_survive_restart(self) -> None:
        """An RS485 selection saved by the UI must be accepted at startup."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            primary = root / "config.json"
            backup = root / "config.backup.json"
            saved = {
                "channels": [
                    {"sensor": "PSG50X", "measurement_source": "analog"},
                    {
                        "channel_mode": "rs485_device",
                        "measurement_source": "rs485",
                        "rs485_protocol": "edwards_serial",
                        "rs485_address_mode": "auto",
                        "rs485_address": 0,
                        "rs485_profile_key": "Edwards",
                    },
                ]
            }
            atomic_write_json(primary, saved)
            atomic_write_json(backup, {"channels": [{}, {}]})
            restored, source = load_config_with_backup(primary, backup)
            self.assertEqual(source, "primary")
            self.assertEqual(restored["channels"][1]["measurement_source"], "rs485")
            self.assertEqual(restored["channels"][1]["rs485_address"], 0)
            self.assertEqual(restored["channels"][1]["rs485_profile_key"], "Edwards")

    def test_new_channel_fields_are_type_checked(self) -> None:
        invalid_configs = (
            {"channels": [{"alarm_on_measurement_error": "false"}]},
            {"channels": [{"show_rs485_controls": "true"}]},
            {"channels": [{"rs485_protocol": 123}]},
        )
        for data in invalid_configs:
            with self.subTest(data=data), self.assertRaises(ValueError):
                validate_config(migrate_config(data))

    def test_atomic_write_creates_previous_backup(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config = root / "config.json"
            backup = root / "config.backup.json"

            atomic_write_json(config, {"value": 1})
            atomic_write_json(
                config,
                {"value": 2},
                backup_path=backup,
            )

            self.assertEqual(
                json.loads(config.read_text())["value"],
                2,
            )
            self.assertEqual(
                json.loads(backup.read_text())["value"],
                1,
            )

    def test_semantically_invalid_primary_uses_backup(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config = root / "config.json"
            backup = root / "config.backup.json"

            config.write_text(
                json.dumps({"display_mode": "banana"}),
                encoding="utf-8",
            )
            backup.write_text(
                json.dumps({"display_mode": "both"}),
                encoding="utf-8",
            )

            data, source = load_config_with_backup(config, backup)

            self.assertEqual(source, "backup")
            self.assertEqual(data["display_mode"], "both")

    def test_invalid_primary_uses_backup(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config = root / "config.json"
            backup = root / "config.backup.json"

            config.write_text('{"broken":', encoding="utf-8")
            backup.write_text(
                json.dumps({"display_mode": "both"}),
                encoding="utf-8",
            )

            data, source = load_config_with_backup(
                config,
                backup,
            )

            self.assertEqual(source, "backup")
            self.assertEqual(data["display_mode"], "both")


if __name__ == "__main__":
    unittest.main()
