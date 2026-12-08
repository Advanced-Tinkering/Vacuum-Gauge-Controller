"""Window-manager-independent foreground layer for on-screen touch dialogs.

A native modal dialog can be moved behind Settings by some X11/Wayland window
managers, leaving the parent blocked but the chooser inaccessible.  An embedded
modal layer is a regular child of the Settings window, so native window stacking
cannot move the chooser behind that window.  The full-size backdrop intercepts
all mouse and touch input until the child dialog is accepted or cancelled.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QDialog, QGraphicsDropShadowEffect, QWidget


class TouchModalOverlay(QWidget):
    """Show a ``QDialog`` *inside* its parent top-level window.

    The dialog retains ``accept()``, ``reject()`` and the ``finished`` signal,
    but is no longer a separate operating-system window.  This specifically
    eliminates the hidden-modal-window problem reported with Settings.
    """

    def __init__(self, parent: QWidget, dialog: QDialog) -> None:
        super().__init__(parent)
        self.setObjectName("touchModalOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            "QWidget#touchModalOverlay { background-color: rgba(0, 0, 0, 96); }"
        )
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._host = parent
        self._dialog = dialog
        self._preferred_size = dialog.size()
        self.setGeometry(parent.rect())

        # An embedded widget cannot be hidden behind its host.  The overlay
        # deliberately handles mouse/touch hits outside the dialog as no-ops:
        # the user must select an option or press the visible Cancel button.
        dialog.setParent(self, Qt.WindowType.Widget)
        dialog.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # A subtle shadow and an explicit themed border make the embedded
        # selector look like a contained floating panel, not a cut-off page.
        shadow = QGraphicsDropShadowEffect(dialog)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 3)
        shadow.setColor(QColor(0, 0, 0, 112))
        dialog.setGraphicsEffect(shadow)
        dialog.setModal(False)
        dialog.setWindowModality(Qt.WindowModality.NonModal)
        parent.installEventFilter(self)
        dialog.finished.connect(self._on_finished)
        self._place_dialog()
        self.show()
        self.raise_()
        dialog.show()
        dialog.raise_()
        if dialog.focusWidget() is not None:
            dialog.focusWidget().setFocus()
        else:
            dialog.setFocus()

    def _visible_host_rect(self) -> QRect:
        """Fit within the visible screen area, even on a small Pi display."""
        region = self.rect()
        screen = self._host.screen() or QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            mapped = QRect(self._host.mapFromGlobal(available.topLeft()), available.size())
            visible = region.intersected(mapped)
            if visible.isValid() and visible.width() >= 180 and visible.height() >= 180:
                region = visible
        return region

    def _place_dialog(self) -> None:
        if self._dialog is None:
            return
        area = self._visible_host_rect()
        width = min(self._preferred_size.width(), max(120, area.width() - 24))
        height = min(self._preferred_size.height(), max(120, area.height() - 24))
        self._dialog.resize(width, height)
        self._dialog.move(
            area.left() + (area.width() - width) // 2,
            area.top() + (area.height() - height) // 2,
        )

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._host and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._host.rect())
            self._place_dialog()
            self.raise_()
        return False

    def mousePressEvent(self, event) -> None:  # noqa: N802
        # Never let a click on the dimmed backdrop reach Settings.
        event.accept()
        if self._dialog is not None:
            self._dialog.raise_()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        # QWidget's default handler ignores release events, potentially
        # propagating them into the otherwise blocked Settings window.
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        event.accept()

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self._dialog is not None:
            self._dialog.reject()
            event.accept()
        else:
            super().keyPressEvent(event)

    def _on_finished(self, _result: int) -> None:
        self._host.removeEventFilter(self)
        self._dialog = None
        self.hide()
        self.deleteLater()


def show_touch_dialog(parent: QWidget, dialog: QDialog) -> TouchModalOverlay:
    """Keep a touch picker in front of ``parent`` without an OS popup."""
    return TouchModalOverlay(parent, dialog)
