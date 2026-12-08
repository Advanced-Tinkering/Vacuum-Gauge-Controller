"""Touch-friendly Qt widgets used by the Gauge Controller UI."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QScroller,
    QComboBox as QtComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from touch_modal_overlay import show_touch_dialog
from touch_selection_geometry import (
    HEADER_HEIGHT, FOOTER_HEIGHT, OPTION_HEIGHT, OPTION_SPACING, GRID_PADDING,
    MIN_COLUMN_WIDTH, OUTER_BOTTOM, OUTER_HORIZONTAL, OUTER_SPACING, OUTER_TOP,
    plan_selection_geometry,
)


class TouchComboBox(QtComboBox):
    """QComboBox with a large touch-friendly selection dialog.

    The normal Qt popup can be severely constrained on a 7-inch Wayland touch
    display. This implementation replaces it with a modal dialog. The dialog
    fits inside its host Settings window, preserves full-sized touch targets,
    and distributes longer lists over columns when space allows. Overflow can
    scroll without overlapping buttons. A selection closes the dialog.
    """

    _OPTION_HEIGHT = OPTION_HEIGHT
    _OPTION_SPACING = OPTION_SPACING

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # Keep the selection dialog alive until Qt reports that it closed.
        self._touch_popup_dialog = None
        self._touch_popup_overlay = None

    def showPopup(self) -> None:  # noqa: N802 - Qt API name
        if not self.isEnabled() or self.count() <= 0:
            return
        if self._touch_popup_dialog is not None:
            if self._touch_popup_overlay is not None:
                self._touch_popup_overlay.raise_()
            self._touch_popup_dialog.raise_()
            return

        parent = self.window()
        dialog = QDialog(parent)
        dialog.setObjectName("touchSelectionDialog")
        dialog.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        dialog.setWindowTitle("Select option")
        # The option picker is embedded into the host rather than creating a
        # native modal window. It cannot fall behind Settings when the
        # user accidentally clicks the blocked settings area.

        outer = QVBoxLayout(dialog)
        outer.setContentsMargins(OUTER_HORIZONTAL, OUTER_TOP,
                                 OUTER_HORIZONTAL, OUTER_BOTTOM)
        outer.setSpacing(OUTER_SPACING)

        # A compact title leaves most of the dialog to the large option rows.
        title = QLabel("Select an option")
        title.setObjectName("touchSelectionTitle")
        title.setFixedHeight(HEADER_HEIGHT)
        outer.addWidget(title)

        options_widget = QWidget(dialog)
        options_widget.setObjectName("touchSelectionOptions")
        options_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        grid = QGridLayout(options_widget)
        grid.setContentsMargins(GRID_PADDING, GRID_PADDING, GRID_PADDING, GRID_PADDING)
        grid.setHorizontalSpacing(self._OPTION_SPACING)
        grid.setVerticalSpacing(self._OPTION_SPACING)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop)

        # Keep Cancel consistently at the bottom-right, below the options.
        # It stays outside any scrolling list and does not move with its items.
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("touchSelectionCancel")
        cancel.setMinimumWidth(116)
        cancel.setFixedHeight(FOOTER_HEIGHT)
        cancel.clicked.connect(dialog.reject)
        footer.addWidget(cancel)
        outer.addLayout(footer)

        screen = parent.screen() or QApplication.primaryScreen()
        screen_width = screen.availableGeometry().width() if screen is not None else parent.width()
        screen_height = screen.availableGeometry().height() if screen is not None else parent.height()
        available_width = max(100, min(parent.width(), screen_width) - 40)
        available_height = max(120, min(parent.height(), screen_height) - 40)
        # Make columns wide enough for the actual labels.  The themed selector
        # uses at least 22 px text; a long gauge profile name must not be
        # silently clipped just to avoid a scrollbar.
        font = self.font()
        scale_owner = parent
        ui_scale = 2.0
        while scale_owner is not None:
            if hasattr(scale_owner, "ui_scale"):
                ui_scale = float(scale_owner.ui_scale)
                break
            scale_owner = scale_owner.parentWidget()
        font.setPixelSize(max(22, int(round(12 * ui_scale))))
        text_metrics = QFontMetrics(font)
        longest = max(text_metrics.horizontalAdvance(self.itemText(i))
                      for i in range(self.count()))
        column_width = max(MIN_COLUMN_WIDTH, min(360, longest + 36))
        geometry = plan_selection_geometry(
            self.count(), available_width, available_height,
            minimum_column_width=column_width,
        )
        rows = geometry.rows
        columns = geometry.columns
        # Explicitly fix the content height: the scroll-area's resizable widget
        # policy must never shrink large buttons to tiny text-height controls.
        options_widget.setFixedHeight(geometry.content_height)
        options_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        item_count = self.count()
        model = self.model()
        root_index = self.rootModelIndex()
        model_column = self.modelColumn()

        for combo_index in range(item_count):
            model_index = model.index(combo_index, model_column, root_index)
            if not model_index.isValid():
                continue

            button = QPushButton(self.itemText(combo_index))
            button.setObjectName("touchSelectionOption")
            button.setFixedHeight(self._OPTION_HEIGHT)
            button.setMinimumWidth(0)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setProperty("current", combo_index == self.currentIndex())
            icon = self.itemIcon(combo_index)
            if not icon.isNull():
                button.setIcon(icon)
                button.setIconSize(QSize(24, 24))

            flags = model.flags(model_index)
            enabled = bool(flags & Qt.ItemFlag.ItemIsEnabled)
            button.setEnabled(enabled)

            def choose(checked=False, index=combo_index) -> None:
                del checked
                if 0 <= index < self.count():
                    self.setCurrentIndex(index)
                    dialog.accept()

            button.clicked.connect(choose)

            # Fill top-to-bottom first, then start the next column. This keeps
            # the visual order close to a conventional dropdown list.
            row = combo_index % rows
            column = combo_index // rows
            grid.addWidget(button, row, column)

        for row in range(rows):
            # Reserve the full touch-target height at layout level as well as
            # on each QPushButton, even before the widget is shown.
            grid.setRowMinimumHeight(row, self._OPTION_HEIGHT)
        for column in range(columns):
            grid.setColumnStretch(column, 1)

        if geometry.scroll_needed:
            # Use a scroll area only when necessary. Fix the viewport height to
            # the actual budget, otherwise QVBoxLayout's stretch factor may
            # enlarge the selector into an empty window on the touch display.
            scroll = QScrollArea(dialog)
            scroll.setObjectName("touchSelectionScroll")
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(options_widget)
            scroll.viewport().setObjectName("touchSelectionViewport")
            scroll.viewport().setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, True)
            QScroller.grabGesture(scroll.viewport(), QScroller.ScrollerGestureType.TouchGesture)
            scroll.setFixedHeight(geometry.viewport_height)
            scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            outer.insertWidget(1, scroll)
        else:
            # Two-option selectors should be compact, not an oversized scroll
            # pane with a large empty area below the last option.
            outer.insertWidget(1, options_widget)

        # The fixed-height option widget and fixed-height footer make the
        # panel follow the number of real choices, not available screen height.
        dialog.resize(geometry.panel_width, geometry.panel_height)
        # No native popup and no nested event loop. A full-size child overlay
        # captures clicks while the selection panel remains above Settings.
        self._touch_popup_dialog = dialog
        dialog.finished.connect(lambda _result: self._touch_popup_closed(dialog))
        self._touch_popup_overlay = show_touch_dialog(parent, dialog)

    def _touch_popup_closed(self, dialog: QDialog) -> None:
        if self._touch_popup_dialog is dialog:
            self._touch_popup_dialog = None
            self._touch_popup_overlay = None
        dialog.deleteLater()


# Keep the familiar name so existing UI code can use the touch-friendly
# implementation without changing the rest of the application.
QComboBox = TouchComboBox
