"""Battery level of the UPS power module.

``BatteryMonitor(source).read()`` returns ``(percent, charging)``; either can
be None when the hardware does not report it. With ``source="auto"`` the
monitor tries, in order:

- ``sysfs``: a kernel battery driver under /sys/class/power_supply
- ``pisugar``: the PiSugar power manager on TCP port 8423
- ``max17040``: a MAX17040/17043/17048 fuel gauge on I2C address 0x36
  (Geekworm X7xx and many other UPS HATs)
- ``ina219``: an INA219 voltage/current sensor on I2C 0x40-0x45
  (Waveshare UPS HAT, or a separate INA219 board across the battery)
- ``windows``: the laptop battery, for testing on a PC

A UPS board with only LEDs and no I2C or driver cannot report its level;
``source`` is then None and the app hides the indicator. ``"demo"`` cycles
through levels so the display can be checked without hardware.
"""

import ctypes
import glob
import os
import socket
import sys
import time

I2C_BUS = 1
MAX17040_ADDRESS = 0x36
INA219_ADDRESSES = (0x40, 0x41, 0x42, 0x43, 0x44, 0x45)

# Resting voltage of one Li-ion cell -> approximate charge left.
LI_ION_CURVE = (
    (4.20, 100), (4.10, 90), (4.00, 80), (3.92, 70), (3.86, 60), (3.80, 50),
    (3.76, 40), (3.72, 30), (3.68, 20), (3.62, 10), (3.50, 5), (3.30, 0),
)


def voltage_to_percent(volts, cells=1):
    per_cell = volts / cells
    if per_cell >= LI_ION_CURVE[0][0]:
        return 100.0
    for (v_high, p_high), (v_low, p_low) in zip(LI_ION_CURVE, LI_ION_CURVE[1:]):
        if per_cell >= v_low:
            return p_low + (per_cell - v_low) / (v_high - v_low) * (p_high - p_low)
    return 0.0


def _open_i2c():
    try:
        from smbus2 import SMBus
    except ImportError:
        try:
            from smbus import SMBus
        except ImportError:
            return None
    try:
        return SMBus(I2C_BUS)
    except (OSError, FileNotFoundError, PermissionError):
        return None


def _read_word_be(bus, address, register):
    """I2C sensors send the high byte first; SMBus word reads are little-endian."""
    raw = bus.read_word_data(address, register)
    return ((raw & 0xFF) << 8) | (raw >> 8)


class BatteryMonitor:
    def __init__(self, source="auto", cells=1):
        self.cells = cells
        self.source = None
        self._bus = None
        self._address = None
        self._sysfs_dir = None
        self._history = []
        self._demo_step = 0
        if source in (None, "none"):
            return
        order = (["sysfs", "pisugar", "max17040", "ina219", "windows"]
                 if source == "auto" else [source])
        for name in order:
            if getattr(self, f"_detect_{name}")():
                self.source = name
                break
        if self.source is None and self._bus is not None:
            self._bus.close()
            self._bus = None

    # ---------------------------------------------------------------- detection
    def _detect_demo(self):
        return True

    def _detect_sysfs(self):
        for path in glob.glob("/sys/class/power_supply/*"):
            try:
                with open(os.path.join(path, "type"), encoding="utf-8") as handle:
                    if handle.read().strip() != "Battery":
                        continue
            except OSError:
                continue
            if os.path.exists(os.path.join(path, "capacity")):
                self._sysfs_dir = path
                return True
        return False

    def _detect_pisugar(self):
        return self._pisugar("get battery") is not None

    def _detect_max17040(self):
        bus = self._bus or _open_i2c()
        if bus is None:
            return False
        self._bus = bus
        try:
            version = _read_word_be(bus, MAX17040_ADDRESS, 0x08)
            soc = _read_word_be(bus, MAX17040_ADDRESS, 0x04) >> 8
        except OSError:
            return False
        if version in (0x0000, 0xFFFF) or soc > 110:
            return False
        self._address = MAX17040_ADDRESS
        return True

    def _detect_ina219(self):
        bus = self._bus or _open_i2c()
        if bus is None:
            return False
        self._bus = bus
        for address in INA219_ADDRESSES:
            try:
                volts = self._ina219_volts(address)
            except OSError:
                continue
            if 2.5 * self.cells <= volts <= 4.4 * self.cells:
                self._address = address
                return True
        return False

    def _detect_windows(self):
        if sys.platform != "win32":
            return False
        status = self._windows_status()
        return status is not None and status.BatteryFlag != 128 and status.BatteryLifePercent != 255

    # ------------------------------------------------------------------ reading
    def read(self):
        """Return (percent 0-100 or None, charging True/False/None)."""
        if self.source is None:
            return None, None
        try:
            percent, charging = getattr(self, f"_read_{self.source}")()
        except (OSError, ValueError):
            return None, None
        if percent is None:
            return None, charging
        percent = max(0.0, min(100.0, percent))
        if self.source in ("ina219",):
            # Voltage jumps with load; show the median of the last readings.
            self._history = (self._history + [percent])[-5:]
            percent = sorted(self._history)[len(self._history) // 2]
        return percent, charging

    def _read_demo(self):
        levels = (100, 82, 64, 45, 28, 18, 9, 4)
        step = self._demo_step
        self._demo_step += 1
        return float(levels[step % len(levels)]), (step // len(levels)) % 2 == 1

    def _read_sysfs(self):
        def value(name):
            with open(os.path.join(self._sysfs_dir, name), encoding="utf-8") as handle:
                return handle.read().strip()
        percent = float(value("capacity"))
        try:
            status = value("status")
        except OSError:
            return percent, None
        return percent, {"Charging": True, "Full": True, "Discharging": False,
                         "Not charging": False}.get(status)

    def _read_pisugar(self):
        reply = self._pisugar("get battery")
        if reply is None:
            raise OSError("PiSugar server not reachable")
        percent = float(reply.split(":", 1)[1])
        charging = self._pisugar("get battery_charging")
        is_charging = None
        if charging is not None:
            is_charging = charging.split(":", 1)[1].strip().lower() == "true"
        return percent, is_charging

    def _read_max17040(self):
        raw = _read_word_be(self._bus, self._address, 0x04)
        return (raw >> 8) + (raw & 0xFF) / 256.0, None

    def _read_ina219(self):
        volts = self._ina219_volts(self._address)
        shunt = _read_word_be(self._bus, self._address, 0x01)
        if shunt & 0x8000:
            shunt -= 1 << 16
        # Shunt voltage is signed: positive while current flows into the battery.
        charging = shunt * 10e-6 > 0.0005
        return voltage_to_percent(volts, self.cells), charging

    def _read_windows(self):
        status = self._windows_status()
        if status is None or status.BatteryLifePercent == 255:
            return None, None
        return float(status.BatteryLifePercent), bool(status.BatteryFlag & 8) or status.ACLineStatus == 1

    # ------------------------------------------------------------------ helpers
    def _ina219_volts(self, address):
        raw = _read_word_be(self._bus, address, 0x02)
        return (raw >> 3) * 0.004

    @staticmethod
    def _pisugar(command):
        try:
            with socket.create_connection(("127.0.0.1", 8423), timeout=0.5) as conn:
                conn.sendall(command.encode() + b"\n")
                reply = conn.recv(128).decode(errors="ignore").strip()
        except OSError:
            return None
        return reply if ":" in reply else None

    @staticmethod
    def _windows_status():
        class SystemPowerStatus(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong),
            ]
        status = SystemPowerStatus()
        try:
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
                return None
        except (AttributeError, OSError):
            return None
        return status


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else "auto"
    monitor = BatteryMonitor(source)
    if monitor.source is None:
        raise SystemExit("No battery reading found. See the battery section in README.md.")
    print(f"Battery source: {monitor.source}")
    for _ in range(5):
        percent, charging = monitor.read()
        state = {True: "charging", False: "on battery", None: "charging unknown"}[charging]
        print(f"  {percent:.0f}%  {state}" if percent is not None else "  no reading")
        time.sleep(1)
