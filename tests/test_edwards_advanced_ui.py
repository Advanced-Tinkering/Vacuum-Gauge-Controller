"""Regression coverage for the Edwards dashboard / Advanced diagnostic split."""
from __future__ import annotations

import ast
from pathlib import Path
import unittest

from edwards_protocol import status_text

ROOT = Path(__file__).resolve().parents[1]


class EdwardsAdvancedUITests(unittest.TestCase):
    def test_diagnostic_status_text_not_rendered_on_main_dashboard(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        show_valid = next(
            node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "show_valid"
        )
        called_names = {
            node.func.id
            for node in ast.walk(show_valid)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertNotIn("edwards_status_text", called_names)
        self.assertNotIn("status_text as edwards_status_text", source)

    def test_diagnostics_are_in_edwards_advanced_readings_tab(self):
        source = (ROOT / "edwards_ui.py").read_text(encoding="utf-8")
        before = source.index('info = QWidget();info_layout = QVBoxLayout(info)')
        group = source.index('status_group = QGroupBox("Live pump status")')
        added = source.index('info_layout.addWidget(status_group)')
        tab = source.index('self.tabs.addTab(info, "Readings / service history")')
        self.assertLess(before, group)
        self.assertLess(group, added)
        self.assertLess(added, tab)
        self.assertIn('self.live_status.setText(status_text(self.state.pump_values, fresh=fresh))', source)
        self.assertIn('self.state.rs485_value_fresh(p)', source)

    def test_three_diagnostic_indicators_are_always_visible(self):
        values = {829: 2, 830: (1 << 6) | (1 << 8) | (1 << 10), 828: 0, 827: 0}
        result = status_text(values)
        self.assertIn('Power limit active (system status 2, bit 0): INACTIVE', result)
        self.assertIn('Standby active (system status 1, bit 2): INACTIVE', result)
        self.assertIn('Controller temperature limiting current (warning register, bit 6): INACTIVE', result)
        self.assertIn('Status: Warning, Unknown/reserved bit 8, Unknown/reserved bit 10', result)

    def test_diagnostic_active_bits_are_identified(self):
        result = status_text({829: (1 << 2), 830: (1 << 0), 828: (1 << 6), 827: 0})
        for label in ('Power limit active (system status 2, bit 0): ACTIVE',
                      'Standby active (system status 1, bit 2): ACTIVE',
                      'Controller temperature limiting current (warning register, bit 6): ACTIVE'):
            self.assertIn(label, result)

    def test_missing_or_stale_status_never_claims_inactive(self):
        for text in (status_text({}), status_text({829: 0, 830: 0, 828: 0, 827: 0}, fresh=False)):
            self.assertEqual(text.count('UNAVAILABLE'), 3)
            self.assertNotIn('INACTIVE', text)

    def test_all_five_fields_remain_available_in_advanced(self):
        result = status_text({829: 2, 830: 0, 828: 0, 827: 0})
        for field in ("Control:", "State:", "Status:", "Warnings:", "Faults:"):
            with self.subTest(field=field):
                self.assertIn(field, result)


if __name__ == "__main__":
    unittest.main()
