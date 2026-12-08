"""On-screen number and filename keyboards for Raspberry Pi touch displays.

No operating-system keyboard or additional Python dependency is required.
The underlying QLineEdit values are changed only when the user confirms.
"""
from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from touch_input_validation import normalize_numeric_exponent, valid_touch_input
from touch_modal_overlay import show_touch_dialog


class TouchKeyboardDialog(QDialog):
    """Modal, screen-size-aware keyboard. All button events edit a real QLineEdit."""

    def __init__(
        self,
        parent=None,
        *,
        value: str = "",
        mode: str = "number",
        title: str = "Enter value",
        prompt: str = "",
    ) -> None:
        super().__init__(parent)
        if mode not in ("number", "text"):
            raise ValueError(f"Unsupported keyboard mode: {mode}")
        self.mode = mode
        self._shift = False
        self._letter_buttons: list[tuple[QPushButton, str]] = []
        self.setWindowTitle(title)
        self.setModal(True)
        self.setObjectName("touchKeyboardDialog")
        # The text keyboard is still a native dialog when opened via Record.
        # Keep it above its parent. Numeric Settings keypads instead use an
        # embedded overlay, which does not depend on window-manager stacking.
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        screen = parent.screen() if parent is not None and parent.screen() else QApplication.primaryScreen()
        bounds = screen.availableGeometry() if screen is not None else None
        available_width = bounds.width() if bounds is not None else 800
        available_height = bounds.height() if bounds is not None else 480
        # Numeric keypads are embedded inside Settings, not native windows.
        # Calculate their size against Settings so the outer border and the
        # last row of keys remain within the overlay even on smaller displays.
        if mode == "number" and parent is not None:
            available_width = min(available_width, parent.width())
            available_height = min(available_height, parent.height())
        max_width = max(240, available_width - 38)
        max_height = max(220, available_height - 38)
        desired_width = 745 if mode == "text" else 510
        self.setMaximumSize(max_width, max_height)

        rows = 5 if mode == "text" else 4
        key_height = max(32, min(44, (max_height - 166 - (rows - 1) * 5) // rows))
        # The recording keyboard only needs the entry, keys and footer.
        # Do not reserve room for an additional, redundant prompt row.
        desired_height = (rows * (key_height + 4) + (122 if mode == "text" else 142))
        self.resize(min(desired_width, max_width), min(desired_height, max_height))

        # A scoped stylesheet makes the keyboard usable even when the main
        # application's theme has large global button padding.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("""
            QDialog#touchKeyboardDialog {
                background-color: #252b33; color: #fafafa;
                border: 2px solid #647282; border-radius: 14px;
            }
            QDialog#touchKeyboardDialog QLabel#touchKeyboardHint {
                color: #fafafa; background-color: transparent;
                font-size: 13px; padding: 0px; margin: 0px;
            }
            QDialog#touchKeyboardDialog QLineEdit {
                background: #ffffff; color: #171717; border: 2px solid #6b9bd0;
                border-radius: 6px; padding: 6px; font-size: 19px;
            }
            QDialog#touchKeyboardDialog QPushButton {
                background: #3d4652; color: #ffffff; border: 1px solid #647282;
                border-radius: 6px; font-size: 17px; padding: 1px 3px;
                min-height: 0px; min-width: 0px;
            }
            QDialog#touchKeyboardDialog QPushButton:pressed { background: #6688ae; }
            QDialog#touchKeyboardDialog QPushButton:disabled { color: #999999; }
            QDialog#touchKeyboardDialog QPushButton#keyboardConfirm {
                background: #247e66; font-weight: bold;
            }
        """)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(5)

        if mode == "number":
            label = QLabel(prompt or "Enter a number (for example, 1.2e-3):")
            label.setObjectName("touchKeyboardHint")
            label.setMaximumHeight(24)
            label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            outer.addWidget(label)

        # Recording dialogs already describe their purpose in the window title.
        # A second "Recording name" label wastes touchscreen space and was
        # difficult to read with some application themes.
        self.entry = QLineEdit(normalize_numeric_exponent(value) if mode == "number" else value)
        self.entry.setObjectName("touchKeyboardEntry")
        self.entry.setMinimumHeight(40)
        self.entry.setPlaceholderText("1.2e-3" if mode == "number" else "Recording name")
        self.entry.textChanged.connect(self._on_entry_changed)
        outer.addWidget(self.entry)

        grid = QGridLayout()
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(4)
        outer.addLayout(grid, 1)

        if mode == "number":
            layout = [
                ["7", "8", "9", "Backspace"],
                ["4", "5", "6", "Clear"],
                ["1", "2", "3", "e"],
                ["-", "0", ".", "+"],
            ]
            for y, items in enumerate(layout):
                for x, key in enumerate(items):
                    button = self._key_button(key, key_height)
                    grid.addWidget(button, y, x)
        else:
            # Numeric keys remain available for sample IDs and dates.
            layout = [
                list("1234567890"),
                list("qwertyuiop"),
                list("asdfghjkl"),
                list("zxcvbnm"),
            ]
            for y, items in enumerate(layout):
                offset = 0 if y in (0, 1) else (1 if y == 2 else 2)
                for x, key in enumerate(items):
                    button = self._key_button(key, key_height)
                    grid.addWidget(button, y, x + offset)
                    if key.isalpha():
                        self._letter_buttons.append((button, key))
            for x, key, span in [
                (0, "Shift", 1), (1, "Space", 3), (4, "_", 1),
                (5, "-", 1), (6, ".", 1), (7, "Backspace", 2), (9, "Clear", 1),
            ]:
                grid.addWidget(self._key_button(key, key_height), 4, x, 1, span)
        for column in range(10 if mode == "text" else 4):
            grid.setColumnStretch(column, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setMinimumHeight(41)
        cancel.clicked.connect(self.reject)
        self.confirm = QPushButton("Use value" if mode == "number" else "Use name")
        self.confirm.setObjectName("keyboardConfirm")
        self.confirm.setMinimumHeight(41)
        self.confirm.clicked.connect(self.accept)
        footer.addWidget(cancel)
        footer.addWidget(self.confirm)
        outer.addLayout(footer)
        self._update_confirmation(self.entry.text())
        self.entry.setFocus()
        self.entry.selectAll()

    def _key_button(self, key: str, height: int) -> QPushButton:
        button = QPushButton(key)
        button.setMinimumHeight(height)
        button.setMaximumHeight(height)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.clicked.connect(lambda checked=False, text=key: self._type_key(text))
        return button

    def _type_key(self, key: str) -> None:
        if key == "Shift":
            self._shift = not self._shift
            for button, letter in self._letter_buttons:
                button.setText(letter.upper() if self._shift else letter)
            return
        if key == "Backspace":
            self.entry.backspace()
        elif key == "Clear":
            self.entry.clear()
        elif key == "Space":
            self.entry.insert(" ")
        else:
            self.entry.insert(key.upper() if self._shift and key.isalpha() else key)
        self.entry.setFocus()

    def _on_entry_changed(self, text: str) -> None:
        if self.mode == "number":
            normalized = normalize_numeric_exponent(text)
            if normalized != text:
                # Also normalize an uppercase E entered via a physical keyboard.
                position = self.entry.cursorPosition()
                self.entry.setText(normalized)
                self.entry.setCursorPosition(position)
                return
        self._update_confirmation(text)

    def _update_confirmation(self, text: str) -> None:
        self.confirm.setEnabled(valid_touch_input(text, self.mode))

    def accept(self) -> None:
        if valid_touch_input(self.entry.text(), self.mode):
            super().accept()

    def value(self) -> str:
        text = self.entry.text()
        return normalize_numeric_exponent(text) if self.mode == "number" else text

    @classmethod
    def get_text(
        cls,
        parent=None,
        *,
        value: str = "",
        title: str = "Recording name",
        prompt: str = "Recording name:",
    ) -> tuple[str, bool]:
        dialog = cls(parent, value=value, title=title, prompt=prompt, mode="text")
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        return (dialog.value() if accepted else value), accepted


class TouchNumberLineEdit(QLineEdit):
    """Ordinary editable QLineEdit that opens a touch keypad when tapped."""

    def __init__(self, text: str = "", parent=None, *, label: str = "Enter value") -> None:
        super().__init__(text, parent)
        self.keyboard_label = label
        self._keyboard_open = False
        self._keyboard_dialog: TouchKeyboardDialog | None = None
        self._keyboard_overlay = None

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt API name)
        super().mouseReleaseEvent(event)
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.isEnabled() and not self.isReadOnly()
        ):
            # Postpone exec() until Qt has completed the mouse event. This
            # avoids re-entrancy and accidental double activation on touch.
            QTimer.singleShot(0, self.open_keyboard)

    def open_keyboard(self) -> None:
        if self._keyboard_open or not self.isEnabled() or self.isReadOnly():
            return
        self._keyboard_open = True
        try:
            # A top-level SettingsDialog is the correct transient parent.
            # Parenting a modal window to a QLineEdit can put the keyboard
            # behind the Settings window on some Raspberry Pi compositors.
            dialog = TouchKeyboardDialog(
                self.window(),
                value=self.text(),
                mode="number",
                title=self.keyboard_label,
            )
            self._keyboard_dialog = dialog
            dialog.finished.connect(
                lambda result: self._keyboard_finished(dialog, result)
            )
            # The keypad is now an in-window overlay. It never becomes a
            # separate OS-level modal window that could hide behind Settings.
            self._keyboard_overlay = show_touch_dialog(self.window(), dialog)
        except Exception:
            self._keyboard_dialog = None
            self._keyboard_overlay = None
            self._keyboard_open = False
            raise

    def _keyboard_finished(self, dialog: TouchKeyboardDialog, result: int) -> None:
        try:
            if result == QDialog.DialogCode.Accepted:
                # Preserve all existing signal/validation logic in Settings.
                self.setText(dialog.value())
        finally:
            if self._keyboard_dialog is dialog:
                self._keyboard_dialog = None
                self._keyboard_overlay = None
            self._keyboard_open = False
            dialog.deleteLater()
