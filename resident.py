#!/usr/bin/env python3
"""Developer Bot resident: Gateway, all-channel ring buffer, mention/reply
conversation requests, VC presence beside Ruru.

Credential routes (value never logged):
1. DEVELOPER_BOT_TOKEN_FILE: local file mode 0600, raw token or "Bot <token>".
2. custom.discord-developer-bot surrogate for REST; Gateway IDENTIFY uses
   the surrogate only as a diagnostic route because gateway.discord.gg is
   not a registered connector host.
Conversation generation is external: mention/reply -> state/outbox/<id>.json,
hook worker -> state/inbox/<id>.json {"text": ...}, resident posts reply.
"""
import argparse, base64, collections, hashlib, json, os, random, socket, ssl
import struct, sys, threading, time, urllib.error, urllib.parse, urllib.request
import observer as observer_mod

APP_ID = "1582135048587579537"
GUILD_ID = "1449169220716855502"
VC_ID = "1449169222050648169"  # りびんぐ＆寝室
INTENTS = 1 | 128 | 512 | 32768  # guilds, voice states, messages, content
ROOT = os.path.dirname(os.path.abspath(__file__))
STATE = os.environ.get("DEVELOPER_BOT_STATE", os.path.join(ROOT, "state"))
sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")

def now(): return time.strftime("%Y-%m-%dT%H:%M:%S+09:00", time.localtime())
def atomic(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp-%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh: json.dump(obj, fh, ensure_ascii=False)
    os.replace(tmp, path)

def credential():
    """Return (value, source). Value is raw token or hsurr surrogate."""
    path = os.environ.get("DEVELOPER_BOT_TOKEN_FILE", "") or os.path.expanduser(
        "~/.config/developer-bot/token")
    if not os.path.exists(path): path = ""
    if path:
        if os.stat(path).st_mode & 0o077: raise RuntimeError("token file permissions must be 0600")
        value = open(path, encoding="utf-8").read().strip().strip("\"'")
        if value[:4].lower() == "bot ": value = value[4:].strip()
        return value, "token_file"
    from dynamic_credentials import dynamic_credential_entry
    return dynamic_credential_entry("custom.discord-developer-bot")["surrogate"], "surrogate"

def rest(method, path, payload=None):
    value, _ = credential()
    headers = {"Authorization": "Bot " + value, "User-Agent": "Muse-DeveloperBot/1.0",
               "Content-Type": "application/json"}
    req = urllib.request.Request("https://discord.com/api/v10" + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers=headers, method=method)
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a): raise RuntimeError("redirect refused")
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=30) as r:
            body = r.read(); return r.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try: return e.code, json.loads(body)
        except ValueError: return e.code, {"message": body[:200]}

class WebSocket:
    def __init__(self, url):
        p = urllib.parse.urlparse(url); host = p.hostname
        proxy = urllib.parse.urlparse(os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or "")
        if proxy.hostname:
            raw = socket.create_connection((proxy.hostname, proxy.port or 8080), timeout=15)
            lines = ["CONNECT %s:443 HTTP/1.1" % host, "Host: %s:443" % host]
            if proxy.username:
                auth = urllib.parse.unquote(proxy.username) + (":" + urllib.parse.unquote(proxy.password) if proxy.password else "")
                lines.append("Proxy-Authorization: Basic " + base64.b64encode(auth.encode()).decode())
            raw.sendall(("\r\n".join(lines) + "\r\n\r\n").encode()); buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = raw.recv(4096)
                if not chunk: raise ConnectionError("proxy CONNECT closed")
                buf += chunk
            if b" 200 " not in buf.split(b"\r\n")[0]: raise ConnectionError("proxy CONNECT rejected")
        else:
            raw = socket.create_connection((host, 443), timeout=15)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        path = (p.path or "/") + (("?" + p.query) if p.query else "")
        self.sock.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (path, host, key)).encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk: raise ConnectionError("gateway handshake closed")
            buf += chunk
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]: raise ConnectionError("gateway handshake rejected")
        self.sock.settimeout(20); self.lock = threading.Lock()
    def _read(self, n):
        while len(self.buf) < n:
            try: chunk = self.sock.recv(65536)
            except socket.timeout: continue
            if not chunk: raise ConnectionError("gateway closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]; return out
    def send(self, payload, opcode=1):
        data = payload if isinstance(payload, bytes) else json.dumps(payload, separators=(",", ":")).encode()
        mask = os.urandom(4); head = bytearray([0x80 | opcode]); n = len(data)
        if n < 126: head.append(0x80 | n)
        elif n < 65536: head.append(0x80 | 126); head += struct.pack("!H", n)
        else: head.append(0x80 | 127); head += struct.pack("!Q", n)
        head += mask
        with self.lock:
            self.sock.sendall(bytes(head) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))
    def recv(self):
        payload, opcode = b"", None
        while True:
            b0, b1 = self._read(2); fin, op = bool(b0 & 0x80), b0 & 0x0F; n = b1 & 0x7F
            if n == 126: n = struct.unpack("!H", self._read(2))[0]
            elif n == 127: n = struct.unpack("!Q", self._read(8))[0]
            if b1 & 0x80: self._read(4)
            data = self._read(n) if n else b""
            if op == 9: self.send(data, 10); continue
            if op == 8:
                code = struct.unpack("!H", data[:2])[0] if len(data) >= 2 else 1006
                raise ConnectionError("gateway close %d" % code)
            if opcode is None: opcode = op
            payload += data
            if fin: return json.loads(payload.decode("utf-8", "replace"))
    def close(self):
        try: self.send(b"", 8)
        except OSError: pass
        try: self.sock.close()
        except OSError: pass

class Resident:
    def __init__(self):
        self.bot_id = APP_ID; self.seq = None; self.session = None
        self.rings = collections.defaultdict(lambda: collections.deque(maxlen=50))
        self.stop = threading.Event(); self.ws = None
        # Mechanical all-channel observation, separate from conversation
        # generation: hashes/counts only, no LLM message reading.
        self.observer = observer_mod.Observer(os.path.join(STATE, "observer.json"))
        self.pending_alerts = []; self.last_tick = 0.0
    def health(self, **kw):
        atomic(os.path.join(STATE, "health.json"), {"at": now(), **kw})
    def is_trigger(self, m):
        if (m.get("author") or {}).get("bot"): return False
        if any(str(u.get("id")) == self.bot_id for u in m.get("mentions") or []): return True
        ref = (m.get("referenced_message") or {}).get("author") or {}
        return str(ref.get("id")) == self.bot_id
    def post_alerts(self, alerts):
        self.pending_alerts.extend(alerts)
        remaining = []
        for alert in self.pending_alerts:
            status, data = rest("POST", "/channels/%s/messages" % alert["channel_id"],
                {"content": alert["text"][:1900],
                 "allowed_mentions": {"parse": []}})
            if status in (200, 201):
                with open(os.path.join(STATE, "alerts.jsonl"), "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({**alert, "message_id": data.get("id"),
                                         "at": now()}, ensure_ascii=False) + "\n")
            else:
                remaining.append(alert)
        self.pending_alerts = remaining[-20:]
    def observer_tick(self):
        if time.monotonic() - self.last_tick < 60: return
        self.last_tick = time.monotonic()
        self.post_alerts(self.observer.tick())
    def on_message(self, m):
        self.post_alerts(self.observer.observe(m))
        cid = str(m.get("channel_id") or "")
        item = {"id": m.get("id"), "channel_id": cid, "guild_id": m.get("guild_id"),
                "author_id": (m.get("author") or {}).get("id"),
                "author": (m.get("author") or {}).get("username"),
                "content": m.get("content") or "", "timestamp": m.get("timestamp")}
        self.rings[cid].append(item)
        if not self.is_trigger(m): return
        rid = hashlib.sha256(str(m.get("id")).encode()).hexdigest()[:16]
        atomic(os.path.join(STATE, "outbox", rid + ".json"),
               {"request_id": rid, "kind": "mention_or_reply", "message": item,
                "recent": list(self.rings[cid]), "created_at": now()})
    def post_replies(self):
        inbox = os.path.join(STATE, "inbox"); outbox = os.path.join(STATE, "outbox")
        if not os.path.isdir(inbox): return
        for name in sorted(os.listdir(inbox)):
            if not name.endswith(".json"): continue
            try:
                reply = json.load(open(os.path.join(inbox, name), encoding="utf-8"))
                req = json.load(open(os.path.join(outbox, name), encoding="utf-8"))
            except (OSError, ValueError): continue
            text = str(reply.get("text") or "").strip()
            if not text: continue
            msg = req["message"]
            status, data = rest("POST", "/channels/%s/messages" % msg["channel_id"],
                {"content": text[:1900], "message_reference": {"message_id": msg["id"]},
                 "allowed_mentions": {"replied_user": False}})
            atomic(os.path.join(STATE, "done", name),
                   {"request_id": req["request_id"], "status": status,
                    "message_id": data.get("id"), "at": now()})
            os.unlink(os.path.join(inbox, name)); os.unlink(os.path.join(outbox, name))
    def run_once(self):
        status, gw = rest("GET", "/gateway/bot")
        if status != 200: raise RuntimeError("gateway/bot HTTP %s" % status)
        self.ws = WebSocket(gw["url"] + "?v=10&encoding=json")
        hello = self.ws.recv(); interval = hello["d"]["heartbeat_interval"] / 1000.0
        value, source = credential()
        self.ws.send({"op": 2, "d": {"token": value, "intents": INTENTS,
            "properties": {"os": "linux", "browser": "muse-developer-bot", "device": "muse-developer-bot"},
            "presence": {"status": "online", "afk": False, "activities": []}}})
        last_hb = 0.0
        while not self.stop.is_set():
            if time.monotonic() - last_hb >= interval:
                self.ws.send({"op": 1, "d": self.seq}); last_hb = time.monotonic()
            self.ws.sock.settimeout(min(5.0, interval))
            try: packet = self.ws.recv()
            except socket.timeout:
                self.post_replies(); self.observer_tick(); continue
            if packet.get("s") is not None: self.seq = packet["s"]
            op, typ, data = packet.get("op"), packet.get("t"), packet.get("d") or {}
            if op == 1: self.ws.send({"op": 1, "d": self.seq})
            elif op == 7: raise ConnectionError("gateway reconnect requested")
            elif op == 9: raise ConnectionError("gateway invalid session")
            elif typ == "READY":
                self.bot_id = str((data.get("user") or {}).get("id") or APP_ID)
                self.session = data.get("session_id")
                self.ws.send({"op": 4, "d": {"guild_id": GUILD_ID, "channel_id": VC_ID,
                                               "self_mute": True, "self_deaf": False}})
                self.health(connected=True, bot_id=self.bot_id, vc_channel_id=VC_ID,
                            credential_source=source, observer=True,
                            observed_channels=len(self.observer.channels))
            elif typ == "MESSAGE_CREATE": self.on_message(data)
            elif typ == "GUILD_CREATE":
                self.observer.register_channels(data.get("channels"))
            elif typ in ("CHANNEL_CREATE", "CHANNEL_UPDATE", "THREAD_CREATE",
                         "THREAD_UPDATE"):
                self.observer.register_channels([data])
            self.post_replies(); self.observer_tick()
    def run(self):
        delay = 5
        while not self.stop.is_set():
            try: self.run_once(); delay = 5
            except Exception as exc:
                self.health(connected=False, error="%s: %s" % (type(exc).__name__, exc))
                if "close 4004" in str(exc) or "HTTP 401" in str(exc):
                    raise SystemExit("authentication failed; fix credential route before restart")
                time.sleep(delay + random.random() * 3); delay = min(60, delay * 2)
            finally:
                if self.ws: self.ws.close()

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["check", "run", "reply", "sync-token"])
    ap.add_argument("--request"); ap.add_argument("--text")
    args = ap.parse_args()
    if args.cmd == "sync-token":
        import token_transfer
        result = token_transfer.sync()
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["ok"] else 1
    if args.cmd == "check":
        status, data = rest("GET", "/users/@me")
        print(json.dumps({"ok": status == 200, "status": status,
                          "id": data.get("id"), "username": data.get("username"),
                          "error": data.get("message")}, ensure_ascii=False))
        return 0 if status == 200 else 1
    if args.cmd == "reply":
        if not args.request or not args.text: ap.error("reply needs --request and --text")
        atomic(os.path.join(STATE, "inbox", args.request + ".json"), {"text": args.text})
        print(json.dumps({"ok": True, "request_id": args.request})); return 0
    import token_transfer
    try:
        result = token_transfer.sync()
        print(json.dumps({"token_sync": result}, ensure_ascii=False), flush=True)
    except Exception as exc:
        print(json.dumps({"token_sync_error": type(exc).__name__}), flush=True)
    status, data = rest("GET", "/users/@me")
    print(json.dumps({"check_status": status, "id": data.get("id"),
                      "username": data.get("username")}, ensure_ascii=False), flush=True)
    if status != 200: return 1
    Resident().run(); return 0

if __name__ == "__main__": sys.exit(main())
