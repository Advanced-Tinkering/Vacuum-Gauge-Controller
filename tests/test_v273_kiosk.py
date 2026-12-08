"""Pure-Python regression tests for V2.73 settings and kiosk setup."""
import ast
from pathlib import Path
import tempfile
import unittest

from install_kiosk_autostart import install, AUTOSTART_NAME, APPLICATION_NAME
from remove_kiosk_autostart import remove

ROOT = Path(__file__).resolve().parents[1]


class KioskTests(unittest.TestCase):
    def test_alarm_help_removed_and_input_mode_moved(self):
        code = (ROOT / "main.py").read_text(encoding="utf-8")
        ast.parse(code)
        self.assertNotIn("Audible limit alarms require", code)
        self.assertNotIn('gf.addRow("Measurement mode:"', code)
        self.assertIn('CollapsibleSection("Advanced system settings", expanded=False)', code)
        self.assertIn('system_form.addRow("Measurement mode:", self.input_mode_combo)', code)
        self.assertIn('selected=self.input_mode_combo.currentData()', code)

    def test_kiosk_and_desktop_paths(self):
        code = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('kiosk_mode = "--kiosk" in sys.argv[1:]', code)
        self.assertIn('window.showFullScreen()', code)
        self.assertIn('desktop = QPushButton("Exit to Desktop")', code)
        self.assertIn('self.exit_to_desktop()', code)
        self.assertIn('self.close()', code)
        self.assertIn('APP_TITLE', code)

    def test_per_user_installer_reversible(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            app = Path(td) / "app"
            app.mkdir()
            (app / ".venv" / "bin").mkdir(parents=True)
            (app / ".venv" / "bin" / "python").touch()
            (app / "start_controller.sh").write_text("#!/bin/bash\n", encoding="utf-8")
            autostart, app_entry = install(app, home)
            self.assertEqual(autostart, home / '.config' / 'autostart' / AUTOSTART_NAME)
            self.assertEqual(app_entry, home / '.local' / 'share' / 'applications' / APPLICATION_NAME)
            for entry in (autostart, app_entry):
                self.assertIn('Exec="', entry.read_text(encoding='utf-8'))
                self.assertIn(str(app.resolve()), entry.read_text(encoding='utf-8'))
            self.assertIn(' --windowed', app_entry.read_text(encoding='utf-8'))
            self.assertNotIn(' --windowed', autostart.read_text(encoding='utf-8'))
            self.assertEqual(remove(home), [autostart, app_entry])
            self.assertFalse(autostart.exists())
            self.assertFalse(app_entry.exists())

    def test_installer_wont_overwrite_unrelated_entry(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / 'home'
            app = Path(td) / 'app'
            app.mkdir()
            (app / '.venv' / 'bin').mkdir(parents=True)
            (app / '.venv' / 'bin' / 'python').touch()
            (app / 'start_controller.sh').touch()
            conflict = home / '.config' / 'autostart' / AUTOSTART_NAME
            conflict.parent.mkdir(parents=True)
            conflict.write_text('unrelated')
            with self.assertRaises(FileExistsError):
                install(app, home)
            self.assertEqual(conflict.read_text(), 'unrelated')


if __name__ == '__main__':
    unittest.main()
