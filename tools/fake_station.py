#!/usr/bin/env python3
"""A simulated Atten MS-900 on a pseudo-terminal, for developing without the station.

    tools/fake_station.py            prints the pty path, e.g. /dev/pts/7
    ATTEN_DEV=/dev/pts/7 atten-gui

It answers C10, C2x/C3x, C41/C42, C5x, C54, C6x, C7x, C8x and C00 the way the real
station does (as far as the protocol is known), refuses out-of-range values with code 04,
and heats/cools the channels that are on with a crude first-order model.
Keys on stdin: "o" + Enter toggles "switched off" (no replies at all).
"""
import os
import pty
import select
import struct
import sys
import time
import tty



def crc16(data: bytes) -> int:  # CRC-16/MODBUS; kept independent of atten_ms900 on purpose
    c = 0xFFFF
    for x in data:
        c ^= x
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


def parse_frame(buf: bytes):
    i = buf.find(b"\xf2")
    if i < 0 or len(buf) < i + 3:
        return None
    n = struct.unpack(">H", buf[i + 1:i + 3])[0]
    if len(buf) < i + 5 + n:
        return None
    f = buf[i:i + 3 + n]
    if struct.unpack("<H", buf[i + 3 + n:i + 5 + n])[0] != crc16(f):
        raise ValueError("CRC")
    return f[3:]


def reply(payload: bytes) -> bytes:
    f = b"\xf2" + struct.pack(">H", len(payload)) + payload
    return b"\x06" + f + struct.pack("<H", crc16(f))


class Fake:
    def __init__(self):
        self.unit = "C"
        self.beep = True
        self.on = {1: False, 2: False, 3: False}
        self.locked = {1: False, 2: False, 3: False}
        self.tool = {1: 1, 2: 4}
        self.pen = False
        self.air = 50
        self.set = {1: 320, 2: 320, 3: 220}  # stored in °C
        self.actual = {1: 22.0, 2: 23.0, 3: 24.0}
        self.cal = {1: 0, 2: 0, 3: 0}
        self.sleep = {1: 0, 2: 0}
        self.dead = False
        self.t = time.monotonic()

    def step(self):
        now = time.monotonic()
        dt, self.t = now - self.t, now
        for c in (1, 2, 3):
            target = self.set[c] if self.on[c] else 22.0
            k = 0.25 if self.on[c] else 0.03
            self.actual[c] += (target - self.actual[c]) * min(1.0, k * dt)

    def conv(self, v):
        return round(v * 9 / 5 + 32) if self.unit == "F" else round(v)

    def flags(self):
        b0 = (self.unit == "F") | (0 if self.beep else 0x80)
        for c in (1, 2, 3):
            b0 |= self.on[c] << c | self.locked[c] << (c + 3)
        return bytes([b0, self.tool[1] | self.tool[2] << 4])

    def handle(self, cmd: str) -> bytes:
        code = cmd[1:3].encode()

        def ok(data=b""):
            return reply(b"\xaaP" + code + self.flags() + data)

        def no(err):
            return reply(b"\xaaN" + code + err.encode())

        if len(cmd) < 3:
            return b"\x15"
        p = cmd[3:]
        if cmd == "C10":
            self.step()
            w = [self.conv(self.set[c]) for c in (3, 2, 1)]
            w += [self.conv(self.actual[c]) for c in (3, 2, 1)]
            return ok(bytes([int(self.pen), 0, 0, 0, self.air]) + struct.pack(">6H", *w))
        if cmd[1] in "23" and len(cmd) == 3:
            n = int(cmd[2])
            if n == 4:
                self.pen = cmd[1] == "2"
                return ok(bytes([int(self.pen)]))
            if n > 3:
                return no("00")
            for c in (1, 2, 3) if n == 0 else (n,):
                self.on[c] = cmd[1] == "2"
            return ok()
        if cmd[1] == "4" and cmd[2] in "12":
            if len(p) != 1:
                return no("02")
            if cmd[2] == "1":
                if p not in "01":
                    return no("04")
                self.unit = "F" if p == "1" else "C"
            else:
                self.beep = p == "0"
            return ok()
        if cmd[1] in "567" and cmd[2] in "1234":
            if len(p) != 3:
                return no("02")
            n = int(cmd[2])
            if cmd[1] == "5" and n == 4:
                if not p.isdigit() or not 25 <= int(p) <= 99:
                    return no("04")
                self.air = int(p)
                return ok(p.encode())
            if cmd[1] == "5" and n <= 3:
                lo, hi = (302, 932) if self.unit == "F" else (150, 500)
                if not p.isdigit() or not lo <= int(p) <= hi:
                    return no("04")
                v = int(p)
                self.set[n] = (v - 32) * 5 / 9 if self.unit == "F" else v
                return ok(p.encode())
            if cmd[1] == "6" and n <= 3:
                try:
                    v = int(p)
                except ValueError:
                    return no("01")
                if not -50 <= v <= 50:
                    return no("04")
                self.cal[n] = v
                print(f"calibration ch{n} = {v}", file=sys.stderr)
                return ok(p.encode())
            if cmd[1] == "7" and n in (1, 2):
                if not p.isdigit() or int(p) > 120:
                    return no("04")
                self.sleep[n] = int(p)
                print(f"sleep ch{n} = {int(p)}", file=sys.stderr)
                return ok(p.encode())
            return no("04")
        if cmd[1] == "8" and cmd[2] in "0123":
            if len(p) != 1:
                return no("02")
            n = int(cmd[2])
            for c in (1, 2, 3) if n == 0 else (n,):
                self.locked[c] = p == "1"
            return ok()
        if cmd == "C00":
            print("factory reset", file=sys.stderr)
            self.__init__()
            return ok()
        return no("00")


def main():
    master, slave = pty.openpty()
    tty.setraw(slave)
    name = os.ttyname(slave)
    print(name, flush=True)
    st = Fake()
    buf = b""
    while True:
        r, _, _ = select.select([master, sys.stdin], [], [])
        if sys.stdin in r:
            line = sys.stdin.readline()
            if not line:
                sys.stdin = open(os.devnull)
                continue
            if line.strip() == "o":
                st.dead = not st.dead
                print("station " + ("OFF" if st.dead else "ON"), file=sys.stderr)
        if master in r:
            buf += os.read(master, 4096)
            while True:
                try:
                    p = parse_frame(buf)
                except Exception:
                    buf = b""
                    break
                if p is None:
                    break
                n = struct.unpack(">H", buf[buf.index(0xF2) + 1:][:2])[0]
                buf = buf[buf.index(0xF2) + 5 + n:]
                if not st.dead:
                    try:
                        out = st.handle(p[1:].decode("ascii", "replace"))
                    except ValueError:
                        out = reply(b"\xaaN" + p[2:4] + b"00")
                    os.write(master, out)


if __name__ == "__main__":
    main()
