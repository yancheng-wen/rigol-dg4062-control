"""Two-channel control panel for the RIGOL DG4062."""

from __future__ import annotations

from dataclasses import replace
import math
import sys

from PyQt5 import QtCore, QtWidgets as Qt

from rigol_usb import ChannelState, DG4062, InstrumentError, ParameterError, WAVEFORMS, find_generators


STYLE = """
QWidget { background: #111a26; color: #ecf2fa; font: 14px "Microsoft YaHei UI"; }
QLabel { background: transparent; }
QLabel#title { font-size: 25px; font-weight: bold; }
QLabel#channel { font-size: 20px; font-weight: bold; }
QLabel#detail { color: #a8b9cc; }
QLabel#status { color: #b6c8dc; }
QFrame#panel { background: #172434; border: 1px solid #2e4155; border-radius: 10px; }
QLineEdit, QComboBox { background: #111b28; border: 1px solid #3b536a; border-radius: 5px;
                       padding: 6px 9px; min-height: 20px; }
QLineEdit:focus, QComboBox:focus { border-color: #7bd6c6; }
QLineEdit:disabled, QComboBox:disabled { color: #8194aa; }
QPushButton { background: #24394f; border: 1px solid #3b536a; border-radius: 5px;
              padding: 6px 14px; min-height: 20px; }
QPushButton:hover { background: #324e69; }
QPushButton#apply { background: #7bd6c6; color: #092720; border-color: #7bd6c6; font-weight: bold; }
QPushButton:disabled, QPushButton#apply:disabled { background: #203044; color: #8597ab; border-color: #33465a; }
"""


def text(value, role=""):
    label = Qt.QLabel(value)
    label.setObjectName(role)
    return label


def formatted(value: float | None) -> str:
    return "" if value is None else f"{value:.12g}"


class InstrumentWorker(QtCore.QObject):
    finished = QtCore.pyqtSignal(str, object, str)

    def __init__(self):
        super().__init__()
        self.instrument = None

    @QtCore.pyqtSlot(str, object)
    def run(self, action, value):
        try:
            if action == "scan":
                self.finished.emit(action, find_generators(), "")
            elif action == "connect":
                self.instrument = DG4062.connect(value)
                identity = (self.instrument.model, self.instrument.serial, self.instrument.firmware)
                self.finished.emit(action, (identity, self.instrument.states()), "")
            elif action == "disconnect":
                self.close()
                self.finished.emit(action, None, "")
            elif action == "read":
                self.finished.emit(action, self.instrument.states(), "")
            elif action == "apply":
                channel, changes = value
                state, errors = self.instrument.apply(channel, changes)
                self.finished.emit(action, (channel, state), "，".join(errors))
            elif action == "output":
                channel, enabled = value
                actual = self.instrument.set_output(channel, enabled)
                note = "" if actual == enabled else "仪器读回的输出状态与请求不同"
                self.finished.emit(action, (channel, actual), note)
        except ParameterError as error:
            self.finished.emit("invalid", None, str(error))
        except (InstrumentError, OSError, ValueError) as error:
            self.close()
            self.finished.emit("error", action, str(error))

    def close(self):
        if self.instrument is not None:
            self.instrument.close()
            self.instrument = None


class ChannelPanel(Qt.QFrame):
    apply_requested = QtCore.pyqtSignal(int, object)
    output_requested = QtCore.pyqtSignal(int, bool)
    input_error = QtCore.pyqtSignal(str)

    def __init__(self, channel):
        super().__init__()
        self.channel = channel
        self.state: ChannelState | None = None
        self.dirty = set()
        self.editable = False
        self.setObjectName("panel")
        layout = Qt.QVBoxLayout(self)
        layout.setContentsMargins(18, 15, 18, 17)
        layout.setSpacing(14)

        header = Qt.QHBoxLayout()
        header.addWidget(text(f"CH{channel}", "channel"), 1)
        self.output_state = text("输出 —", "detail")
        header.addWidget(self.output_state)
        layout.addLayout(header)
        self.load = text("设定负载 —", "detail")
        layout.addWidget(self.load)

        fields = Qt.QGridLayout()
        fields.setHorizontalSpacing(11)
        fields.setVerticalSpacing(11)
        fields.setColumnStretch(1, 1)
        self.wave = Qt.QComboBox()
        for code, (name, _) in WAVEFORMS.items():
            self.wave.addItem(name, code)
        self.wave.setCurrentIndex(-1)
        self.wave.activated.connect(lambda _: self.edited("waveform"))
        fields.addWidget(text("波形"), 0, 0)
        fields.addWidget(self.wave, 0, 1, 1, 2)
        self.inputs = {}
        self.unit = text("—", "detail")
        for row, (key, title, unit) in enumerate((
            ("frequency", "频率", text("Hz", "detail")),
            ("amplitude", "幅度", self.unit),
            ("offset", "直流偏置", text("V", "detail")),
        ), start=1):
            field = Qt.QLineEdit()
            field.setAccessibleName(title)
            field.textEdited.connect(lambda _, name=key: self.edited(name))
            fields.addWidget(text(title), row, 0)
            fields.addWidget(field, row, 1)
            fields.addWidget(unit, row, 2)
            self.inputs[key] = field
        layout.addLayout(fields)
        layout.addStretch()

        footer = Qt.QHBoxLayout()
        self.output = Qt.QPushButton("开启输出")
        self.output.clicked.connect(self.change_output)
        footer.addWidget(self.output)
        self.apply = Qt.QPushButton("应用参数")
        self.apply.setObjectName("apply")
        self.apply.clicked.connect(self.submit)
        footer.addWidget(self.apply, 1)
        layout.addLayout(footer)
        self.update_controls()

    def show_state(self, state: ChannelState | None, discard=False):
        if self.state and state and self.state.amplitude_unit != state.amplitude_unit:
            self.dirty.discard("amplitude")
        self.state = state
        if discard or state is None:
            self.dirty.clear()
        if state is None:
            self.wave.setCurrentIndex(-1)
            self.load.setText("设定负载 —")
            self.output_state.setText("输出 —")
            self.unit.setText("—")
            for widget in self.inputs.values():
                widget.clear()
        else:
            if "waveform" not in self.dirty:
                index = self.wave.findData(state.waveform)
                if index < 0:
                    self.wave.addItem(state.waveform, state.waveform)
                    index = self.wave.count() - 1
                self.wave.setCurrentIndex(index)
            self.load.setText("设定负载  高阻" if state.load.upper().startswith("INF") else f"设定负载  {state.load} Ω")
            self.output_state.setText("输出已开启" if state.output else "输出已关闭")
            self.unit.setText({"VPP": "Vpp", "VRMS": "Vrms", "DBM": "dBm"}.get(state.amplitude_unit, "—"))
            for key, widget in self.inputs.items():
                if key not in self.dirty:
                    widget.setText(formatted(getattr(state, key)))
        self.update_controls()

    def update_controls(self):
        enabled = self.editable and self.state is not None
        wave = self.wave.currentData()
        self.wave.setEnabled(enabled)
        self.inputs["frequency"].setEnabled(enabled and wave not in ("DC", "NOIS"))
        self.inputs["amplitude"].setEnabled(enabled and wave != "DC" and bool(self.state.amplitude_unit))
        self.inputs["offset"].setEnabled(enabled)
        self.apply.setEnabled(enabled and bool(self.dirty))
        output_on = self.state is not None and self.state.output
        self.output.setText("关闭输出" if output_on else "开启输出")
        self.output.setEnabled(enabled and (output_on or not self.dirty))
        self.output.setToolTip("先应用待写入的参数，再开启输出" if self.dirty and not output_on else "")

    def edited(self, field):
        self.dirty.add(field)
        wave = self.wave.currentData()
        if wave in ("DC", "NOIS"):
            self.dirty.discard("frequency")
        if wave == "DC":
            self.dirty.discard("amplitude")
        self.update_controls()

    def submit(self):
        changes = {}
        if "waveform" in self.dirty:
            changes["waveform"] = self.wave.currentData()
        for key, field in self.inputs.items():
            if key not in self.dirty:
                continue
            try:
                value = float(field.text().strip())
                if (not math.isfinite(value) or
                        (key == "frequency" and not 0 < value <= 60e6) or
                        (key == "amplitude" and self.state.amplitude_unit != "DBM" and value <= 0)):
                    raise ValueError
            except ValueError:
                label = field.accessibleName()
                self.input_error.emit(f"CH{self.channel} {label}无效，请检查数值和单位")
                field.setFocus()
                return
            changes[key] = field.text().strip()
        if "amplitude" in changes:
            changes["amplitude_unit"] = self.state.amplitude_unit
        if changes:
            self.apply_requested.emit(self.channel, changes)

    def change_output(self):
        if self.state is not None:
            self.output_requested.emit(self.channel, not self.state.output)


class GeneratorWindow(Qt.QMainWindow):
    request = QtCore.pyqtSignal(str, object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("DG4062 信号发生器")
        self.resize(880, 480)
        self.setMinimumSize(730, 410)
        self.setStyleSheet(STYLE)
        self.busy = False
        self.online = False
        self.closing = False

        central = Qt.QWidget()
        self.setCentralWidget(central)
        root = Qt.QVBoxLayout(central)
        root.setContentsMargins(20, 17, 20, 15)
        root.setSpacing(14)
        title = Qt.QHBoxLayout()
        title.addWidget(text("DG4062 信号发生器", "title"), 1)
        self.identity = text("USB 未连接", "detail")
        title.addWidget(self.identity)
        root.addLayout(title)

        connection = Qt.QHBoxLayout()
        self.resources = Qt.QComboBox()
        self.resources.setSizeAdjustPolicy(Qt.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.resources.setMinimumContentsLength(22)
        connection.addWidget(self.resources, 1)
        self.scan = Qt.QPushButton("查找 USB")
        self.scan.clicked.connect(lambda: self.send("scan", None, "正在查找 DG4062…"))
        connection.addWidget(self.scan)
        self.connect_button = Qt.QPushButton("连接")
        self.connect_button.clicked.connect(self.connect_or_disconnect)
        connection.addWidget(self.connect_button)
        self.refresh = Qt.QPushButton("读取实机")
        self.refresh.clicked.connect(lambda: self.send("read", None, "正在读取两路设置…"))
        connection.addWidget(self.refresh)
        root.addLayout(connection)

        panels = Qt.QHBoxLayout()
        panels.setSpacing(14)
        self.channels = {}
        for index in (1, 2):
            panel = ChannelPanel(index)
            panel.apply_requested.connect(self.apply)
            panel.output_requested.connect(self.output)
            panel.input_error.connect(lambda message: self.status.setText(message))
            panels.addWidget(panel, 1)
            self.channels[index] = panel
        root.addLayout(panels, 1)
        self.status = text("等待查找 USB 设备", "status")
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        self.thread = QtCore.QThread(self)
        self.worker = InstrumentWorker()
        self.worker.moveToThread(self.thread)
        self.thread.finished.connect(self.worker.deleteLater)
        self.request.connect(self.worker.run)
        self.worker.finished.connect(self.complete)
        self.thread.finished.connect(self.close)
        self.thread.start()
        self.update_controls()
        QtCore.QTimer.singleShot(150, lambda: self.send("scan", None, "正在查找 DG4062…"))

    def update_controls(self):
        self.resources.setEnabled(not self.online and not self.busy)
        self.scan.setEnabled(not self.online and not self.busy)
        self.connect_button.setEnabled(not self.busy and (self.online or self.resources.count() > 0))
        self.connect_button.setText("断开" if self.online else "连接")
        self.refresh.setEnabled(self.online and not self.busy)
        for panel in self.channels.values():
            panel.editable = self.online and not self.busy
            panel.update_controls()

    def send(self, action, value, message):
        if self.busy or self.closing:
            return
        self.busy = True
        self.status.setText(message)
        self.update_controls()
        self.request.emit(action, value)

    def connect_or_disconnect(self):
        if self.online:
            self.send("disconnect", None, "正在断开 USB 会话…")
        elif self.resources.currentText():
            self.send("connect", self.resources.currentText(), "正在读取设备身份和参数…")

    def apply(self, channel, changes):
        self.send("apply", (channel, changes), f"正在写入并读回 CH{channel} 的参数…")

    def output(self, channel, enabled):
        self.send("output", (channel, enabled), f"正在{'开启' if enabled else '关闭'} CH{channel} 输出…")

    def complete(self, action, value, message):
        self.busy = False
        if self.closing:
            if action == "disconnect":
                self.thread.quit()
            return
        if action == "scan":
            self.resources.clear()
            self.resources.addItems(value)
            if len(value) == 1:
                self.connect_or_disconnect()
                return
            message = "请选择要连接的 USB 仪器" if value else "未找到 DG4062。请确认 USB 已连接且仪器的 USB Dev 设为 PC。"
        elif action in ("connect", "read"):
            if action == "connect":
                (model, serial, firmware), value = value
                self.online = True
                self.identity.setText(f"USB 已连接 · {model}")
                self.identity.setToolTip(f"序列号 {serial} · 固件 {firmware}")
            for index, state in value.items():
                self.channels[index].show_state(state)
            message = "已读回两路参数和输出状态"
        elif action == "apply":
            index, state = value
            self.channels[index].show_state(state, discard=True)
            message = f"CH{index} 已读回实机。{message}" if message else f"CH{index} 参数已写入并读回确认"
        elif action == "output":
            index, actual = value
            panel = self.channels[index]
            panel.show_state(replace(panel.state, output=actual))
            message = f"CH{index} 输出{'开启' if actual else '关闭'}，实机已确认" if not message else message
        elif action in ("error", "disconnect"):
            self.online = False
            self.identity.setText("USB 未连接")
            self.identity.setToolTip("")
            for panel in self.channels.values():
                panel.show_state(None)
            if action == "disconnect":
                message = "USB 已断开"
            elif value == "scan":
                self.resources.clear()
            elif value in ("apply", "output"):
                message += "。请重新连接并读回实机状态。"
        self.status.setText(message)
        self.update_controls()

    def closeEvent(self, event):
        if not self.thread.isRunning():
            super().closeEvent(event)
            return
        if not self.closing:
            self.closing = True
            self.setEnabled(False)
            self.request.emit("disconnect", None)
        event.ignore()


def main():
    application = Qt.QApplication(sys.argv)
    window = GeneratorWindow()
    window.show()
    sys.exit(application.exec_())


if __name__ == "__main__":
    main()
