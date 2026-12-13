"""USB VISA transport and SCPI controls for the RIGOL DG4062."""

from __future__ import annotations

import ctypes as C
from dataclasses import dataclass
import math
import os
from pathlib import Path
import subprocess


USB_VID, USB_PID = 0x1AB1, 0x0641
RESOURCE_NOT_FOUND = 0xBFFF0011
TIMEOUT_ATTRIBUTE = 0x3FFF001A
SUCCESS_MAX_COUNT = 0x3FFF0006
WINDOWS = Path(os.environ.get("SystemRoot", r"C:\Windows"))
SESSION = C.c_uint32
U32_POINTER = C.POINTER(C.c_uint32)

WAVEFORMS = {
    "SIN": ("正弦波", "SINUSOID"),
    "SQU": ("方波", "SQUARE"),
    "RAMP": ("斜波", "RAMP"),
    "PULS": ("脉冲", "PULSE"),
    "NOIS": ("噪声", "NOISE"),
    "DC": ("直流", "DC"),
}
PARAMETERS = {"waveform": "FUNC", "frequency": "FREQ", "amplitude": "VOLT", "offset": "VOLT:OFFS"}


class InstrumentError(Exception):
    pass


class ParameterError(InstrumentError):
    pass


def usb_driver_missing() -> bool:
    try:
        result = subprocess.run(
            [str(WINDOWS / "System32" / "pnputil.exe"), "/enum-devices", "/connected",
             "/deviceid", r"USB\VID_1AB1&PID_0641", "/problem", "28"],
            capture_output=True, timeout=4, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return b"VID_1AB1&PID_0641" in result.stdout.upper()
    except (OSError, subprocess.SubprocessError):
        return False


def compatible_resource(address: str) -> bool:
    fields = address.upper().split("::")
    if len(fields) not in (5, 6) or not fields[0].startswith("USB") or fields[-1] != "INSTR":
        return False
    try:
        return tuple(int(value, 16 if value.startswith("0X") else 10)
                     for value in fields[1:3]) == (USB_VID, USB_PID)
    except ValueError:
        return False


class VisaManager:
    def __init__(self):
        filename = "visa64.dll" if C.sizeof(C.c_void_p) == 8 else "visa32.dll"
        try:
            self.lib = C.WinDLL(str(WINDOWS / "System32" / filename))
        except OSError as error:
            if usb_driver_missing():
                raise InstrumentError("Windows 已检测到 DG4062，但缺少 USB 仪器驱动（代码 28）。请安装 NI-VISA。") from error
            raise InstrumentError(f"无法加载 {filename}。请安装与此程序位数匹配的 NI-VISA。") from error
        lib = self.lib
        signatures = {
            "viOpenDefaultRM": (U32_POINTER,),
            "viFindRsrc": (SESSION, C.c_char_p, U32_POINTER, U32_POINTER, C.c_void_p),
            "viFindNext": (SESSION, C.c_void_p),
            "viOpen": (SESSION, C.c_char_p, C.c_uint32, C.c_uint32, U32_POINTER),
            "viClose": (SESSION,),
            "viSetAttribute": (SESSION, C.c_uint32, C.c_size_t),
            "viRead": (SESSION, C.c_void_p, C.c_uint32, U32_POINTER),
            "viWrite": (SESSION, C.c_char_p, C.c_uint32, U32_POINTER),
        }
        for name, arguments in signatures.items():
            function = getattr(lib, name)
            function.argtypes = arguments
            function.restype = C.c_int32
        session = SESSION()
        self.check(lib.viOpenDefaultRM(C.byref(session)), "打开 VISA 资源管理器")
        self.session = session

    @staticmethod
    def check(status: int, action: str):
        if status < 0:
            raise InstrumentError(f"{action}失败（VISA 0x{status & 0xffffffff:08X}）")

    def close(self):
        self.lib.viClose(self.session)

    def resources(self) -> list[str]:
        found = SESSION()
        count = C.c_uint32()
        name = C.create_string_buffer(256)
        status = self.lib.viFindRsrc(self.session, b"USB?*::INSTR", C.byref(found), C.byref(count), name)
        if status & 0xffffffff == RESOURCE_NOT_FOUND:
            return []
        self.check(status, "查找 USB 仪器")
        try:
            result = []
            for index in range(count.value):
                if index:
                    self.check(self.lib.viFindNext(found, name), "读取 USB 资源")
                address = name.value.decode("ascii")
                if compatible_resource(address):
                    result.append(address)
            return result
        finally:
            self.lib.viClose(found)


def find_generators() -> list[str]:
    manager = VisaManager()
    try:
        resources = manager.resources()
    finally:
        manager.close()
    if not resources and usb_driver_missing():
        raise InstrumentError("Windows 已检测到 DG4062，但缺少 USB 仪器驱动（代码 28）。请安装或修复 NI-VISA。")
    return resources


class UsbSession:
    def __init__(self, address: str):
        if not compatible_resource(address):
            raise InstrumentError("所选 USB 资源与 DG4062 不匹配")
        self.manager = VisaManager()
        self.session = SESSION()
        self.lib = self.manager.lib
        try:
            status = self.lib.viOpen(self.manager.session, address.encode("ascii"), 0, 2000, C.byref(self.session))
            self.manager.check(status, "打开信号发生器")
            self.manager.check(self.lib.viSetAttribute(self.session, TIMEOUT_ATTRIBUTE, 2200), "设置通信超时")
        except Exception:
            self.close()
            raise

    def close(self):
        if self.session.value:
            self.lib.viClose(self.session)
        self.manager.close()

    def write(self, command: str):
        data = command.encode("ascii") + b"\n"
        written = C.c_uint32()
        self.manager.check(self.lib.viWrite(self.session, data, len(data), C.byref(written)), "发送命令")
        if written.value != len(data):
            raise InstrumentError("命令发送不完整")

    def query(self, command: str) -> str:
        self.write(command)
        buffer = C.create_string_buffer(4096)
        length = C.c_uint32()
        status = self.lib.viRead(self.session, buffer, len(buffer), C.byref(length))
        self.manager.check(status, f"读取 {command}")
        if status == SUCCESS_MAX_COUNT or length.value == 0:
            raise InstrumentError(f"{command} 响应长度异常")
        return buffer.raw[:length.value].decode("ascii", errors="replace").strip().strip('"')


def waveform_code(value: str) -> str:
    value = value.upper()
    return next((code for code, (_, full) in WAVEFORMS.items() if value in (code, full)), value)


def number(value: str | float, label: str) -> float:
    try:
        result = float(value)
        if math.isfinite(result):
            return result
    except (TypeError, ValueError):
        pass
    raise InstrumentError(f"{label}需要有效数字")


@dataclass(frozen=True)
class ChannelState:
    waveform: str
    frequency: float | None
    amplitude: float | None
    amplitude_unit: str
    offset: float
    load: str
    output: bool


class DG4062:
    def __init__(self, session: UsbSession):
        self.session = session
        identity = session.query("*IDN?").split(",")
        if len(identity) < 4 or "RIGOL" not in identity[0].upper() or identity[1].strip().upper() != "DG4062":
            raise InstrumentError("USB 设备未返回 RIGOL DG4062 的身份")
        self.model, self.serial, self.firmware = (part.strip() for part in identity[1:4])

    @classmethod
    def connect(cls, address: str):
        session = UsbSession(address)
        try:
            return cls(session)
        except Exception:
            session.close()
            raise

    def close(self):
        self.session.close()

    def channel(self, index: int) -> ChannelState:
        if index not in (1, 2):
            raise InstrumentError("DG4062 的通道为 CH1 或 CH2")
        q = self.session.query
        prefix = f":SOUR{index}:"
        wave = waveform_code(q(prefix + "FUNC?"))
        frequency = None if wave in ("DC", "NOIS") else number(q(prefix + "FREQ?"), "频率")
        amplitude = None if wave == "DC" else number(q(prefix + "VOLT?"), "幅度")
        unit = q(prefix + "VOLT:UNIT?").upper()
        offset = number(q(prefix + "VOLT:OFFS?"), "偏置")
        load = q(f":OUTP{index}:LOAD?")
        output = q(f":OUTP{index}?").upper()
        if output not in ("ON", "OFF", "1", "0"):
            raise InstrumentError(f"CH{index} 返回了未知输出状态 {output}")
        return ChannelState(wave, frequency, amplitude, unit, offset, load, output in ("ON", "1"))

    def states(self) -> dict[int, ChannelState]:
        return {index: self.channel(index) for index in (1, 2)}

    def set_dc_offset(self, index: int, target: float) -> None:
        prefix = f":SOUR{index}:VOLT:"
        high = number(self.session.query(prefix + "HIGH?"), "高电平")
        low = number(self.session.query(prefix + "LOW?"), "低电平")
        shift = target - (high + low) / 2
        # Direct VOLT:OFFS writes are ignored in DC mode on this firmware.
        # Shift both limits in order so neither crosses the other mid-update.
        levels = (("HIGH", high + shift), ("LOW", low + shift))
        for name, value in levels if shift >= 0 else reversed(levels):
            self.session.write(f"{prefix}{name} {value:.12g}")
            self.session.query("*OPC?")

    def apply(self, index: int, changes: dict[str, str]) -> tuple[ChannelState, list[str]]:
        current = self.channel(index)
        wave = changes.get("waveform", current.waveform)
        if "waveform" in changes and wave not in WAVEFORMS:
            raise ParameterError("请选择可设置的波形")
        amplitude_unit = changes.get("amplitude_unit", current.amplitude_unit)
        if "amplitude" in changes and (
            amplitude_unit not in ("VPP", "VRMS", "DBM") or amplitude_unit != current.amplitude_unit
        ):
            raise ParameterError("幅度单位已变化，请读取实机后重新输入")
        labels = {"waveform": "波形", "frequency": "频率", "amplitude": "幅度", "offset": "偏置"}
        targets = {}
        for field in PARAMETERS:
            if field not in changes:
                continue
            if field == "waveform":
                targets[field] = wave
                continue
            try:
                target = number(changes[field], labels[field])
            except InstrumentError as error:
                raise ParameterError(str(error)) from error
            if field == "frequency" and (wave in ("DC", "NOIS") or not 0 < target <= 60e6):
                raise ParameterError("频率需要在当前波形允许的范围内")
            if field == "amplitude" and (wave == "DC" or (amplitude_unit != "DBM" and target <= 0)):
                raise ParameterError("幅度需要在当前波形和幅度单位允许的范围内")
            targets[field] = target

        for field, target in targets.items():
            if field == "offset" and wave == "DC":
                self.set_dc_offset(index, target)
                continue
            value = target if isinstance(target, str) else f"{target:.12g}"
            if field == "amplitude":
                # DG4062 firmware requires the unit to be attached to the number.
                value = f"{value}{amplitude_unit}"
            self.session.write(f":SOUR{index}:{PARAMETERS[field]} {value}")
            self.session.query("*OPC?")
            if field == "waveform":
                observed = waveform_code(self.session.query(f":SOUR{index}:FUNC?"))
                if observed != wave:
                    return self.channel(index), [f"波形读回 {observed}，输入 {wave}"]

        actual = self.channel(index)
        errors = []
        for field, target in targets.items():
            observed = getattr(actual, field)
            matches = (observed == target if isinstance(target, str) else
                       observed is not None and math.isclose(target, observed, rel_tol=0.001, abs_tol=1e-9))
            if field == "amplitude" and actual.amplitude_unit != amplitude_unit:
                errors.append(f"幅度读回 {observed} {actual.amplitude_unit}，输入 {target} {amplitude_unit}")
                continue
            if not matches:
                errors.append(f"{labels[field]}读回 {observed}，输入 {target}")
        return actual, errors

    def set_output(self, index: int, enabled: bool) -> bool:
        if index not in (1, 2):
            raise InstrumentError("DG4062 的通道为 CH1 或 CH2")
        self.session.write(f":OUTP{index} {'ON' if enabled else 'OFF'}")
        self.session.query("*OPC?")
        actual = self.session.query(f":OUTP{index}?").upper()
        if actual not in ("ON", "OFF", "1", "0"):
            raise InstrumentError(f"CH{index} 返回了未知输出状态 {actual}")
        return actual in ("ON", "1")


def connect_generator(resource: str | None = None) -> DG4062:
    """Open the specified USB VISA resource, or auto-select the sole DG4062."""
    if resource is None:
        resources = find_generators()
        if not resources:
            raise InstrumentError("未找到 DG4062 USB 资源")
        if len(resources) > 1:
            raise InstrumentError("发现多台 DG4062，请明确指定 VISA 资源")
        resource = resources[0]
    return DG4062.connect(resource)
