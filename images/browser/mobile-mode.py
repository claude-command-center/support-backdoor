#!/usr/bin/env python3
"""Phone mode for the shared Chromium.

When the remote screen is narrow (a phone is viewing it through noVNC with resize=remote),
every tab is switched to a mobile device over CDP: Android user agent + client hints and touch
events (taps from noVNC arrive as touches), then reloaded so sites serve their phone version.
The layout width is the real (narrow) window, so responsive pages pick their phone layout too.
No device-metrics override: it leaves the viewport mis-sized when switching back. When the screen is wide again, the overrides are removed.

CDP overrides only live while the session that set them stays attached, so this keeps one
browser-level connection open and attaches to every page (including new tabs).
Python standard library only (a minimal WebSocket client is below).
"""

import base64
import json
import os
import re
import select
import socket
import struct
import subprocess
import time
import urllib.request

CDP = "127.0.0.1:9222"
NARROW = int(os.environ.get("CMDPOST_MOBILE_BELOW", "700"))  # px of remote screen width


def log(*a):
    print("mobile-mode:", *a, flush=True)


def screen_width():
    try:
        out = subprocess.run(["xwininfo", "-root"], capture_output=True, text=True, timeout=5,
                             env={**os.environ, "DISPLAY": ":1"}).stdout
        return int(re.search(r"Width:\s+(\d+)", out).group(1))
    except Exception:
        return 0


class WS:
    """Just enough RFC 6455 for CDP: text frames, client masking, no extensions."""

    def __init__(self, url):
        m = re.match(r"ws://([^/:]+):(\d+)(/.*)", url)
        host, port, path = m.group(1), int(m.group(2)), m.group(3)
        self.s = socket.create_connection((host, port), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
                        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.s.recv(4096)
            if not chunk:
                raise OSError("closed during handshake")
            resp += chunk
        if b" 101 " not in resp.split(b"\r\n")[0]:
            raise OSError("handshake refused")
        self.buf = resp.split(b"\r\n\r\n", 1)[1]
        self.s.settimeout(None)

    def send(self, obj):
        data = json.dumps(obj).encode()
        n = len(data)
        head = bytes([0x81])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _need(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise OSError("closed")
            self.buf += chunk

    def recv(self, timeout):
        """One message (dict) or None on timeout."""
        if not self.buf and not select.select([self.s], [], [], timeout)[0]:
            return None
        msg = b""
        while True:
            self._need(2)
            b0, b1 = self.buf[0], self.buf[1]
            n, off = b1 & 0x7F, 2
            if n == 126:
                self._need(4); n = struct.unpack(">H", self.buf[2:4])[0]; off = 4
            elif n == 127:
                self._need(10); n = struct.unpack(">Q", self.buf[2:10])[0]; off = 10
            self._need(off + n)
            payload, self.buf = self.buf[off:off + n], self.buf[off + n:]
            op = b0 & 0x0F
            if op == 8:
                raise OSError("closed by browser")
            if op in (9, 10):  # ping/pong: ignore (Chromium doesn't ping CDP clients)
                continue
            msg += payload
            if b0 & 0x80:
                return json.loads(msg)


class Phone:
    def __init__(self):
        info = json.loads(urllib.request.urlopen(f"http://{CDP}/json/version", timeout=5).read())
        self.ws = WS(info["webSocketDebuggerUrl"])
        ver = re.search(r"Chrome/([\d.]+)", info["Browser"]).group(1)
        major = ver.split(".")[0]
        self.ua = (f"Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) "
                   f"Chrome/{major}.0.0.0 Mobile Safari/537.36")
        self.meta = {"brands": [{"brand": "Chromium", "version": major}, {"brand": "Not.A/Brand", "version": "99"}],
                     "platform": "Android", "platformVersion": "10.0.0", "architecture": "",
                     "model": "K", "mobile": True}
        self.mid = 0
        self.sessions = {}  # sessionId -> targetId
        self.mobile = False
        self.call("Target.setDiscoverTargets", {"discover": True})
        for t in self.call_wait("Target.getTargets").get("targetInfos", []):
            if t["type"] == "page":
                self.attach(t["targetId"])

    def call(self, method, params=None, session=None):
        self.mid += 1
        msg = {"id": self.mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.ws.send(msg)
        return self.mid

    def call_wait(self, method, params=None):
        want = self.call(method, params)
        while True:
            m = self.ws.recv(10)
            if m is None:
                raise OSError(f"{method}: no answer")
            if m.get("id") == want:
                return m.get("result", {})
            self.on_event(m)

    def attach(self, target_id):
        if target_id not in self.sessions.values():
            self.call("Target.attachToTarget", {"targetId": target_id, "flatten": True})

    def apply(self, session, reload):
        if self.mobile:
            self.call("Emulation.setUserAgentOverride", {"userAgent": self.ua, "platform": "Linux armv8l",
                                                         "userAgentMetadata": self.meta}, session)
            self.call("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 5}, session)
            self.call("Emulation.setEmitTouchEventsForMouse", {"enabled": True, "configuration": "mobile"}, session)
        else:
            self.call("Emulation.setUserAgentOverride", {"userAgent": ""}, session)
            self.call("Emulation.setTouchEmulationEnabled", {"enabled": False}, session)
            self.call("Emulation.setEmitTouchEventsForMouse", {"enabled": False}, session)
        if reload:
            self.call("Page.reload", {}, session)

    def on_event(self, m):
        method, p = m.get("method"), m.get("params", {})
        if method == "Target.targetCreated" and p["targetInfo"]["type"] == "page":
            self.attach(p["targetInfo"]["targetId"])
        elif method == "Target.attachedToTarget" and p["targetInfo"]["type"] == "page":
            self.sessions[p["sessionId"]] = p["targetInfo"]["targetId"]
            if self.mobile:  # a tab opened while in phone mode: set it before it loads much
                self.apply(p["sessionId"], reload=p["targetInfo"].get("url", "") not in ("", "about:blank"))
        elif method == "Target.detachedFromTarget":
            self.sessions.pop(p.get("sessionId"), None)

    def set_mode(self, mobile):
        if mobile == self.mobile:
            return
        self.mobile = mobile
        log("phone mode" if mobile else "desktop mode", f"({len(self.sessions)} tabs)")
        for s in list(self.sessions):
            self.apply(s, reload=True)

    def run(self):
        last = 0
        while True:
            m = self.ws.recv(1)
            if m is not None:
                self.on_event(m)
            if time.time() - last >= 2:
                last = time.time()
                w = screen_width()
                if w:
                    self.set_mode(w < NARROW)


def main():
    while True:
        try:
            Phone().run()
        except Exception as e:  # Chromium not up yet, restarted or closed: try again
            log("waiting for Chromium:", e)
            time.sleep(3)


if __name__ == "__main__":
    main()
