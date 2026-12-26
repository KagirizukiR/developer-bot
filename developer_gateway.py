#!/usr/bin/env python3
"""Developer Bot single egress + Gateway resident.

Credential ownership: ~/.config/developer-bot/token (0600), installed only
from this repo's encrypted token-transfer blob with the local transfer key.
Runtime uses no git and no ruru-repo files; wake sources stay minimal
(mention/reply + atelier free participation via the developer-bot hook).
No credential value is logged or returned. Conversation generation is via
inbox/outbox files consumed by the developer-bot hook; this process only
receives, records recent context mechanically, and sends approved outbox
intents. It joins the living/bedroom VC muted/deafened beside Ruru.
"""
import argparse, base64, hashlib, json, os, subprocess, sys, time
import urllib.error, urllib.parse, urllib.request
from pathlib import Path

HOME = Path.home()
CFG = HOME / ".config/developer-bot"
STATE = HOME / ".local/state/developer-bot"
HERE = Path(__file__).resolve().parent  # this repo is the bot's only home
APP_ID = "1582135048587579537"
GUILD_ID = "1449169220716855502"
VC_ID = "1449169222050648169"
ATELIER_ID = "1580522830187987026"  # 幻覚確率アトリエ: free reply/post
FEEDBACK_ID = "1582022503545577554"  # feedback module channel
OPERATION_ID = "1582026708528406589"  # operation module channel
ATELIER_BOT_COOLDOWN_SECS = 10  # 2026-12-26 あ〜る: 間隔は10秒でいい
REPLY_ENABLED = True  # 2026-12-26 20:44 JST あ〜る指示で再開（短間隔なし・読む量最小・人格プロファイラ定義）
INTENTS = 1 | 2 | 128 | 512 | 1024 | 32768
sys.path.insert(0, str(HERE))
from gateway_transport import GatewayIO, WebSocket  # noqa: E402
import observer as observer_mod  # noqa: E402  mechanical, no LLM reading
OBSERVER = observer_mod.Observer(
    str(STATE / "observer.json"),
    pickup_path=str(HOME / "workspace/goals/discord-auto-posting-for-task-results/hidden_files/responder/gateway/unreplied_pickup.json"))
PENDING_ALERTS = []


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp-{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def normalize(value):
    token = value.decode() if isinstance(value, bytes) else str(value or "")
    token = token.strip().strip("\"'")
    return token[4:].strip() if token[:4].lower() == "bot " else token


def app_match(token):
    try:
        first = token.split(".")[0]
        decoded = base64.urlsafe_b64decode(first + "=" * (-len(first) % 4)).decode()
    except Exception:
        decoded = ""
    return decoded == APP_ID


def install_from_blob():
    blob_path = HERE / "token-transfer/token.bin.b64"
    try:
        raw = blob_path.read_text(encoding="utf-8").strip()
    except OSError:
        return {"ok": False, "reason": "blob_missing"}
    digest = hashlib.sha256(raw.encode()).hexdigest()
    marker = load(STATE / "token_transfer.json", {})
    token_path = CFG / "token"
    if marker.get("installed_digest") == digest and token_path.exists():
        return {"ok": True, "reason": "already_installed", "digest": digest[:12]}
    proc = subprocess.run(
        ["openssl", "pkeyutl", "-decrypt", "-inkey", str(CFG / "transfer-private.pem"),
         "-pkeyopt", "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256",
         "-pkeyopt", "rsa_mgf1_md:sha256"],
        input=base64.b64decode(raw), capture_output=True, timeout=30)
    token = normalize(proc.stdout)
    if proc.returncode or not token:
        return {"ok": False, "reason": "decrypt_failed"}
    if not app_match(token):
        return {"ok": False, "reason": "app_id_mismatch"}
    CFG.mkdir(parents=True, exist_ok=True)
    os.chmod(CFG, 0o700)
    tmp = CFG / f"token.tmp-{os.getpid()}"
    tmp.write_text(token, encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, token_path)
    atomic(STATE / "token_transfer.json",
           {"installed_digest": digest, "installed_at": time.time()})
    return {"ok": True, "reason": "installed", "digest": digest[:12]}


def read_token():
    path = CFG / "token"
    try:
        if path.stat().st_mode & 0o077:
            return ""
        return normalize(path.read_text(encoding="utf-8"))
    except OSError:
        return ""


class Egress:
    """Sole REST egress for the developer bot credential."""

    def __init__(self):
        self._token = read_token()

    def request(self, method, path, payload=None):
        if not self._token:
            raise RuntimeError("credential_missing")
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            "https://discord.com/api/v10" + path, data=data, method=method,
            headers={"Authorization": "Bot " + self._token,
                     "Content-Type": "application/json",
                     "User-Agent": "Muse-DeveloperBot/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read()
                return resp.status, json.loads(body) if body else {}
        except urllib.error.HTTPError as exc:
            body = exc.read()
            try:
                detail = json.loads(body) if body else {}
            except Exception:
                detail = {"message": body[:200].decode("utf-8", "replace")}
            return exc.code, detail

    def check(self):
        status, me = self.request("GET", "/users/@me")
        return {"ok": status == 200, "status": status,
                "id": me.get("id"), "username": me.get("username"),
                "app_id_match": str(me.get("id")) == APP_ID}

    def gateway_url(self):
        status, data = self.request("GET", "/gateway/bot")
        if status != 200:
            raise RuntimeError(f"gateway_bot_http_{status}")
        return data["url"]

    def identify(self, send):
        send({"op": 2, "d": {"token": self._token, "intents": INTENTS,
                              "properties": {"os": "linux", "browser": "muse-developer",
                                             "device": "muse-developer"}}})

    def send_message(self, channel_id, content, reply_to=None, nonce=None):
        payload = {"content": content[:1900],
                   "allowed_mentions": {"parse": [], "replied_user": False}}
        if reply_to:
            payload["message_reference"] = {
                "type": 0, "message_id": str(reply_to),
                "channel_id": str(channel_id), "fail_if_not_exists": False}
        if nonce:
            payload["nonce"] = hashlib.sha256(str(nonce).encode()).hexdigest()[:25]
            payload["enforce_nonce"] = True
        return self.request("POST", f"/channels/{channel_id}/messages", payload)

    def add_reaction(self, channel_id, message_id, emoji):
        encoded = urllib.parse.quote(str(emoji), safe="")
        return self.request(
            "PUT",
            f"/channels/{channel_id}/messages/{message_id}/reactions/{encoded}/@me")


def health(**kw):
    cur = load(STATE / "health.json", {})
    cur.update(kw, updated_at=time.time())
    atomic(STATE / "health.json", cur)


def record_message(data):
    recent = load(STATE / "recent.json", {})
    ch = str(data.get("channel_id") or "")
    author = data.get("author") or {}
    entry = {"id": str(data.get("id") or ""), "channel_id": ch,
             "guild_id": str(data.get("guild_id") or ""),
             "author_id": str(author.get("id") or ""),
             "author": author.get("username"), "bot": bool(author.get("bot")),
             "webhook": bool(data.get("webhook_id")),
             "content": str(data.get("content") or "")[:1000],
             "timestamp": data.get("timestamp"),
             "referenced_message_id": str((data.get("message_reference") or {}).get("message_id") or "")}
    rows = [r for r in recent.get(ch, []) if r.get("id") != entry["id"]]
    rows.append(entry)
    recent[ch] = rows[-50:]
    atomic(STATE / "recent.json", recent)
    return entry


FEEDBACK_WORDS = ("フィードバック", "不具合", "バグ", "直して", "直せ",
                  "おかしい", "壊れ", "エラー", "指摘", "改善", "問題",
                  "動かない", "止まって", "誤検知", "feedback", "bug")


def maybe_feedback(entry):
    """Feedback component: feedback thrown at this bot is recorded
    mechanically and routed as-is to both the feedback and
    operation modules through their existing receive mechanism. Waking
    self-debug is the feedback module's self-debug-activate component,
    not a component on this bot. Ordinary chat/mentions do not pass."""
    content = entry.get("content") or ""
    if not any(w in content.lower() for w in FEEDBACK_WORDS):
        return False
    event = {"at": time.time(), "message_id": entry["id"],
             "channel_id": entry["channel_id"], "author": entry.get("author"),
             "content": content[:500]}
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "feedback_events.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    # Feedback thrown at this bot goes as-is to both the feedback and
    # operation modules (2026-12-26 あ〜る確定), through the existing
    # mechanism: report_transfer.receive(feedback, also=operation),
    # which owns aggregation, knowledge replication, management log and
    # webhook delivery. Direct bot posts into the report channels would
    # bypass that mechanism (and read as identity anomalies), so this
    # component only accesses the modules through their existing API.
    # Each module's self-debug-activate component decides waking.
    _route_feedback_existing(event)
    return True


def _route_feedback_existing(event):
    scripts = HOME / "workspace/vrc-ruru-private/responder/scripts"
    code = (
        "import json,sys; sys.path.insert(0, %r);"
        "import repo_roots, report_transfer;"
        "e=json.load(sys.stdin);"
        "r=report_transfer.receive(repo_roots.DATA_ROOT, 'feedback',"
        " '開発者Bot宛フィードバック',"
        " '投稿者: %%s\\nチャンネル: <#%%s>\\n本文: %%s' %% (e.get('author'), e.get('channel_id'), e.get('content')),"
        " source='開発者Botフィードバックコンポネント', also=('operation',));"
        "print(json.dumps({'path': r.get('path'), 'also': r.get('also_paths')}, ensure_ascii=False))"
    ) % str(scripts)
    try:
        out = subprocess.run([sys.executable, "-c", code],
                             input=json.dumps(event, ensure_ascii=False),
                             capture_output=True, text=True, timeout=60)
        ok = out.returncode == 0
        detail = (out.stdout or out.stderr or "")[-300:]
    except Exception as exc:  # event file above remains the record
        ok, detail = False, "%s: %s" % (type(exc).__name__, exc)
    with open(STATE / "feedback_route.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": time.time(), "ok": ok, "detail": detail,
                             "message_id": event["message_id"]},
                            ensure_ascii=False) + "\n")
    return ok


def maybe_inbox(data, entry):
    if not REPLY_ENABLED:
        return False
    if entry["author_id"] == APP_ID:
        return False
    mentions = {str(m.get("id")) for m in data.get("mentions") or []}
    ref_author = str(((data.get("referenced_message") or {}).get("author") or {}).get("id") or "")
    if APP_ID in mentions or ref_author == APP_ID:
        kind = "mention"
    elif entry["channel_id"] == ATELIER_ID and entry["content"].strip():
        # Atelier is the lounge: Muse may join in without a mention.
        # Humans always wake it; bot-authored triggers are cooled down
        # mechanically so character bots cannot loop it awake.
        kind = "atelier_free"
        if entry["bot"]:
            state_path = STATE / "atelier_free.json"
            state = load(state_path, {})
            last = float(state.get("last_bot_trigger_at") or 0)
            if time.time() - last < ATELIER_BOT_COOLDOWN_SECS:
                # Reply cooldown does not silence reactions (2026-12-26
                # あ〜る: リアクションをもっと積極的に). Bot posts inside
                # the reply cooldown still get a reaction-only trigger,
                # with its own short mechanical cooldown against floods.
                last_r = float(state.get("last_reaction_at") or 0)
                if time.time() - last_r < 2:
                    return False
                state["last_reaction_at"] = time.time()
                atomic(state_path, state)
                kind = "reaction_only"
            else:
                state["last_bot_trigger_at"] = time.time()
                atomic(state_path, state)
    else:
        return False
    if kind == "mention":
        maybe_feedback(entry)
    inbox = STATE / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    path = inbox / f"{entry['id']}.json"
    if path.exists():
        return False
    recent = load(STATE / "recent.json", {}).get(entry["channel_id"], [])
    # Pass only the newest slice since the last trigger (max 50), instead of
    # re-sending the same last-20 every wake. The generation side keeps the
    # earlier slices in its history, so context stays wide without re-reads.
    cursor_path = STATE / "context_cursor.json"
    cursors = load(cursor_path, {})
    last_id = str(cursors.get(entry["channel_id"]) or "0")
    fresh = [r for r in recent if r.get("id", "0").isdigit()
             and int(r["id"]) > int(last_id)][-50:]
    if not fresh:
        fresh = recent[-50:]
    cursors[entry["channel_id"]] = entry["id"]
    atomic(cursor_path, cursors)
    # Read up to the reply-to's reply-to (2026-12-26 あ〜る指示):
    # resolve the parent and grandparent mechanically from the recent
    # record (falling back to the gateway referenced_message object),
    # so generation does not guess what a reply was replying to.
    all_recent = load(STATE / "recent.json", {})
    by_id = {r.get("id"): r for rows in all_recent.values() for r in rows}
    ref_obj = data.get("referenced_message") or {}
    if ref_obj.get("id") and str(ref_obj["id"]) not in by_id:
        by_id[str(ref_obj["id"])] = {
            "id": str(ref_obj["id"]),
            "author": (ref_obj.get("author") or {}).get("username"),
            "content": str(ref_obj.get("content") or "")[:1000],
            "referenced_message_id": str(
                (ref_obj.get("message_reference") or {}).get("message_id") or "")}
    reply_chain = []
    next_id = entry.get("referenced_message_id") or ""
    for _ in range(2):
        parent = by_id.get(next_id)
        if not parent:
            break
        reply_chain.append({"id": parent.get("id"),
                            "author": parent.get("author"),
                            "content": parent.get("content")})
        next_id = parent.get("referenced_message_id") or ""
    atomic(path, {"kind": kind, "message": entry, "recent": fresh,
                  "reply_chain": reply_chain,
                  "received_at": time.time()})
    return True


def post_alerts(egress, alerts):
    PENDING_ALERTS.extend(alerts)
    remaining = []
    for alert in PENDING_ALERTS:
        # Operation component: KIA/observer alerts are operation/debug
        # jurisdiction (2026-12-26 あ〜る是正). They do not go to the
        # feedback module. Waking self-debug is the operation module's
        # self-debug-activate component, not a component on this bot.
        status, body = egress.send_message(alert["channel_id"], alert["text"],
                                           nonce=alert["fingerprint"])
        if status in (200, 201):
            with open(STATE / "alerts.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps({**alert, "message_id": body.get("id"),
                                     "at": time.time()}, ensure_ascii=False) + "\n")
        else:
            remaining.append(alert)
    PENDING_ALERTS[:] = remaining[-20:]


def flush_outbox(egress):
    outbox = STATE / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    for path in sorted(outbox.glob("*.json")):
        if ".tmp" in path.name:  # writer is mid-atomic-rename
            continue
        item = load(path, {})
        if item.get("type") == "reaction":
            if not item.get("channel_id") or not item.get("message_id") or not item.get("emoji"):
                path.rename(path.with_suffix(".bad"))
                continue
            status, body = egress.add_reaction(
                item["channel_id"], item["message_id"], item["emoji"])
            if status in (200, 201, 204):
                atomic(STATE / "last_reaction.json",
                       {"channel_id": item["channel_id"],
                        "message_id": item["message_id"], "emoji": item["emoji"],
                        "status": status, "sent_at": time.time()})
                path.unlink()
            elif status == 429:
                time.sleep(min(float(body.get("retry_after", 2)), 30))
                return
            else:
                atomic(STATE / "last_send_error.json",
                       {"status": status, "error": str(body)[:300], "at": time.time()})
                path.rename(path.with_suffix(".failed"))
            continue
        if not item.get("channel_id") or not item.get("content"):
            path.rename(path.with_suffix(".bad"))
            continue
        status, body = egress.send_message(
            item["channel_id"], item["content"], item.get("reply_to"),
            item.get("nonce") or path.stem)
        if status in (200, 201):
            atomic(STATE / "last_sent.json",
                   {"id": body.get("id"), "channel_id": body.get("channel_id"),
                    "reply_to": item.get("reply_to"), "status": status,
                    "sent_at": time.time()})
            path.unlink()
        elif status == 429:
            time.sleep(min(float(body.get("retry_after", 2)), 30))
            return
        else:
            atomic(STATE / "last_send_error.json",
                   {"status": status, "error": str(body)[:300], "at": time.time()})
            path.rename(path.with_suffix(".failed"))


def _start_inference_queue():
    """Context-free inference queue runs inside this resident process.

    A separate systemd unit under /etc disappeared on VM replacement
    (2026-12-27 measured: bot stopped reacting), while this resident
    service is restored. One process, one recovery path.
    """
    import threading
    from http.server import ThreadingHTTPServer
    import inference_queue
    try:
        server = ThreadingHTTPServer(("127.0.0.1", inference_queue.PORT),
                                     inference_queue.Handler)
    except OSError:
        return  # already serving (standalone unit or previous thread)
    threading.Thread(target=server.serve_forever, daemon=True,
                     name="inference-queue").start()


def run():
    STATE.mkdir(parents=True, exist_ok=True)
    _start_inference_queue()
    backoff = 5
    while True:
        installed = install_from_blob()
        egress = Egress()
        if not egress._token:
            health(connected=False, status=installed["reason"])
            time.sleep(15)
            continue
        check = egress.check()
        health(check_status=check["status"], username=check.get("username"))
        if not check["ok"]:
            health(connected=False, status=f"check_http_{check['status']}")
            time.sleep(30)
            continue
        try:
            url = egress.gateway_url()
            ws = WebSocket(url.rstrip("/") + "/?v=10&encoding=json")
            hello = json.loads(ws.recv())
            interval = hello["d"]["heartbeat_interval"] / 1000
            ws.set_timeout(None)
            egress.identify(ws.send)
            io = GatewayIO(ws, interval, None, None).start()
            health(connected=False, status="identifying", observer=True)
            last_tick = 0.0
            while True:
                flush_outbox(egress)
                if time.monotonic() - last_tick >= 60:
                    last_tick = time.monotonic()
                    post_alerts(egress, OBSERVER.tick())
                packet = io.get(1)
                if packet == "timeout":
                    continue
                if packet is None:
                    raise io.failure() or ConnectionError("gateway io stopped")
                if packet.get("op") != 0:
                    if packet.get("op") in (7, 9):
                        raise ConnectionError(f"gateway op {packet.get('op')}")
                    continue
                event, data = packet.get("t"), packet.get("d") or {}
                if event == "READY":
                    backoff = 5
                    health(connected=True, status="ready",
                           username=(data.get("user") or {}).get("username"),
                           guilds=[g.get("id") for g in data.get("guilds") or []])
                    ws.send({"op": 4, "d": {"guild_id": GUILD_ID,
                                             "channel_id": VC_ID,
                                             "self_mute": True, "self_deaf": True}})
                elif event == "VOICE_STATE_UPDATE":
                    if str(data.get("user_id")) == APP_ID:
                        health(vc_channel_id=data.get("channel_id"),
                               vc_joined=str(data.get("channel_id")) == VC_ID)
                elif event == "MESSAGE_CREATE":
                    post_alerts(egress, OBSERVER.observe(data))
                    entry = record_message(data)
                    if maybe_inbox(data, entry):
                        health(last_inbox_id=entry["id"],
                               observed_messages=OBSERVER.counts["messages"])
                elif event == "GUILD_CREATE":
                    OBSERVER.register_channels(data.get("channels"))
                    health(observed_channels=len(OBSERVER.channels))
                elif event in ("CHANNEL_CREATE", "CHANNEL_UPDATE",
                               "THREAD_CREATE", "THREAD_UPDATE"):
                    OBSERVER.register_channels([data])
        except Exception as exc:
            health(connected=False, status="disconnected",
                   last_error=f"{type(exc).__name__}: {str(exc)[:160]}")
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cmd", choices=["install", "check", "run", "status"])
    args = parser.parse_args()
    if args.cmd == "install":
        print(json.dumps(install_from_blob()))
    elif args.cmd == "check":
        print(json.dumps(install_from_blob()))
        print(json.dumps(Egress().check()))
    elif args.cmd == "status":
        print(json.dumps(load(STATE / "health.json", {}), ensure_ascii=False))
    else:
        run()


if __name__ == "__main__":
    main()
