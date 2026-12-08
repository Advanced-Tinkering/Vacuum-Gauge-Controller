"""Explicit Edwards controls, served by the existing serialized RS485 worker."""
from __future__ import annotations
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QTabWidget,
    QWidget, QLabel, QPushButton, QSpinBox, QFormLayout, QGroupBox,
    QTextEdit, QMessageBox, QScrollArea)
from edwards_protocol import PROTOCOL, flags, SERVICE, FAULTS, WARNINGS, status_text
from touch_widgets import QComboBox

DETAILS = {"S801": "Pump / firmware / nominal frequency", "S800": "Node address",
    "S804": "Normal speed threshold (%)", "S805": "Stored standby setpoint (%)",
    "S806": "Auto-run on power-up", "S825": "Service indication mode",
    "V808": "Pump / controller temperature (°C)", "V809": "DC link (V) / current (A) / power (W)",
    "V810": "Pump run hours", "V811": "Start/stop cycles", "V813": "Controller hours / hours remaining",
    "V814": "Tip seal: hours since / remaining", "V815": "Bearings: hours since / remaining",
    "V826": "Service flags", "V816": "Most recent fault", "V817": "Second most recent fault",
    "V818": "Third most recent fault", "V819": "Fourth most recent fault",
    "S820": "Interface software", "S822": "Motor bootloader", "S823": "Interface bootloader",
    "S835": "Serial numbers / pump build"}


class EdwardsControlDialog(QDialog):
    def __init__(self, window, parent=None):
        super().__init__(parent if parent is not None else window)
        self.window = window
        self.state = window.channels[1]
        self.driver = window.edwards_port
        self.address = self.state.rs485_address
        self.cancel = window._rs485_scan_cancel
        self.pending = None
        self.command = None
        self.read_queue = list(DETAILS)
        self.values = {}
        self.setting_widgets = {}
        self.action_buttons = []
        self.setWindowTitle("Edwards pump control")
        self.resize(850, 700)
        root = QVBoxLayout(self)
        mode = "single pump" if self.address == 0 else f"node {self.address}"
        title = QLabel(f"Channel 2 · {self.state.rs485_device_name} · {mode}" +
                       (" · SIMULATION" if self.driver.simulation else ""))
        root.addWidget(title)
        self.tabs = QTabWidget();root.addWidget(self.tabs, 1)
        controls = QWidget();layout = QVBoxLayout(controls);row = QHBoxLayout()
        for label, obj, value in [("Start", "C802", 1), ("Stop", "C802", 0),
                                   ("Full speed", "C803", 0), ("Standby", "C803", 1)]:
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, o=obj, v=value: self.send(o, v))
            row.addWidget(button);self.action_buttons.append(button)
        layout.addLayout(row);form = QFormLayout()
        self.standby = QSpinBox();self.standby.setRange(66, 100);self.standby.setSuffix(" %")
        self.persistence = QComboBox()
        self.persistence.addItem("Temporary (until power cycle)", "C805")
        self.persistence.addItem("Store in pump", "S805")
        self.add_setting(form, "Standby setpoint", self.standby, "S805",
                         lambda: self.send(self.persistence.currentData(), self.standby.value()))
        form.addRow("Storage", self.persistence)
        self.normal = QSpinBox();self.normal.setRange(50, 100);self.normal.setSuffix(" %")
        self.add_setting(form, "Normal-speed signal threshold", self.normal, "S804",
                         lambda: self.send("S804", self.normal.value()))
        self.autorun = QComboBox();self.autorun.addItem("Disabled", 0);self.autorun.addItem("Enabled", 1)
        self.add_setting(form, "Auto-run after power-up", self.autorun, "S806",
                         lambda: self.send("S806", self.autorun.currentData(),
                             "Enabling auto-run allows the pump to start when power is applied." if self.autorun.currentData() else None))
        layout.addLayout(form)
        note = QLabel("Setpoint changes do not start the pump or select standby automatically. "
                      "Use Standby to select the standby target. The normal-speed threshold controls a status signal, not motor speed. "
                      "The documented standby range is 66–100% of nominal frequency.")
        note.setWordWrap(True);layout.addWidget(note);layout.addStretch()
        self.tabs.addTab(self.scroll(controls), "Operation")
        info = QWidget();info_layout = QVBoxLayout(info)
        status_group = QGroupBox("Live pump status")
        status_layout = QVBoxLayout(status_group)
        self.live_status = QLabel()
        self.live_status.setWordWrap(True)
        status_layout.addWidget(self.live_status)
        info_layout.addWidget(status_group)
        info_layout.addWidget(QLabel("Queried values are snapshots. Use Refresh to read them again."))
        self.details = QTextEdit();self.details.setReadOnly(True);info_layout.addWidget(self.details)
        refresh = QPushButton("Refresh pump information and settings")
        refresh.clicked.connect(self.refresh);info_layout.addWidget(refresh)
        self.tabs.addTab(info, "Readings / service history")
        maintenance = QWidget();ml = QVBoxLayout(maintenance);mf = QFormLayout()
        self.service_mode = QComboBox()
        for label, value in [("Service LED", 0), ("Service LED + FAIL line", 1),
                             ("No service indication", 2), ("FAIL line", 3)]:
            self.service_mode.addItem(label, value)
        self.add_setting(mf, "Service indication", self.service_mode, "S825",
                         lambda: self.send("S825", self.service_mode.currentData()))
        self.node = QSpinBox();self.node.setRange(0, 98)
        self.add_setting(mf, "Pump node (0: single pump)", self.node, "S800",
                         lambda: self.send("S800", self.node.value(),
                             "Change this pump's address? Assign a unique node using a point-to-point connection before connecting a multi-drop bus. The controller will reconnect at the new address."))
        ml.addLayout(mf)
        for label, obj, warning in [
            ("Reset tip seal service indicator", "C814", "Reset the tip seal service counters only after completing the corresponding service."),
            ("Reset bearing service indicator", "C815", "Reset the bearing service counters only after completing the corresponding service."),
            ("Restore pump factory settings", "C821", "Reset all pump configuration options to factory settings? This can also reset the node address. The controller will try the single-pump address 0.")]:
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, o=obj, text=warning: self.send(o, 1, text))
            self.action_buttons.append(button);ml.addWidget(button)
        note = QLabel("Service counters and options depend on pump and firmware. Unsupported requests are reported without changing other settings.")
        note.setWordWrap(True);ml.addWidget(note);ml.addStretch()
        self.tabs.addTab(self.scroll(maintenance), "Maintenance / interface")
        self.result = QLabel("Reading pump settings…");self.result.setWordWrap(True);root.addWidget(self.result)
        close = QPushButton("Close");close.clicked.connect(self.reject);root.addWidget(close)
        self.timer = QTimer(self);self.timer.timeout.connect(self.tick);self.timer.start(100)
        self.tick()

    @staticmethod
    def scroll(widget):
        area = QScrollArea();area.setWidgetResizable(True);area.setWidget(widget);return area

    def add_setting(self, form, label, widget, query, callback):
        row = QWidget();layout = QHBoxLayout(row);layout.setContentsMargins(0,0,0,0)
        layout.addWidget(widget);button = QPushButton("Apply to pump");button.clicked.connect(callback);layout.addWidget(button)
        widget.setEnabled(False);button.setEnabled(False)
        if isinstance(widget, QSpinBox):widget.setSpecialValueText("Not read")
        self.setting_widgets[query] = (widget, button);form.addRow(label, row)

    def connected(self):
        return (not self.cancel.is_set() and self.state.rs485_connected
                and self.state.rs485_protocol == PROTOCOL and self.state.rs485_address == self.address)

    def send(self, obj, value, confirmation=None):
        if self.command is not None or not self.connected():
            self.result.setText("No command sent: pump disconnected or another command is pending.")
            return
        if confirmation and QMessageBox.question(self, "Edwards pump", confirmation,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return
        self.read_queue.clear()
        cancel, address = self.cancel, self.address
        def command():
            if cancel.is_set():raise RuntimeError("Connection changed before command was sent")
            return self.driver.write(address, obj, value)
        self.command = (obj, value, self.window.rs485_worker.submit(command))
        self.result.setText(f"Sending {obj} {value}…");self.update_buttons()

    def refresh(self):
        if self.command is None and self.connected():self.read_queue = list(DETAILS)

    def update_buttons(self):
        enabled = self.connected() and self.command is None
        for button in self.action_buttons:button.setEnabled(enabled)
        for query, (widget, button) in self.setting_widgets.items():
            known = query in self.values and not isinstance(self.values[query], str)
            widget.setEnabled(enabled and known);button.setEnabled(enabled and known)

    def tick(self):
        if self.connected():
            fresh = all(self.state.rs485_value_fresh(p) for p in (829, 830, 828, 827))
            self.live_status.setText(status_text(self.state.pump_values, fresh=fresh))
        else:
            self.live_status.setText("Pump disconnected. No commands will be sent.")
        if self.pending is not None and self.pending[1].done():
            obj, future = self.pending;self.pending = None
            try:
                data = future.result();self.values[obj] = data
                if obj in self.setting_widgets:
                    widget, _ = self.setting_widgets[obj]
                    if isinstance(widget, QSpinBox):
                        widget.setSpecialValueText("");widget.setValue(data[0])
                    else:widget.setCurrentIndex(widget.findData(data[0]))
            except Exception as exc:self.values[obj] = "Unavailable: " + str(exc)
            self.render_details()
        if self.command is not None and self.command[2].done():
            obj, value, future = self.command;self.command = None
            try:
                result = future.result()
                self.result.setText(result + ". Check the live status / refreshed setting for the resulting pump state.")
                self.window.record_edwards_command(obj, value, result)
                if obj in {"S800", "C821"}:
                    self.state.rs485_manual_address = value if obj == "S800" else 0
                    self.state.rs485_address_mode = "manual"
                    self.window.request_rs485_scan(force=True, address_mode="manual", manual_address=self.state.rs485_manual_address)
                    self.window.save_settings()
                    self.result.setText("Command acknowledged. Reconnecting at the new address; close and reopen this dialog after connection.")
                else:
                    self.read_queue = [obj] if obj.startswith("S") else []
                    if obj == "C805":
                        self.standby.setValue(value)
                        self.result.setText(f"Temporary standby target {value}% acknowledged. The stored setpoint is unchanged; check live frequency after selecting Standby.")
                    if obj in {"C814", "C815"}:self.read_queue = ["V" + obj[1:], "V826"]
            except Exception as exc:
                self.window.record_edwards_command(obj, value, str(exc));self.result.setText(str(exc))
            if self.connected():
                self.read_queue.extend(q for q in DETAILS if q not in self.values and q not in self.read_queue)
        if self.pending is None and self.command is None and self.read_queue and self.connected():
            obj = self.read_queue.pop(0)
            cancel, address = self.cancel, self.address
            def read(obj=obj):
                if cancel.is_set():raise RuntimeError("Connection changed")
                return self.driver.query(address, obj)
            self.pending = (obj, self.window.rs485_worker.submit(read))
        if not self.read_queue and self.pending is None and self.command is None and self.result.text() == "Reading pump settings…":
            self.result.setText("Pump information read. Individual unavailable values are listed in the information tab.")
        self.update_buttons()

    def render_details(self):
        lines = []
        for obj, label in DETAILS.items():
            data = self.values.get(obj, "Waiting…")
            if isinstance(data, list):
                if obj == "V809":data = [v / 10 for v in data]
                if obj == "V826":data = [f"{data[0]:04X}", ", ".join(flags(data[0], SERVICE)) or "Not due"]
                if obj in {"V816", "V817", "V818", "V819"}:
                    data = [f"Controller hours: {data[0]}", "Registers: " + ";".join(f"{v:04X}" for v in data[1:]),
                            "Warnings: " + (", ".join(flags(data[3], WARNINGS)) or "None"),
                            "Faults: " + (", ".join(flags(data[4], FAULTS)) or "None")]
                data = " / ".join("Not used" if v is None else str(v) for v in data)
            lines.append(f"{label}: {data}")
        self.details.setPlainText("\n\n".join(lines))

    def reject(self):
        if self.command is not None:
            self.result.setText("Waiting for the pending command response before closing…");return
        self.timer.stop();self.read_queue.clear()
        if self.pending is not None:self.pending[1].cancel()
        super().reject()

    def closeEvent(self, event):
        if self.command is not None:event.ignore();return
        self.reject();event.accept()
