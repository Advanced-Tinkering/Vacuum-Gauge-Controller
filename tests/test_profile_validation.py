from __future__ import annotations

import json
import unittest
from pathlib import Path

from profile_validation import (
    validate_rs485_profile_document,
    validate_sensor_document,
)


ROOT = Path(__file__).resolve().parents[1]


class ProfileValidationTests(unittest.TestCase):
    def test_all_shipped_sensor_profiles_validate(self) -> None:
        validated = 0

        for path in sorted((ROOT / "sensors").glob("*.json")):
            if path.name.startswith("."):
                continue

            document = json.loads(
                path.read_text(encoding="utf-8")
            )

            if not isinstance(document, dict):
                continue
            if "name" not in document or "profile" not in document:
                continue

            name, profile = validate_sensor_document(document)
            self.assertTrue(name)
            self.assertTrue(profile["units"])
            validated += 1

        self.assertGreater(validated, 0)

    def test_all_shipped_rs485_profiles_validate(self) -> None:
        paths = sorted(
            (ROOT / "rs485_devices").glob("*.json")
        )
        self.assertGreater(len(paths), 0)

        for path in paths:
            document = json.loads(
                path.read_text(encoding="utf-8")
            )
            key, data = validate_rs485_profile_document(
                document,
                fallback_key=path.stem,
            )
            self.assertTrue(key)
            self.assertTrue(data["parameters"])

    def test_broken_sensor_formula_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            validate_sensor_document(
                {
                    "name": "Broken",
                    "profile": {
                        "formula": "__import__('os')",
                        "units": {
                            "mbar": {
                                "to_mbar": 1.0,
                            }
                        },
                    },
                }
            )


if __name__ == "__main__":
    unittest.main()
