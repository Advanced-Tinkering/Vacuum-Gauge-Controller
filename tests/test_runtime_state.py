from __future__ import annotations

import unittest

from runtime_state import (
    AlarmEventType,
    AlarmKind,
    AlarmRuntime,
    ChannelMode,
    highest_priority_alarm,
    normalize_channel_mode,
)


class RuntimeStateTests(unittest.TestCase):
    def test_legacy_rs485_mode_migrates(self) -> None:
        self.assertEqual(
            normalize_channel_mode("pfeiffer_rs485", 1),
            ChannelMode.RS485_DEVICE,
        )

    def test_channel_one_cannot_use_rs485(self) -> None:
        self.assertEqual(
            normalize_channel_mode(ChannelMode.RS485_DEVICE, 0),
            ChannelMode.VACUUM_GAUGE,
        )

    def test_alarm_priority(self) -> None:
        self.assertEqual(
            highest_priority_alarm(
                [AlarmKind.LOW, AlarmKind.HIGH]
            ),
            AlarmKind.HIGH,
        )
        self.assertEqual(
            highest_priority_alarm(
                [AlarmKind.HIGH, AlarmKind.ERROR]
            ),
            AlarmKind.ERROR,
        )

    def test_alarm_trigger_and_clear(self) -> None:
        runtime = AlarmRuntime()

        events = runtime.observe(
            AlarmKind.HIGH,
            "HIGH PRESSURE ALARM",
            monotonic_s=1.0,
        )
        self.assertEqual(
            [event.event_type for event in events],
            [AlarmEventType.TRIGGERED],
        )

        self.assertEqual(
            runtime.observe(
                AlarmKind.HIGH,
                "HIGH PRESSURE ALARM",
                monotonic_s=2.0,
            ),
            [],
        )

        events = runtime.observe(
            None,
            "",
            monotonic_s=3.0,
        )
        self.assertEqual(
            [event.event_type for event in events],
            [AlarmEventType.CLEARED],
        )

    def test_acknowledge_and_dismiss_are_distinct(self) -> None:
        runtime = AlarmRuntime()
        runtime.observe(
            AlarmKind.LOW,
            "LOW PRESSURE ALARM",
            monotonic_s=1.0,
        )

        ack = runtime.acknowledge(monotonic_s=2.0)
        self.assertEqual(
            ack.event_type,
            AlarmEventType.ACKNOWLEDGED,
        )
        self.assertIsNone(runtime.audible_condition)
        self.assertIsNotNone(runtime.visible_condition)

        dismiss = runtime.dismiss(monotonic_s=3.0)
        self.assertEqual(
            dismiss.event_type,
            AlarmEventType.DISMISSED,
        )
        self.assertIsNone(runtime.visible_condition)

    def test_new_alarm_rearms_after_clear(self) -> None:
        runtime = AlarmRuntime()
        runtime.observe(
            AlarmKind.HIGH,
            "HIGH PRESSURE ALARM",
        )
        runtime.dismiss()
        runtime.observe(None, "")

        events = runtime.observe(
            AlarmKind.HIGH,
            "HIGH PRESSURE ALARM",
        )

        self.assertEqual(
            events[0].event_type,
            AlarmEventType.TRIGGERED,
        )
        self.assertFalse(runtime.dismissed)


if __name__ == "__main__":
    unittest.main()
