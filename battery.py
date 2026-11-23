"""Battery level of the UPS power module.

``BatteryMonitor(source).read()`` returns ``(percent, charging)``; either can
be None when the hardware does not report it. With ``source="auto"`` the
monitor tries, in order:

- ``sysfs``: a kernel battery driver under /sys/class/power_supply
- ``pisugar``: the PiSugar power manager on TCP port 8423
- ``max17040``: a MAX17040/17043/17048 fuel gauge on I2C address 0x36
  (Geekworm X7xx and many other UPS HATs)
- ``cw2015``: a CW2015 fuel gauge on I2C address 0x62 (UPS-Lite and many
  single-cell 3.7 V boards)
- ``hat_e``: a Waveshare UPS HAT (E) style controller on I2C address 0x2d,
  which reports a percentage directly
- ``ina219``: an INA219 on I2C 0x40-0x45 (Waveshare UPS HAT, HAT (B) and
  HAT (C)). One cell (about 3.0-4.2 V) and two cells (about 6.0-8.4 V)
  are both accepted
- ``windows``: the laptop battery, for testing on a PC

No extra Python package is required: on Linux the monitor talks to
``/dev/i2c-1`` itself. A UPS board with only LEDs and no I2C chip cannot
report its level; ``source`` is then None and ``detail`` says why. ``"demo"``
cycles through levels so the display can be checked without hardware.
"""

import ctypes
import glob
import os
import socket
import sys
import time

I2C_BUS = 1
I2C_RDWR = 0x0707
I2C_M_RD = 0x0001
MAX17040_ADDRESS = 0x36
CW2015_ADDRESS = 0x62
HAT_E_ADDRESS = 0x2D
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


def waveshare_percent(volts, cells):
    """Percentage from Waveshare's INA219.py: 3.0 V per cell is 0%, 4.2 V is 100%.

    For the two-cell UPS HAT (B) this is ``(bus_voltage - 6) / 2.4 * 100``.
    """
    span = 1.2 * cells
    if span <= 0:
        return 0.0
    return max(0.0, min(100.0, (volts - 3.0 * cells) / span * 100.0))


def cells_for_pack_voltage(volts):
    """1 for a single 3.7 V cell, 2 for a 7.4 V pack, or None if this is not a battery."""
    if 2.8 <= volts <= 4.45:
        return 1
    if 5.8 <= volts <= 9.0:  # two cells; a 5 V rail sits below this and is ignored
        return 2
    return None


class _I2CMsg(ctypes.Structure):
    _fields_ = [
        ("addr", ctypes.c_uint16),
        ("flags", ctypes.c_uint16),
        ("len", ctypes.c_uint16),
        ("buf", ctypes.POINTER(ctypes.c_uint8)),
    ]


class _I2CRdwr(ctypes.Structure):
    _fields_ = [("msgs", ctypes.POINTER(_I2CMsg)), ("nmsgs", ctypes.c_uint32)]


class _LinuxI2C:
    """Minimal /dev/i2c bus, so the Pi does not need the smbus2 package."""

    def __init__(self, bus=I2C_BUS):
        self.fd = os.open(f"/dev/i2c-{bus}", os.O_RDWR)

    def close(self):
        os.close(self.fd)

    def _transfer(self, address, write, read_len):
        import fcntl
        wbuf = (ctypes.c_uint8 * len(write))(*write)
        rbuf = (ctypes.c_uint8 * read_len)()
        msgs = (_I2CMsg * (2 if read_len else 1))()
        msgs[0].addr, msgs[0].flags, msgs[0].len = address, 0, len(write)
        msgs[0].buf = ctypes.cast(wbuf, ctypes.POINTER(ctypes.c_uint8))
        if read_len:
            msgs[1].addr, msgs[1].flags, msgs[1].len = address, I2C_M_RD, read_len
            msgs[1].buf = ctypes.cast(rbuf, ctypes.POINTER(ctypes.c_uint8))
        request = _I2CRdwr(msgs, 2 if read_len else 1)
        fcntl.ioctl(self.fd, I2C_RDWR, request)
        return bytes(rbuf)

    def read_byte_data(self, address, register):
        return self._transfer(address, bytes([register]), 1)[0]

    def read_word_data(self, address, register):
        data = self._transfer(address, bytes([register]), 2)
        return data[0] | (data[1] << 8)  # first byte received is the low byte, as in smbus

    def write_i2c_block_data(self, address, register, data):
        self._transfer(address, bytes([register, *data]), 0)


def _open_i2c():
    """Return (bus or None, reason or None)."""
    errors = []
    for module in ("smbus2", "smbus"):
        try:
            bus = __import__(module).SMBus(I2C_BUS)
        except ImportError:
            continue
        except (OSError, FileNotFoundError, PermissionError) as exc:
            errors.append(exc)
            continue
        return bus, None
    if sys.platform.startswith("linux"):
        try:
            return _LinuxI2C(), None
        except (OSError, FileNotFoundError, PermissionError) as exc:
            errors.append(exc)
    return None, _i2c_problem(errors)


def _i2c_problem(errors):
    if not sys.platform.startswith("linux"):
        return None
    if not os.path.exists(f"/dev/i2c-{I2C_BUS}"):
        return ("I2C is off. On the Pi run: sudo raspi-config, "
                "then Interface Options, I2C, Yes, and reboot.")
    if any(isinstance(exc, PermissionError) for exc in errors):
        return ("Cannot open /dev/i2c-1. Run: sudo usermod -aG i2c $USER, "
                "then log out and back in.")
    return "Could not open /dev/i2c-1."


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
        self._i2c_checked = False
        self._i2c_problem = None
        self.detail = ""
        if source in (None, "none"):
            self.detail = "Battery display is turned off (BATTERY_SOURCE)."
            return
        order = (["sysfs", "pisugar", "max17040", "cw2015", "hat_e", "ina219", "windows"]
                 if source == "auto" else [source])
        for name in order:
            if getattr(self, f"_detect_{name}")():
                self.source = name
                break
        if self.source is None:
            self.detail = self._failure_detail()
            if self._bus is not None:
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

    def _bus_ready(self):
        if self._bus is not None or self._i2c_checked:
            return self._bus
        self._i2c_checked = True
        self._bus, self._i2c_problem = _open_i2c()
        return self._bus

    def _failure_detail(self):
        if self._i2c_problem:
            return self._i2c_problem
        if sys.platform.startswith("linux"):
            return ("I2C is on, but no battery chip answered "
                    "(tried 0x36, 0x62, 0x2d and 0x40-0x45). "
                    "A UPS board with only LED lights cannot report a percentage. "
                    "Check it with: i2cdetect -y 1")
        return "No battery found."

    def _detect_max17040(self):
        bus = self._bus_ready()
        if bus is None:
            return False
        try:
            version = _read_word_be(bus, MAX17040_ADDRESS, 0x08)
            soc = _read_word_be(bus, MAX17040_ADDRESS, 0x04) >> 8
        except OSError:
            return False
        if version in (0x0000, 0xFFFF) or soc > 110:
            return False
        self._address = MAX17040_ADDRESS
        return True

    def _detect_cw2015(self):
        bus = self._bus_ready()
        if bus is None:
            return False
        try:
            version = bus.read_byte_data(CW2015_ADDRESS, 0x00)
            soc = _read_word_be(bus, CW2015_ADDRESS, 0x04) / 256.0
        except OSError:
            return False
        if version not in (0x6F, 0x73) or soc > 100:
            return False
        self._address = CW2015_ADDRESS
        return True

    def _detect_hat_e(self):
        """Waveshare UPS HAT (E): percentage is a register, not a voltage estimate."""
        bus = self._bus_ready()
        if bus is None:
            return False
        try:
            volts = (bus.read_word_data(HAT_E_ADDRESS, 0x20) & 0xFFFF) / 1000.0
            percent = bus.read_word_data(HAT_E_ADDRESS, 0x24) & 0xFFFF
        except OSError:
            return False
        if not (2.5 <= volts <= 9.0 and percent <= 100):
            return False
        self._address = HAT_E_ADDRESS
        self.cells = 2 if volts > 5.5 else 1
        return True

    def _detect_ina219(self):
        bus = self._bus_ready()
        if bus is None:
            return False
        for address in INA219_ADDRESSES:
            try:
                volts = self._ina219_bus_volts(address)
            except OSError:
                continue
            cells = cells_for_pack_voltage(volts)
            if cells is not None:
                self._address = address
                self.cells = cells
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
        return max(0.0, min(100.0, percent)), charging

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

    def _read_cw2015(self):
        return _read_word_be(self._bus, self._address, 0x04) / 256.0, None

    def _read_hat_e(self):
        percent = float(self._bus.read_word_data(self._address, 0x24) & 0xFFFF)
        current = self._bus.read_word_data(self._address, 0x22) & 0xFFFF
        if current & 0x8000:
            current -= 0x10000
        return percent, current > 0

    def _read_ina219(self):
        """Same registers and percentage as Waveshare UPS HAT (B) INA219.py."""
        volts = self._ina219_volts(self._address)
        current = _read_word_be(self._bus, self._address, 0x04)
        if current > 32767:
            current -= 65535  # same signed conversion as the Waveshare script
        # Their script: positive current is charging, negative is powering the Pi.
        return waveshare_percent(volts, self.cells), current > 0

    def _read_windows(self):
        status = self._windows_status()
        if status is None or status.BatteryLifePercent == 255:
            return None, None
        return float(status.BatteryLifePercent), bool(status.BatteryFlag & 8) or status.ACLineStatus == 1

    # ------------------------------------------------------------------ helpers
    def _ina219_configure(self, address):
        """Waveshare set_calibration_32V_2A: cal 4096, 32 V range, 12-bit, 32 samples."""
        config = (0x01 << 13) | (0x03 << 11) | (0x0D << 7) | (0x0D << 3) | 0x07

        def payload(value):
            return [(value >> 8) & 0xFF, value & 0xFF]

        self._bus.write_i2c_block_data(address, 0x05, payload(4096))
        self._bus.write_i2c_block_data(address, 0x00, payload(config))

    def _ina219_bus_volts(self, address):
        raw = _read_word_be(self._bus, address, 0x02)
        return (raw >> 3) * 0.004

    def _ina219_volts(self, address):
        # getBusVoltage_V rewrites calibration and discards the first sample.
        self._ina219_configure(address)
        self._ina219_bus_volts(address)
        return self._ina219_bus_volts(address)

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
        raise SystemExit("No battery reading found. " + monitor.detail)
    cells = f", {monitor.cells}-cell pack" if monitor.source == "ina219" else ""
    print(f"Battery source: {monitor.source}{cells}")
    for _ in range(5):
        percent, charging = monitor.read()
        state = {True: "charging", False: "on battery", None: "charging unknown"}[charging]
        print(f"  {percent:.1f}%  {state}" if percent is not None else "  no reading")
        time.sleep(1)
