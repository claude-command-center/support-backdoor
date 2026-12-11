#!/usr/bin/env python3
"""cmdpost warden: the only component that can open a work session.

Three HTTP listeners, on two different Docker networks:

* human API  (edge network)  - reached only through `tailscale serve`, which adds the
  caller's Tailscale identity (Tailscale-User-Login). Starts/stops sessions.
* agent API  (agent network) - reached by the Claude container. Can read the state,
  ask a human for a session, get short-lived SSH certificates while a session is
  active, and append to the audit log. It can never start a session.
* noVNC gate (edge network)  - reached only through `tailscale serve` on :443. Lets an admin
  (same Tailscale identity check as the human API) see the shared browser while a session
  is active, proxying HTTP and the VNC WebSocket to the browser container. No VNC password.

State lives in a tmpfs volume shared read-only with the browser and Claude containers
(session.json). Persistent data (SSH CA, audit log) lives in /data, mounted only here.
Python standard library only.
"""

import argparse
import fcntl
import json
import os
import re
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RUN_DIR = Path(os.environ.get("WARDEN_RUN_DIR", "/run/cmdpost"))
DATA_DIR = Path(os.environ.get("WARDEN_DATA_DIR", "/data"))
STATE_FILE = RUN_DIR / "session.json"
LOCK_FILE = RUN_DIR / ".lock"
CA_KEY = DATA_DIR / "ca" / "cmdpost_ca"
AUDIT_FILE = DATA_DIR / "audit" / "audit.jsonl"
AUDIT_MAX_BYTES = 50 * 1024 * 1024
AUDIT_MAX_RECORD = 16 * 1024
UI_FILE = Path(__file__).with_name("ui.html")

NAME = os.environ.get("CMDPOST_NAME", "cmdpost")
TTL_HOURS = float(os.environ.get("CMDPOST_TTL_HOURS", "4"))
ADMINS = {a.strip().lower() for a in os.environ.get("CMDPOST_ADMINS", "").split(",") if a.strip()}
PRINCIPALS = [p.strip() for p in os.environ.get("CMDPOST_SSH_PRINCIPALS", "").split(",") if p.strip()]
PROXY_IP = os.environ.get("WARDEN_PROXY_IP", "")  # tailscale container on the edge network
HUMAN_BIND = os.environ.get("WARDEN_HUMAN_BIND", "127.0.0.1:8091")
AGENT_BIND = os.environ.get("WARDEN_AGENT_BIND", "127.0.0.1:8090")
VNC_BIND = os.environ.get("WARDEN_VNC_BIND", "")            # noVNC gate (edge network)
VNC_UPSTREAM = os.environ.get("WARDEN_VNC_UPSTREAM", "")    # browser websockify host:port
BROWSER_PORT = os.environ.get("CMDPOST_BROWSER_PORT", "443")
WARDEN_PORT = os.environ.get("CMDPOST_WARDEN_PORT", "8443")

MOBILE_RE = re.compile(r"Mobi|Android|iPhone|iPod")
VIEWPORT_RE = re.compile(rb'<meta name="viewport"[^>]*>')
PUBKEY_RE = re.compile(r"^(ssh-ed25519|ecdsa-sha2-nistp(256|384|521)|ssh-rsa) [A-Za-z0-9+/=]{40,1200}( [^\n]{0,200})?$")
PRINCIPAL_RE = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}$", re.I)

_lock = threading.Lock()


# ---------------------------------------------------------------- state + audit

class Locked:
    """Process + thread lock, so `warden ctl` and the server never interleave writes."""

    def __enter__(self):
        _lock.acquire()
        RUN_DIR.mkdir(parents=True, exist_ok=True)
        self.fh = open(LOCK_FILE, "a")
        fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()
        _lock.release()


def now():
    return time.time()


def blank_state():
    return {"name": NAME, "active": False, "started_at": None, "expires_at": None,
            "by": None, "request": None, "public_host": None, "updated_at": now()}


def read_state():
    try:
        st = json.loads(STATE_FILE.read_text())
    except (FileNotFoundError, ValueError):
        st = blank_state()
    for k, v in blank_state().items():
        st.setdefault(k, v)
    return st


def write_state(st):
    st["updated_at"] = now()
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    os.chmod(tmp, 0o644)  # readable by browser/claude containers (mounted read-only there)
    os.replace(tmp, STATE_FILE)


def audit(src, event, **data):
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "box": NAME, "src": src, "event": event, **data}
    line = json.dumps(rec, default=str)
    if len(line) > AUDIT_MAX_RECORD:
        line = json.dumps({**{k: rec[k] for k in ("ts", "box", "src", "event")},
                           "truncated": True, "data": line[:AUDIT_MAX_RECORD - 200]})
    AUDIT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        if AUDIT_FILE.exists() and AUDIT_FILE.stat().st_size > AUDIT_MAX_BYTES:
            os.replace(AUDIT_FILE, AUDIT_FILE.with_suffix(".jsonl.1"))
        with open(AUDIT_FILE, "a") as fh:
            fh.write(line + "\n")


def expire_if_due(st):
    """Returns True if the state changed (session expired)."""
    if st["active"] and st["expires_at"] and now() >= st["expires_at"]:
        st.update(active=False, started_at=None, expires_at=None, by=None)
        return True
    return False


def public_view(st):
    left = max(0, int(st["expires_at"] - now())) if st["active"] and st["expires_at"] else 0
    host = st.get("public_host")
    return {
        "name": st["name"], "active": st["active"], "by": st["by"],
        "started_at": st["started_at"], "expires_at": st["expires_at"], "seconds_left": left,
        "request": st["request"], "max_hours": TTL_HOURS,
        "browser_url": f"https://{host}" + ("" if BROWSER_PORT == "443" else f":{BROWSER_PORT}") if host else None,
        "warden_url": f"https://{host}:{WARDEN_PORT}" if host else None,
        "ssh_principals": PRINCIPALS,
    }


def start_session(by, hours=None):
    hours = TTL_HOURS if hours is None else max(0.25, min(float(hours), TTL_HOURS))
    with Locked():
        st = read_state()
        st.update(active=True, started_at=now(), expires_at=now() + hours * 3600, by=by, request=None)
        write_state(st)
    audit("human", "session_start", by=by, hours=hours)
    return st


def stop_session(by, reason="stopped"):
    with Locked():
        st = read_state()
        was = st["active"]
        st.update(active=False, started_at=None, expires_at=None, by=None)
        write_state(st)
    if was:
        audit("human" if by != "warden" else "warden", "session_stop", by=by, reason=reason)
    return st


def reaper():
    while True:
        try:
            with Locked():
                st = read_state()
                changed = expire_if_due(st)
                if changed:
                    write_state(st)
            if changed:
                audit("warden", "session_expired")
            if KEYS:
                KEYS.sync()
        except Exception as e:  # never let the reaper die
            print(f"reaper: {e}", file=sys.stderr)
        time.sleep(5)


# ---------------------------------------------------------------- SSH CA

def ensure_ca():
    CA_KEY.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(CA_KEY.parent, 0o700)
    if not CA_KEY.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"cmdpost-ca@{NAME}",
                        "-f", str(CA_KEY)], check=True)
        audit("warden", "ssh_ca_created")
    return CA_KEY.with_suffix(".pub").read_text().strip()


def sign_pubkey(pubkey, principals, seconds):
    with tempfile.TemporaryDirectory() as d:
        pk = Path(d) / "key.pub"
        pk.write_text(pubkey.strip() + "\n")
        ident = f"cmdpost-{NAME}-{int(now())}"
        subprocess.run(["ssh-keygen", "-q", "-s", str(CA_KEY), "-I", ident, "-n", ",".join(principals),
                        "-V", f"-60s:+{int(seconds)}s", "-O", "no-x11-forwarding", str(pk)],
                       check=True, capture_output=True)
        cert = (Path(d) / "key-cert.pub").read_text().strip()
    return ident, cert


# ---------------------------------------------------------------- SSH vault
#
# Existing SSH keys "absorbed" into the warden. Private keys live only in /data/vault (this
# container). During a session an ssh-agent holds them (lifetime = time left) and a relay socket
# in a volume shared read-only with Claude lets it USE them without ever reading them. The
# non-secret parts (public keys, ssh config with IdentityFile pointing at the .pub, known_hosts)
# are handed to Claude so `ssh host` just works.

VAULT_DIR = DATA_DIR / "vault" / "ssh"
VAULT_META = VAULT_DIR / "vault.json"
AGENT_SOCK = Path(os.environ.get("WARDEN_AGENT_SOCK", "/run/cmdpost-agent/agent.sock"))
VAULT_MAX_FILES = 64
VAULT_MAX_FILE = 64 * 1024
CLAUDE_VAULT = os.environ.get("CMDPOST_CLAUDE_VAULT", "/home/agent/.ssh/vault")
KEY_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")
PRIVATE_RE = re.compile(r"-----BEGIN (OPENSSH|RSA|EC|DSA) PRIVATE KEY-----")
# ssh_config keywords that are macOS-only or point at files the box does not have.
CFG_DROP = {"usekeychain", "include", "identityagent", "controlpath", "controlmaster", "controlpersist"}


def _vault_load():
    try:
        return json.loads(VAULT_META.read_text())
    except (FileNotFoundError, ValueError):
        return {"keys": {}, "configs": {}, "known_hosts": [], "gen": 0}


def _vault_save(v):
    VAULT_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(VAULT_DIR, 0o700)
    v["gen"] = int(v.get("gen", 0)) + 1
    tmp = VAULT_META.with_suffix(".tmp")
    tmp.write_text(json.dumps(v, indent=1))
    os.chmod(tmp, 0o600)
    os.replace(tmp, VAULT_META)


def _slug(s, default="key"):
    s = KEY_NAME_RE.sub("-", s).strip("-.")[:48]
    return s or default


def _key_info(text):
    """(pub, fingerprint) of an unencrypted private key, or raises ValueError."""
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "k"
        f.write_text(text if text.endswith("\n") else text + "\n")
        os.chmod(f, 0o600)
        r = subprocess.run(["ssh-keygen", "-y", "-P", "", "-f", str(f)], capture_output=True, text=True)
        if r.returncode != 0:
            err = (r.stderr or "").lower()
            raise ValueError("encrypted with a passphrase" if "passphrase" in err or "incorrect" in err
                             else "not a valid private key")
        pub = r.stdout.strip()
        pf = Path(d) / "k.pub"
        pf.write_text(pub + "\n")
        fp = subprocess.run(["ssh-keygen", "-lf", str(pf)], capture_output=True, text=True, check=True).stdout.split()
    return pub, fp[1], fp[-1].strip("()")


def _rewrite_config(text, idmap):
    """ssh_config for Claude: IdentityFile → the vault .pub (the agent holds the private part)."""
    out = []
    for line in text.splitlines():
        s = line.strip()
        kw = s.split(None, 1)[0].lower() if s and not s.startswith("#") else ""
        kw = kw.split("=", 1)[0]
        if kw == "identityfile":
            path = s.split(None, 1)[1].strip().strip('"') if " " in s else s.split("=", 1)[-1].strip()
            name = idmap.get(Path(path).name)
            indent = line[:len(line) - len(line.lstrip())]
            if name:
                out.append(f"{indent}IdentityFile {CLAUDE_VAULT}/{name}.pub")
                out.append(f"{indent}IdentitiesOnly yes")
            else:
                out.append(f"{indent}# not in the vault: {s}")
        elif kw in CFG_DROP:
            out.append(f"# cmdpost: dropped: {s}")
        else:
            out.append(line)
    return "\n".join(out) + "\n"


def vault_import(files, source, by):
    """files = [{"name": "id_ed25519", "content": "..."}]. Returns a report per file."""
    if not isinstance(files, list) or len(files) > VAULT_MAX_FILES:
        raise ValueError(f"files must be a list of at most {VAULT_MAX_FILES}")
    source = str(source or "unknown")[:200]
    report = []
    with Locked():
        v = _vault_load()
        by_fp = {k["fingerprint"]: n for n, k in v["keys"].items()}
        idmap = {}            # original file name -> vault key name (for this import's configs)
        configs = []
        for f in files:
            name = Path(str((f or {}).get("name") or "")).name
            text = str((f or {}).get("content") or "")
            if not name or len(text.encode()) > VAULT_MAX_FILE:
                report.append({"file": name or "?", "status": "skipped", "why": "no name or too large"})
                continue
            if PRIVATE_RE.search(text):
                try:
                    pub, fp, ktype = _key_info(text)
                except (ValueError, subprocess.CalledProcessError) as e:
                    report.append({"file": name, "status": "skipped", "why": str(e)})
                    continue
                if fp in by_fp:
                    idmap[name] = by_fp[fp]
                    report.append({"file": name, "status": "already", "key": by_fp[fp], "fingerprint": fp})
                    continue
                kname, i = _slug(name), 2
                while kname in v["keys"]:
                    kname, i = f"{_slug(name)}-{i}", i + 1
                (VAULT_DIR / "keys").mkdir(parents=True, exist_ok=True)
                kf = VAULT_DIR / "keys" / kname
                kf.write_text(text if text.endswith("\n") else text + "\n")
                os.chmod(kf, 0o600)
                v["keys"][kname] = {"pub": pub, "fingerprint": fp, "type": ktype,
                                    "comment": " ".join(pub.split()[2:])[:120], "source": f"{source}/{name}",
                                    "added_at": now(), "added_by": by}
                by_fp[fp] = kname
                idmap[name] = kname
                report.append({"file": name, "status": "imported", "key": kname, "fingerprint": fp})
            elif name == "config" or name.endswith(".conf"):
                configs.append((name, text))
            elif name.startswith("known_hosts"):
                lines = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
                have = set(v["known_hosts"])
                new = [ln for ln in lines if ln not in have]
                v["known_hosts"] = (v["known_hosts"] + new)[-5000:]
                report.append({"file": name, "status": "imported", "lines": len(new)})
            else:
                report.append({"file": name, "status": "skipped", "why": "not a private key, config or known_hosts"})
        for name, text in configs:
            cname = _slug(f"{source}-{name}", "config")
            v["configs"][cname] = {"text": _rewrite_config(text, idmap), "source": f"{source}/{name}",
                                   "added_at": now(), "added_by": by}
            report.append({"file": name, "status": "imported", "config": cname})
        _vault_save(v)
    audit("warden", "vault_import", by=by, source=source,
          result=[{k: r.get(k) for k in ("file", "status", "key", "fingerprint")} for r in report])
    return report


def vault_remove(name, by):
    with Locked():
        v = _vault_load()
        if name in v["keys"]:
            fp = v["keys"].pop(name)["fingerprint"]
            (VAULT_DIR / "keys" / name).unlink(missing_ok=True)
        elif name in v["configs"]:
            fp = None
            v["configs"].pop(name)
        else:
            return False
        _vault_save(v)
    audit("human" if not by.startswith("host") else "host", "vault_remove", by=by, name=name, fingerprint=fp)
    return True


def vault_view(full=False):
    """What anyone but the warden may see: never private keys."""
    v = _vault_load()
    keys = [{"name": n, **{k: m[k] for k in ("fingerprint", "type", "comment", "source", "added_at", "added_by")},
             **({"pub": m["pub"]} if full else {})} for n, m in sorted(v["keys"].items())]
    out = {"keys": keys, "configs": [{"name": n, "source": c["source"]} for n, c in sorted(v["configs"].items())],
           "known_hosts": len(v["known_hosts"])}
    if full:
        out["config_text"] = "".join(f"# from {c['source']}\n{c['text']}\n" for _, c in sorted(v["configs"].items()))
        out["known_hosts_text"] = "\n".join(v["known_hosts"]) + ("\n" if v["known_hosts"] else "")
    return out


class KeyAgent:
    """ssh-agent with the vault keys, alive only while a session is active.

    ssh-agent refuses clients with another uid, so Claude talks to a relay socket (AGENT_SOCK,
    world-connectable in a volume mounted read-only in the Claude container) that checks the
    session on every connection and forwards to the private agent socket.
    """

    def __init__(self):
        self.proc = None
        self.dir = Path(tempfile.mkdtemp(prefix="cmdpost-agent-"))
        self.priv = self.dir / "agent.sock"
        self.loaded = None      # (vault gen, expires_at) currently loaded
        self.mu = threading.Lock()

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if self.running():
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc, self.loaded = None, None
        self.priv.unlink(missing_ok=True)

    def sync(self):
        """Match the agent to the session and the vault (called by the reaper every few seconds)."""
        with self.mu:
            st = read_state()
            active = bool(st["active"]) and not expire_if_due(st)
            v = _vault_load()
            if not active or not v["keys"]:
                if self.running():
                    self.stop()
                    audit("warden", "ssh_agent_stopped", reason="session closed" if not active else "vault empty")
                return
            want = (v.get("gen", 0), st["expires_at"])
            if self.running() and self.loaded == want:
                return
            if not self.running():
                self.priv.unlink(missing_ok=True)
                self.proc = subprocess.Popen(["ssh-agent", "-D", "-a", str(self.priv)],
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for _ in range(50):
                    if self.priv.exists():
                        break
                    time.sleep(0.05)
            env = {**os.environ, "SSH_AUTH_SOCK": str(self.priv)}
            subprocess.run(["ssh-add", "-D"], env=env, capture_output=True)
            secs = max(60, int(st["expires_at"] - now()))
            loaded = []
            for n in v["keys"]:
                kf = VAULT_DIR / "keys" / n
                r = subprocess.run(["ssh-add", "-q", "-t", str(secs), str(kf)], env=env, capture_output=True)
                if r.returncode == 0:
                    loaded.append(n)
            self.loaded = want
            audit("warden", "ssh_agent_loaded", keys=loaded, seconds=secs)

    def relay(self):
        AGENT_SOCK.parent.mkdir(parents=True, exist_ok=True)
        AGENT_SOCK.unlink(missing_ok=True)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(AGENT_SOCK))
        os.chmod(AGENT_SOCK, 0o666)   # the Claude container runs as another uid
        srv.listen(16)
        while True:
            conn, _ = srv.accept()
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        try:
            if not session_active() or not self.running():
                return
            up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            up.connect(str(self.priv))
            audit("agent", "ssh_agent_use")
            with up:
                while True:
                    r, _, _ = select.select([conn, up], [], [], 30)
                    if not r:
                        if not session_active():
                            return
                        continue
                    for s_ in r:
                        data = s_.recv(65536)
                        if not data:
                            return
                        (up if s_ is conn else conn).sendall(data)
        except OSError:
            return
        finally:
            conn.close()


KEYS = None   # KeyAgent, created by the server process only (not by `warden ctl`)


# ---------------------------------------------------------------- HTTP

class Base(BaseHTTPRequestHandler):
    server_version = "cmdpost-warden"
    sys_version = ""

    def log_message(self, fmt, *args):
        sys.stderr.write(f"{self.__class__.__name__} {self.client_address[0]} {fmt % args}\n")

    def send_json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def body_json(self, limit=64 * 1024):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError("body too large")
        raw = self.rfile.read(n) if n else b"{}"
        return json.loads(raw or b"{}")


def tailnet_identity(handler):
    """Identity = Tailscale-User-Login header, only trusted from the tailscale proxy."""
    if PROXY_IP and handler.client_address[0] != PROXY_IP:
        return None, "not from the tailnet proxy"
    user = (handler.headers.get("Tailscale-User-Login") or "").strip().lower()
    if not user:
        return None, "no Tailscale identity (tagged devices cannot open sessions)"
    if not ADMINS:
        return None, "no admins configured (CMDPOST_ADMINS)"
    if user not in ADMINS:
        return None, f"{user} is not an admin of this box"
    return user, None


def session_active():
    st = read_state()
    return bool(st["active"]) and not expire_if_due(st)


class HumanHandler(Base):
    """Behind tailscale serve on :8443."""

    def identity(self):
        return tailnet_identity(self)

    def remember_host(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host and host.endswith(".ts.net"):
            with Locked():
                st = read_state()
                if st.get("public_host") != host:
                    st["public_host"] = host
                    write_state(st)

    def do_GET(self):
        user, err = self.identity()
        if self.path in ("/", "/index.html"):
            if err:
                return self.send_json(403, {"error": err})
            self.remember_host()
            body = UI_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/api/state":
            if err:
                return self.send_json(403, {"error": err})
            return self.send_json(200, {**public_view(read_state()), "you": user})
        if self.path == "/api/vault":
            if err:
                return self.send_json(403, {"error": err})
            return self.send_json(200, vault_view())
        self.send_json(404, {"error": "not found"})

    def do_POST(self):
        user, err = self.identity()
        if err:
            return self.send_json(403, {"error": err})
        if self.headers.get("X-Cmdpost") != "1":  # forces a CORS preflight from any other origin
            return self.send_json(400, {"error": "missing X-Cmdpost header"})
        try:
            body = self.body_json()
        except ValueError as e:
            return self.send_json(400, {"error": str(e)})
        if self.path == "/api/session/start":
            st = start_session(user, body.get("hours"))
            return self.send_json(200, public_view(st))
        if self.path == "/api/session/stop":
            st = stop_session(user)
            return self.send_json(200, public_view(st))
        if self.path == "/api/vault/remove":
            if not vault_remove(str(body.get("name") or ""), user):
                return self.send_json(404, {"error": "no such key or config"})
            if KEYS:
                KEYS.sync()
            return self.send_json(200, vault_view())
        if self.path == "/api/request/dismiss":
            with Locked():
                st = read_state()
                st["request"] = None
                write_state(st)
            return self.send_json(200, public_view(st))
        self.send_json(404, {"error": "not found"})


class VncGate(Base):
    """Behind tailscale serve on :443: admin + active session, then a raw proxy to noVNC.

    Every request is checked. Plain HTTP requests are sent upstream with `Connection: close`
    so a kept-alive connection can never carry a later, unchecked request. The WebSocket is
    piped both ways and cut as soon as the session ends.
    """

    def deny(self, code, title, text):
        st = read_state()
        url = public_view(st)["warden_url"] or f"port {WARDEN_PORT}"
        link = f'<a href="{url}">{url}</a>' if url.startswith("https://") else url
        body = (f"<!doctype html><meta name=viewport content='width=device-width'><title>{title}</title>"
                f"<body style='font:16px system-ui;margin:2em;max-width:36em'><h2>{title}</h2>"
                f"<p>{text}</p><p>Warden: {link}</p>").encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def gate(self):
        user, err = tailnet_identity(self)
        if err:
            audit("gate", "vnc_denied", reason=err)
            self.deny(403, "Not allowed", err)
            return None
        if not session_active():
            self.deny(423, "No active session", "Open the warden page and press <b>Start session</b>, then reload.")
            return None
        return user

    def handle_any(self):
        self.close_connection = True
        user = self.gate()
        if not user:
            return
        if self.command == "GET" and self.path == "/":
            self.send_response(302)
            # resize=remote: the remote screen takes the viewer's size (a phone gets a phone-sized
            # desktop, so pages use their mobile layout); the control bar stays hidden at the side.
            self.send_header("Location", "/vnc.html?autoconnect=true&resize=remote&reconnect=true"
                                         "&show_dot=true")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.command == "GET" and self.path.split("?")[0] in ("/vnc.html", "/index.html"):
            return self.send_vnc_page()
        upgrade = "websocket" in (self.headers.get("Upgrade") or "").lower()
        host, port = VNC_UPSTREAM.rsplit(":", 1)
        try:
            up = socket.create_connection((host, int(port)), timeout=10)
        except OSError as e:
            return self.deny(502, "Browser not reachable", str(e))
        drop = {"connection", "keep-alive", "proxy-connection"} if not upgrade else set()
        lines = [f"{self.command} {self.path} HTTP/1.1"]
        for k, v in self.headers.items():
            if k.lower() in drop or k.lower().startswith("tailscale-"):
                continue
            lines.append(f"{k}: {v}")
        if not upgrade:
            lines.append("Connection: close")
        up.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            up.sendall(self.rfile.read(min(n, 1024 * 1024)))
        if upgrade:
            audit("gate", "vnc_open", by=user)
        self.pipe(up, watch_session=upgrade)
        if upgrade:
            audit("gate", "vnc_closed", by=user)

    def send_vnc_page(self):
        """noVNC's page, never cached. On phones it is laid out 500 px wide (the phone scales it to
        fit): Chromium windows can't be narrower than ~500 px, so with resize=remote the remote
        screen a phone asks for is then never narrower than the browser window."""
        import http.client
        host, port = VNC_UPSTREAM.rsplit(":", 1)
        try:
            c = http.client.HTTPConnection(host, int(port), timeout=10)
            c.request("GET", "/vnc.html")
            r = c.getresponse()
            body = r.read()
            c.close()
        except OSError as e:
            return self.deny(502, "Browser not reachable", str(e))
        if r.status != 200:
            return self.deny(502, "Browser not reachable", f"noVNC answered {r.status}")
        if MOBILE_RE.search(self.headers.get("User-Agent") or ""):
            body = VIEWPORT_RE.sub(b'<meta name="viewport" content="width=500, user-scalable=no">', body, count=1)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def pipe(self, up, watch_session):
        down = self.connection
        up.settimeout(None)
        last = time.time()
        try:
            while True:
                r, _, _ = select.select([down, up], [], [], 2)
                for s_ in r:
                    data = s_.recv(65536)
                    if not data:
                        return
                    (up if s_ is down else down).sendall(data)
                if watch_session and time.time() - last > 3:
                    last = time.time()
                    if not session_active():
                        return
        except OSError:
            return
        finally:
            up.close()

    do_GET = do_POST = do_HEAD = handle_any


class AgentHandler(Base):
    """Claude container. Read state, ask for a session, SSH certs while active, audit."""

    def do_GET(self):
        if self.path == "/state":
            return self.send_json(200, public_view(read_state()))
        if self.path == "/ssh/ca.pub":
            return self.send_json(200, {"ca": ensure_ca()})
        if self.path == "/vault/ssh":
            return self.send_json(200, vault_view(full=True))
        self.send_json(404, {"error": "not found"})

    def do_POST(self):
        try:
            body = self.body_json(limit=4 * 1024 * 1024 if self.path == "/vault/ssh/import" else 64 * 1024)
        except ValueError as e:
            return self.send_json(400, {"error": str(e)})
        if self.path == "/session/request":
            reason = str(body.get("reason") or "")[:300]
            with Locked():
                st = read_state()
                st["request"] = {"reason": reason, "at": now()}
                write_state(st)
            audit("agent", "session_requested", reason=reason)
            v = public_view(st)
            return self.send_json(200, {"ok": True, "warden_url": v["warden_url"],
                                        "message": "Ask the human to open the warden page and start a session."})
        if self.path == "/ssh/sign":
            st = read_state()
            if expire_if_due(st) or not st["active"]:
                return self.send_json(403, {"error": "no active session: ask the human to start one"})
            if not PRINCIPALS:
                return self.send_json(403, {"error": "SSH is disabled (CMDPOST_SSH_PRINCIPALS is empty)"})
            pubkey = str(body.get("pubkey") or "").strip()
            if not PUBKEY_RE.match(pubkey):
                return self.send_json(400, {"error": "invalid public key"})
            wanted = body.get("principals") or PRINCIPALS
            if not isinstance(wanted, list) or not all(isinstance(p, str) and PRINCIPAL_RE.match(p) for p in wanted):
                return self.send_json(400, {"error": "invalid principals"})
            bad = [p for p in wanted if p not in PRINCIPALS]
            if bad:
                return self.send_json(403, {"error": f"principals not allowed: {bad}"})
            ensure_ca()
            seconds = st["expires_at"] - now()
            try:
                ident, cert = sign_pubkey(pubkey, wanted, seconds)
            except subprocess.CalledProcessError as e:
                return self.send_json(500, {"error": "signing failed", "detail": e.stderr.decode()[-300:]})
            audit("warden", "ssh_cert_issued", id=ident, principals=wanted, seconds=int(seconds))
            return self.send_json(200, {"cert": cert, "id": ident, "expires_at": st["expires_at"]})
        if self.path == "/vault/ssh/import":
            # Adding keys grants nothing by itself: they can only be USED during a human-started session.
            try:
                report = vault_import(body.get("files"), body.get("source"), "agent")
            except ValueError as e:
                return self.send_json(400, {"error": str(e)})
            if KEYS:
                KEYS.sync()
            return self.send_json(200, {"report": report})
        if self.path == "/audit":
            event = str(body.get("event") or "agent_event")[:64]
            data = body.get("data")
            audit("agent", event, data=data)
            return self.send_json(200, {"ok": True})
        self.send_json(404, {"error": "not found"})


def serve(bind, handler):
    host, port = bind.rsplit(":", 1)
    srv = ThreadingHTTPServer((host, int(port)), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"warden: {handler.__name__} on {bind}", file=sys.stderr)
    return srv


def main_server():
    global KEYS
    ensure_ca()
    KEYS = KeyAgent()
    threading.Thread(target=KEYS.relay, daemon=True).start()
    with Locked():
        st = read_state()
        st["name"] = NAME
        expire_if_due(st)
        write_state(st)
    audit("warden", "warden_start", admins=sorted(ADMINS), ttl_hours=TTL_HOURS, principals=PRINCIPALS)
    serve(HUMAN_BIND, HumanHandler)
    serve(AGENT_BIND, AgentHandler)
    if VNC_BIND and VNC_UPSTREAM:
        serve(VNC_BIND, VncGate)
    reaper()


# ---------------------------------------------------------------- ctl (host side, via docker exec)

def main_ctl(argv):
    p = argparse.ArgumentParser(prog="warden ctl")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("--hours", type=float)
    s.add_argument("--by", default="host")
    sub.add_parser("stop")
    sub.add_parser("status")
    sub.add_parser("ca")
    h = sub.add_parser("set-host")
    h.add_argument("host")
    vi = sub.add_parser("vault-import", help="JSON {files:[{name,content}]} on stdin")
    vi.add_argument("--source", default="host")
    vi.add_argument("--by", default="host")
    sub.add_parser("vault-list")
    vr = sub.add_parser("vault-remove")
    vr.add_argument("name")
    vr.add_argument("--by", default="host")
    a = sub.add_parser("audit")
    a.add_argument("-n", type=int, default=50)
    args = p.parse_args(argv)
    if args.cmd == "start":
        print(json.dumps(public_view(start_session(f"host:{args.by}", args.hours)), indent=1))
    elif args.cmd == "stop":
        print(json.dumps(public_view(stop_session("host")), indent=1))
    elif args.cmd == "status":
        st = read_state()
        expire_if_due(st)
        print(json.dumps(public_view(st), indent=1))
    elif args.cmd == "ca":
        print(ensure_ca())
    elif args.cmd == "set-host":
        with Locked():
            st = read_state()
            st["public_host"] = args.host.strip().rstrip(".")
            write_state(st)
        print(st["public_host"])
    elif args.cmd == "vault-import":
        files = json.load(sys.stdin).get("files")
        print(json.dumps({"report": vault_import(files, args.source, f"host:{args.by}")}, indent=1))
    elif args.cmd == "vault-list":
        print(json.dumps(vault_view(), indent=1))
    elif args.cmd == "vault-remove":
        if not vault_remove(args.name, f"host:{args.by}"):
            sys.exit(f"no such key or config: {args.name}")
        print(json.dumps(vault_view(), indent=1))
    elif args.cmd == "audit":
        if AUDIT_FILE.exists():
            lines = AUDIT_FILE.read_text().splitlines()[-args.n:]
            print("\n".join(lines))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "ctl":
        main_ctl(sys.argv[2:])
    else:
        main_server()
