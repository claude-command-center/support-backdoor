"""Warden API tests. Run: python3 -m unittest discover -s tests"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

WARDEN = Path(__file__).resolve().parents[1] / "images" / "warden" / "warden.py"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class FakeNoVNC(BaseHTTPRequestHandler):
    """Stands in for websockify: echoes what the gate forwarded."""
    seen = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        FakeNoVNC.seen.append(dict(self.headers.items()))
        body = b"novnc:" + self.path.encode()
        if self.path == "/vnc.html":
            body = b'<head><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>'

        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class WardenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.hport, cls.aport, cls.vport = free_port(), free_port(), free_port()
        cls.novnc = ThreadingHTTPServer(("127.0.0.1", 0), FakeNoVNC)
        threading.Thread(target=cls.novnc.serve_forever, daemon=True).start()
        cls.env = {**os.environ,
                   "WARDEN_RUN_DIR": f"{cls.tmp.name}/run", "WARDEN_DATA_DIR": f"{cls.tmp.name}/data",
                   "WARDEN_HUMAN_BIND": f"127.0.0.1:{cls.hport}", "WARDEN_AGENT_BIND": f"127.0.0.1:{cls.aport}",
                   "WARDEN_VNC_BIND": f"127.0.0.1:{cls.vport}",
                   "WARDEN_VNC_UPSTREAM": f"127.0.0.1:{cls.novnc.server_address[1]}",
                   "WARDEN_PROXY_IP": "127.0.0.1", "CMDPOST_ADMINS": "boss@example.com",
                   "CMDPOST_SSH_PRINCIPALS": "admin,root", "CMDPOST_TTL_HOURS": "4", "CMDPOST_NAME": "test",
                   "WARDEN_AGENT_SOCK": f"{cls.tmp.name}/agent/agent.sock"}
        cls.proc = subprocess.Popen([sys.executable, str(WARDEN)], env=cls.env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.aport}/state", timeout=1)
                break
            except Exception:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait()
        cls.novnc.shutdown()
        cls.tmp.cleanup()

    def req(self, port, path, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode()
        r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers or {},
                                   method="GET" if body is None else "POST")
        if body is not None:
            r.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def human(self, path, body=None, user="boss@example.com"):
        h = {"X-Cmdpost": "1"}
        if user:
            h["Tailscale-User-Login"] = user
        return self.req(self.hport, path, body, h)

    def ctl(self, *args):
        return subprocess.run([sys.executable, str(WARDEN), "ctl", *args], env=self.env,
                              capture_output=True, text=True, check=True).stdout

    def test_1_closed_by_default(self):
        code, st = self.req(self.aport, "/state")
        self.assertEqual(code, 200)
        self.assertFalse(st["active"])

    def test_2_human_needs_identity_and_admin(self):
        self.assertEqual(self.human("/api/state", user=None)[0], 403)
        self.assertEqual(self.human("/api/state", user="intruder@example.com")[0], 403)
        self.assertEqual(self.human("/api/state")[0], 200)

    def test_3_post_needs_csrf_header(self):
        code, _ = self.req(self.hport, "/api/session/start", {}, {"Tailscale-User-Login": "boss@example.com"})
        self.assertEqual(code, 400)

    def test_4_agent_cannot_start_session(self):
        self.assertEqual(self.req(self.aport, "/api/session/start", {})[0], 404)
        self.assertEqual(self.req(self.aport, "/session/start", {})[0], 404)

    def test_5_ssh_refused_without_session(self):
        key = self.make_key()
        code, body = self.req(self.aport, "/ssh/sign", {"pubkey": key})
        self.assertEqual(code, 403, body)

    def test_6_session_flow_and_ssh_cert(self):
        code, st = self.req(self.aport, "/session/request", {"reason": "need Entra"})
        self.assertEqual(code, 200)
        self.assertEqual(self.human("/api/state")[1]["request"]["reason"], "need Entra")
        code, st = self.human("/api/session/start", {"hours": 99})
        self.assertEqual(code, 200)
        self.assertTrue(st["active"])
        self.assertLessEqual(st["seconds_left"], 4 * 3600)
        self.assertIsNone(st["request"])
        key = self.make_key()
        code, body = self.req(self.aport, "/ssh/sign", {"pubkey": key, "principals": ["admin"]})
        self.assertEqual(code, 200, body)
        self.assertIn("-cert-v01@openssh.com", body["cert"])
        code, body = self.req(self.aport, "/ssh/sign", {"pubkey": key, "principals": ["postgres"]})
        self.assertEqual(code, 403)
        code, body = self.req(self.aport, "/ssh/sign", {"pubkey": "not a key"})
        self.assertEqual(code, 400)
        self.human("/api/session/stop", {})
        self.assertFalse(self.req(self.aport, "/state")[1]["active"])

    def test_7_expiry(self):
        self.ctl("start", "--hours", "0.25")
        state_file = Path(self.env["WARDEN_RUN_DIR"]) / "session.json"
        st = json.loads(state_file.read_text())
        st["expires_at"] = time.time() - 1
        state_file.write_text(json.dumps(st))
        self.assertEqual(self.req(self.aport, "/ssh/sign", {"pubkey": self.make_key()})[0], 403)
        time.sleep(6)
        self.assertFalse(json.loads(state_file.read_text())["active"])

    def test_8_audit_written(self):
        self.req(self.aport, "/audit", {"event": "tool_use", "data": {"tool": "Bash"}})
        out = self.ctl("audit", "-n", "200")
        events = [json.loads(l)["event"] for l in out.splitlines()]
        for e in ("warden_start", "session_requested", "session_start", "ssh_cert_issued", "tool_use"):
            self.assertIn(e, events)

    def vnc(self, path, user="boss@example.com", ua=None):
        h = {"Tailscale-User-Login": user} if user else {}
        if ua:
            h["User-Agent"] = ua
        r = urllib.request.Request(f"http://127.0.0.1:{self.vport}{path}", headers=h)

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        try:
            with urllib.request.build_opener(NoRedirect).open(r, timeout=5) as resp:
                return resp.status, resp.read().decode(), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(), e.headers

    def test_9_vnc_gate(self):
        self.ctl("stop")
        self.assertEqual(self.vnc("/vnc.html", user=None)[0], 403)
        self.assertEqual(self.vnc("/vnc.html", user="intruder@example.com")[0], 403)
        self.assertEqual(self.vnc("/vnc.html")[0], 423)  # admin, but no session
        self.ctl("start", "--hours", "1")
        code, _, hdr = self.vnc("/")
        self.assertEqual(code, 302)
        self.assertIn("resize=remote", hdr["Location"])
        FakeNoVNC.seen.clear()
        code, body, _ = self.vnc("/app/ui.js")
        self.assertEqual((code, body), (200, "novnc:/app/ui.js"))
        fwd = {k.lower(): v for k, v in FakeNoVNC.seen[-1].items()}
        self.assertNotIn("tailscale-user-login", fwd)
        self.assertEqual(fwd.get("connection"), "close")
        code, body, hdr = self.vnc("/vnc.html?autoconnect=true", ua="Mozilla/5.0 (Linux; Android 14) Mobile Safari")
        self.assertEqual(code, 200)
        self.assertIn("width=500", body)
        self.assertEqual(hdr["Cache-Control"], "no-store")
        code, body, _ = self.vnc("/vnc.html", ua="Mozilla/5.0 (X11; Linux x86_64) Chrome/140")
        self.assertIn("width=device-width", body)
        self.ctl("stop")
        self.assertEqual(self.vnc("/app/ui.js")[0], 423)
        events = [json.loads(l)["event"] for l in self.ctl("audit", "-n", "500").splitlines()]
        self.assertIn("vnc_denied", events)

    def make_key(self):
        d = tempfile.mkdtemp()
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", f"{d}/k"], check=True)
        return Path(f"{d}/k.pub").read_text().strip()


if __name__ == "__main__":
    unittest.main()


class VaultTest(WardenTest):
    """SSH vault: import, nothing private leaks, agent usable only during a session."""

    def gen_key(self, passphrase=""):
        d = tempfile.mkdtemp(dir=self.tmp.name)
        k = Path(d) / "id_ed25519"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", passphrase, "-C", "me@laptop", "-f", str(k)], check=True)
        return k.read_text()

    def agent_keys(self):
        env = {**os.environ, "SSH_AUTH_SOCK": self.env["WARDEN_AGENT_SOCK"]}
        return subprocess.run(["ssh-add", "-l"], env=env, capture_output=True, text=True, timeout=10)

    def test_v1_import_and_view(self):
        priv = self.gen_key()
        cfg = "Host nas\n  HostName 10.0.0.5\n  User admin\n  IdentityFile ~/.ssh/id_ed25519\n  UseKeychain yes\n"
        files = [{"name": "id_ed25519", "content": priv}, {"name": "config", "content": cfg},
                 {"name": "known_hosts", "content": "10.0.0.5 ssh-ed25519 AAAAC3Nza\n"},
                 {"name": "locked", "content": self.gen_key("secret")}, {"name": "notes.txt", "content": "x"}]
        code, body = self.req(self.aport, "/vault/ssh/import", {"files": files, "source": "laptop:~/.ssh"})
        self.assertEqual(code, 200, body)
        st = {r["file"]: r["status"] for r in body["report"]}
        self.assertEqual(st, {"id_ed25519": "imported", "config": "imported", "known_hosts": "imported",
                              "locked": "skipped", "notes.txt": "skipped"})
        # same key again = already
        code, body = self.req(self.aport, "/vault/ssh/import", {"files": [{"name": "dup", "content": priv}]})
        self.assertEqual(body["report"][0]["status"], "already")
        code, v = self.req(self.aport, "/vault/ssh")
        self.assertNotIn("PRIVATE KEY", json.dumps(v))
        self.assertEqual([k["name"] for k in v["keys"]], ["id_ed25519"])
        self.assertIn("IdentityFile /home/agent/.ssh/vault/id_ed25519.pub", v["config_text"])
        self.assertNotIn("UseKeychain yes\n", v["config_text"].replace("# cmdpost: dropped: UseKeychain yes", ""))
        code, hv = self.human("/api/vault")
        self.assertEqual(code, 200)
        self.assertNotIn("pub", hv["keys"][0])
        self.assertEqual(self.human("/api/vault", user="intruder@example.com")[0], 403)

    def test_v2_agent_only_during_session(self):
        self.ctl("stop")
        time.sleep(6)
        self.assertNotEqual(self.agent_keys().returncode, 0)
        self.ctl("start", "--hours", "1")
        time.sleep(6)
        r = self.agent_keys()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("me@laptop", r.stdout)
        self.ctl("stop")
        time.sleep(6)
        self.assertNotEqual(self.agent_keys().returncode, 0)

    def test_v3_human_remove(self):
        code, v = self.human("/api/vault/remove", {"name": "id_ed25519"})
        self.assertEqual(code, 200, v)
        self.assertEqual(v["keys"], [])
        self.assertEqual(self.human("/api/vault/remove", {"name": "nope"})[0], 404)
        events = [json.loads(l)["event"] for l in self.ctl("audit", "-n", "500").splitlines()]
        for e in ("vault_import", "ssh_agent_loaded", "ssh_agent_stopped", "vault_remove"):
            self.assertIn(e, events)

