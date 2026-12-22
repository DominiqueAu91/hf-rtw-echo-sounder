#!/usr/bin/env python3
"""IC-7610 remote set-up helpers: hamlib rigctld commands + raw CI-V menu access.

CI-V menu items used (Icom IC-7610 CI-V Reference Guide, command 1A 05, BCD):
  0091 DATA OFF MOD   0092 DATA1 MOD   (00 MIC, 01 ACC, 02 MIC+ACC, 03 USB, 04 MIC+USB, 05 LAN)
  0089 USB MOD Level  (0000..0255 = 0..100 %)

Mode, RF power, PTT and meters go through rigctld (standard hamlib commands).
The 1A 05 menu items go directly to the COM port (pyserial): hamlib's raw `w` command is not
reliable through rigctld, and the port is exclusive, so rigctld must be stopped meanwhile
(the GUI does it automatically when it started rigctld itself).
"""
import re
import socket
import time

DATA_MOD = {0: "MIC", 1: "ACC", 2: "MIC+ACC", 3: "USB", 4: "MIC+USB", 5: "LAN"}
MENU_DATA_OFF_MOD, MENU_DATA1_MOD, MENU_USB_MOD_LEVEL = 91, 92, 89     # written as in the manual: 0091 ...
CTRL = 0xE0


def bcd(value, nbytes):
    """1234 -> b'\x12\x34' (big-endian BCD, as used by Icom for menu numbers and levels)."""
    s = f"{int(value):0{2 * nbytes}d}"
    return bytes(int(s[i:i + 2], 16) for i in range(0, len(s), 2))


def from_bcd(b):
    return int("".join(f"{x:02X}" for x in b))


def civ_frame(addr, payload):
    return bytes([0xFE, 0xFE, addr, CTRL]) + bytes(payload) + bytes([0xFD])


def parse_reply(raw_bytes, addr, cmd_prefix):
    """Find the rig's answer (from `addr` to E0) in a byte stream that may also contain the
    echo of our own command. Returns ('data', bytes) | ('ok', b'') | ('ng', b'') | (None, b'')."""
    b = bytes(raw_bytes)
    i = 0
    while True:
        i = b.find(bytes([0xFE, 0xFE, CTRL, addr]), i)
        if i < 0:
            return None, b""
        j = b.find(b"\xFD", i)
        if j < 0:
            return None, b""
        body = b[i + 4:j]
        if body == b"\xFB":
            return "ok", b""
        if body == b"\xFA":
            return "ng", b""
        if body.startswith(bytes(cmd_prefix)):
            return "data", body[len(cmd_prefix):]
        i = j + 1


def hex_bytes_in_text(text):
    """Extract bytes from rigctld text output such as '0xfe 0xfe 0xe0 ...' or 'FE FE E0 ...'."""
    m = re.findall(r"0x([0-9A-Fa-f]{2})", text)
    if m:
        return bytes(int(x, 16) for x in m)
    return bytes(int(x, 16) for x in re.findall(r"\b([0-9A-Fa-f]{2})\b", text))


class RigCtld:
    """Minimal rigctld client, plain (default) protocol: works with every hamlib 4.x."""

    def __init__(self, host="127.0.0.1", port=4532, timeout=1.5):
        self.s = socket.create_connection((host, port), timeout=timeout)
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.f = self.s.makefile("r", encoding="ascii", errors="replace")

    def close(self):
        for x in (self.f, self.s):
            try:
                x.close()
            except OSError:
                pass

    def _lines(self, cmd, n):
        """Send one command, return its n answer lines (an 'RPRT -x' line means an error)."""
        self.s.sendall((cmd + "\n").encode())
        out = []
        while len(out) < n:
            line = self.f.readline()
            if not line:
                raise OSError("rigctld closed the connection")
            line = line.strip()
            if line.startswith("RPRT"):
                code = int(line.split()[1])
                if code != 0 or n > 0:
                    raise RuntimeError(f"rigctld '{cmd}' -> {line}")
                return out
            out.append(line)
        return out

    def set(self, cmd):
        self.s.sendall((cmd + "\n").encode())
        line = self.f.readline().strip()
        if line != "RPRT 0":
            raise RuntimeError(f"rigctld '{cmd}' -> {line or 'no answer'}")

    def get_mode(self):
        mode, bw = self._lines("m", 2)
        return mode, bw

    def level(self, name):
        return float(self._lines(f"l {name}", 1)[0])


class CivSerial:
    """Direct CI-V on the COM port (rigctld must be stopped)."""

    def __init__(self, port="COM10", baud=19200):
        import serial                                    # pip install pyserial
        self.ser = serial.Serial(port, baud, timeout=0.3)

    def close(self):
        self.ser.close()

    def civ(self, addr, payload, expect_prefix):
        self.ser.reset_input_buffer()
        self.ser.write(civ_frame(addr, payload))
        data, t0 = b"", time.time()
        while time.time() - t0 < 0.6:
            data += self.ser.read(64)
            kind, val = parse_reply(data, addr, expect_prefix)
            if kind:
                return kind, val
        return None, b""


def menu_read(transport, addr, item, nbytes):
    prefix = bytes([0x1A, 0x05]) + bcd(item, 2)
    kind, val = transport.civ(addr, prefix, prefix)
    if kind != "data" or len(val) < nbytes:
        raise RuntimeError(f"no answer reading menu {item:04d} ({kind})")
    return from_bcd(val[:nbytes])


def menu_write(transport, addr, item, value, nbytes):
    prefix = bytes([0x1A, 0x05]) + bcd(item, 2)
    kind, _ = transport.civ(addr, prefix + bcd(value, nbytes), prefix)
    if kind != "ok":
        raise RuntimeError(f"rig refused menu {item:04d} = {value} ({kind})")


# ---------------------------------------------------------------- direct CI-V PTT and meters (COM mode)
# IC-7610 CI-V Reference Guide: 15 11 Po (0000=0 %, 0143=50 %, 0212=100 %), 15 12 SWR
# (0000=1.0, 0048=1.5, 0080=2.0, 0120=3.0), 15 13 ALC (0000=min, 0120=max).
# 1C 00 is documented as "transceiver's status (00=RX, 01=TX)"; writing it is how hamlib keys
# Icom rigs (its PTT command), and it is what is used here.
SWR_PTS = [(0, 1.0), (48, 1.5), (80, 2.0), (120, 3.0)]


def _interp(x, pts):
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    (x0, y0), (x1, y1) = pts[-2], pts[-1]
    return y1 + (y1 - y0) * (x - x1) / (x1 - x0)


class ComRig:
    """PTT + meters straight over CI-V, for when rigctld is not running."""

    def __init__(self, port, baud, addr=0x98):
        self.t, self.addr = CivSerial(port, baud), addr

    def close(self):
        self.t.close()

    def ptt(self, on):
        kind, _ = self.t.civ(self.addr, bytes([0x1C, 0x00, 0x01 if on else 0x00]), b"\x1c\x00")
        if kind != "ok":
            raise RuntimeError(f"rig refused CI-V PTT {'ON' if on else 'OFF'} ({kind})")

    def meter(self, sub):
        kind, val = self.t.civ(self.addr, bytes([0x15, sub]), bytes([0x15, sub]))
        if kind != "data" or len(val) < 2:
            raise RuntimeError(f"no meter answer 15 {sub:02X}")
        return from_bcd(val[:2])

    def meters(self, max_w=100.0):
        out = {}
        for k, sub, f in [("po", 0x11, lambda r: f"{max_w * r / 212:.1f} W*"),
                          ("alc", 0x13, lambda r: f"{r / 120:.2f}"),
                          ("swr", 0x12, lambda r: f"{_interp(r, SWR_PTS):.2f}")]:
            try:
                out[k] = f(self.meter(sub))
            except Exception:
                out[k] = "n/a"
        return out
