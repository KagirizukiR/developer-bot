#!/usr/bin/env python3
"""Mechanical all-channel observer for the developer bot.

No LLM reads messages here.  Gateway events are reduced to hashes, counts,
timestamps and identity flags; only anomaly summaries leave this module.
Conversation generation stays in the separate mention/reply hook path.
"""
import collections, hashlib, json, os, re, time

RURU_ID = "1577177701490499645"
DEVELOPER_ID = "1582135048587579537"
ATELIER_ID = "1580522830187987026"

# Internal report channels are webhook-delivered by design.  A bot/human
# post there (other than this developer bot's own alert) is an identity
# anomaly worth surfacing early.
WEBHOOK_CHANNELS = {
    "1582022265351180339": "error",
    "1582022140381765672": "debug",
    "1582023406520639598": "library_debug",
    "1582026708528406589": "operation",
    "1582022503545577554": "feedback",
    "1582022990537826355": "agent_report",
    "1578893379603931378": "management",
}
OPERATION_ID = "1582026708528406589"
DEBUG_ID = "1582022140381765672"
LIBRARY_DEBUG_ID = "1582023406520639598"
ERROR_ID = "1582022265351180339"

# Burst thresholds: (window seconds, count) per report category.  These are
# stagnation *signs*, not bans: crossing one emits a single suppressed alert.
BURSTS = {"error": (600, 10), "debug": (600, 20), "library_debug": (600, 8)}
SUPPRESS_SECONDS = 3600
DUPLICATE_WINDOW = 600
CONSECUTIVE_LIMIT = 3          # Ruru posts in one channel, no human between
# 応答フラグ(メンション/返信)は5分無返信で異常(2026-12-23
# あ〜る確定)。旧1200秒は仕様の4倍遅く、警告が出た時点で
# 既に20分沈黙していた(2026-12-25 01:51実測)。
MENTION_SILENCE_SECONDS = 300
# 自系統channel: 心の中は感情・心情・自由意志の連続投稿が
# 仕様そのもので、連続2件制限の対象外。占い/天気/ノートは
# webhook名義が正経路。どちらも警告にすると本物の沈黙が
# 埋もれる(2026-12-25実測: 直近24h警告36件中35件がこの2種)。
HEART_ID = "1581313968960573661"
WEBHOOK_HOME_CHANNELS = {
    "1578509719528677387",  # るるのうらない
    "1580722270513401996",  # 天気予報
    "1586062182628462715",  # 明日の天気（DISCORD_WEBHOOK_URL_TOMORROWが正経路）
    "1578822265477275900",  # ノート
}
CONSECUTIVE_EXEMPT = {ATELIER_ID, HEART_ID}
GLOBAL_SILENCE_SECONDS = 6 * 3600
HUMAN_ACTIVITY_WINDOW = 3600


def _hash(text):
    norm = re.sub(r"\s+", " ", str(text or "")).strip().lower()
    norm = re.sub(r"<@!?\d+>", "@mention", norm)
    norm = re.sub(r"\d{4,}|\d{1,2}:\d{2}(:\d{2})?", "#", norm)
    return hashlib.sha256(norm.encode()).hexdigest()[:16] if norm else ""


class Observer:
    """Stateful mechanical detector.  observe()/tick() return alert dicts:
    {kind, channel_id (destination), text, fingerprint}."""

    def __init__(self, state_path=None, pickup_path=None):
        self.state_path = state_path
        # 沈黙検知の拾い直し入口(gateway側 unreplied_pickup.json)。
        # 警告投稿で終わらせず、対象IDを機械的に渡す。
        self.pickup_path = pickup_path
        self.channels = {}                       # id -> {name,parent_id}
        self.recent_hashes = collections.deque()  # (ts, author, channel, hash, msg_id)
        self.consecutive = collections.Counter()  # channel -> Ruru streak
        self.category_events = {k: collections.deque() for k in BURSTS}
        self.pending_ruru = {}                   # msg_id -> (channel, ts)
        self.last_ruru_at = None
        self.last_human_at = None
        self.started_at = time.time()
        self.suppressed = {}                     # fingerprint -> last alert ts
        self.counts = collections.Counter()
        self._load()

    # -- persistence (hashes/counts only, never message bodies) ----------
    def _load(self):
        if not self.state_path:
            return
        try:
            with open(self.state_path, encoding="utf-8") as fh: data = json.load(fh)
        except (OSError, ValueError):
            return
        self.suppressed = {k: float(v) for k, v in (data.get("suppressed") or {}).items()}
        self.last_ruru_at = data.get("last_ruru_at")
        self.channels = data.get("channels") or {}

    def _save(self):
        if not self.state_path:
            return
        os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
        tmp = self.state_path + ".tmp-%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"suppressed": self.suppressed,
                       "last_ruru_at": self.last_ruru_at,
                       "channels": self.channels}, fh, ensure_ascii=False)
        os.replace(tmp, self.state_path)

    # -- channel registry --------------------------------------------------
    def register_channels(self, channels):
        for ch in channels or []:
            cid = str(ch.get("id") or "")
            if cid:
                self.channels[cid] = {"name": ch.get("name"),
                                      "parent_id": ch.get("parent_id")}
        self._save()

    def channel_label(self, cid):
        name = (self.channels.get(str(cid)) or {}).get("name")
        return "#%s" % name if name else "<#%s>" % cid

    # -- alert plumbing ----------------------------------------------------
    def _alert(self, alerts, kind, dest, fingerprint, text, now):
        last = self.suppressed.get(fingerprint)
        if last is not None and now - last < SUPPRESS_SECONDS:
            return
        self.suppressed[fingerprint] = now
        alerts.append({"kind": kind, "channel_id": dest,
                       "fingerprint": fingerprint, "text": text})
        self._save()

    # -- main entry --------------------------------------------------------
    def observe(self, m, now=None):
        now = time.time() if now is None else now
        alerts = []
        cid = str(m.get("channel_id") or "")
        author = m.get("author") or {}
        aid = str(author.get("id") or "")
        is_bot = bool(author.get("bot"))
        webhook_id = m.get("webhook_id")
        content = m.get("content") or ""
        self.counts["messages"] += 1
        if aid == DEVELOPER_ID:
            return alerts  # own alerts/replies never feed the detector

        category = WEBHOOK_CHANNELS.get(cid)
        if category:
            self._observe_report_channel(alerts, category, cid, aid, is_bot,
                                         webhook_id, author, now)
        if aid == RURU_ID and not webhook_id:
            self._observe_ruru(alerts, cid, content, m, now)
        elif cid == ATELIER_ID and webhook_id:
            # 2026-12-26 あ〜る指示: アトリエのwebhookは見る仕様。
            # 転送返信等のwebhook投稿も会話として観測対象にし、
            # 名義異常として扱わない。るる名義なら活動時刻も更新する。
            if "るる" in str(author.get("username") or ""):
                self.last_ruru_at = now
        elif webhook_id and "るる" in str(author.get("username") or "") \
                and not category and cid not in WEBHOOK_HOME_CHANNELS:
            # Webhook wearing Ruru's name outside webhook report channels.
            self._alert(alerts, "webhook_impersonation", OPERATION_ID,
                        "webhook-ruru:%s" % cid,
                        "⚠️ 開発者Bot観測: %s でwebhook名義「%s」の投稿を検知。"
                        "るるの会話投稿はbot名義のはずで、名義異常の可能性。"
                        % (self.channel_label(cid), author.get("username")), now)
        if not is_bot and not webhook_id:
            self.last_human_at = now
            self.consecutive[cid] = 0
            mentions = {str(u.get("id")) for u in m.get("mentions") or []}
            ref_author = str(((m.get("referenced_message") or {})
                              .get("author") or {}).get("id") or "")
            if RURU_ID in mentions or ref_author == RURU_ID:
                mid = str(m.get("id") or "")
                if mid:
                    self.pending_ruru.setdefault(mid, (cid, now))
        self._prune(now)
        return alerts

    def _observe_report_channel(self, alerts, category, cid, aid, is_bot,
                                webhook_id, author, now):
        if not webhook_id:
            who = "bot" if is_bot else "人間"
            self._alert(alerts, "identity_anomaly", OPERATION_ID,
                        "identity:%s:%s" % (category, aid),
                        "⚠️ 開発者Bot観測: %s（%s）に%s名義「%s」の投稿。"
                        "このchannelはwebhook名義が正経路で、bot代替・手動経路の"
                        "混入が疑われる。" % (self.channel_label(cid), category,
                                               who, author.get("username")), now)
            return
        if category in BURSTS:
            events = self.category_events[category]
            events.append(now)
            window, limit = BURSTS[category]
            recent = [t for t in events if now - t <= window]
            if len(recent) >= limit:
                dest = LIBRARY_DEBUG_ID if category == "library_debug" else OPERATION_ID
                self._alert(alerts, "report_burst", dest,
                            "burst:%s" % category,
                            "⚠️ 開発者Bot観測: %s 報告が%d分で%d件。"
                            "滞留・再駆動・重複配送の兆候として早めに確認を。"
                            % (category, window // 60, len(recent)), now)

    def _observe_ruru(self, alerts, cid, content, m, now):
        self.last_ruru_at = now
        for mid in [k for k, (c, _t) in self.pending_ruru.items()
                    if c == cid]:
            del self.pending_ruru[mid]
        self.consecutive[cid] += 1
        if cid not in CONSECUTIVE_EXEMPT and self.consecutive[cid] >= CONSECUTIVE_LIMIT:
            self._alert(alerts, "ruru_consecutive", OPERATION_ID,
                        "consecutive:%s" % cid,
                        "⚠️ 開発者Bot観測: %s でるるが人間投稿を挟まず%d件連続投稿。"
                        "連続2件制限の逸脱か、応答系の集中か確認を。"
                        % (self.channel_label(cid), self.consecutive[cid]), now)
        digest = _hash(content)
        if digest:
            for ts, aid, ocid, odigest, oid in self.recent_hashes:
                if aid == RURU_ID and odigest == digest \
                        and now - ts <= DUPLICATE_WINDOW and oid != m.get("id"):
                    self._alert(alerts, "ruru_duplicate", OPERATION_ID,
                                "duplicate:%s:%s" % (cid, digest),
                                "⚠️ 開発者Bot観測: るるの同一内容投稿を%d分以内に"
                                "再検知（%s）。二重投稿・再配送の可能性。"
                                % (DUPLICATE_WINDOW // 60,
                                   self.channel_label(cid)), now)
                    break
            self.recent_hashes.append((now, RURU_ID, cid, digest, m.get("id")))

    def _queue_pickup(self, mid, now):
        """沈黙対象をgatewayの拾い直し入口へ冪等に積む。

        同一対象は1件だけ保持し、既存分は増やさない
        (exactly-once)。失敗しても警告自体は止めない。"""
        if not self.pickup_path:
            return
        try:
            try:
                with open(self.pickup_path, encoding="utf-8") as fh:
                    cur = json.load(fh)
            except (OSError, ValueError):
                cur = {}
            entries = cur.get("targets") if isinstance(cur, dict) else None
            if not isinstance(entries, dict):
                entries = {}
            if str(mid) in entries:
                return
            entries[str(mid)] = {"detected_epoch": float(now),
                                 "attempts": 0,
                                 "kind": "unreplied_response_flag"}
            os.makedirs(os.path.dirname(self.pickup_path), exist_ok=True)
            tmp = self.pickup_path + ".tmp-%d" % os.getpid()
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"targets": entries}, fh, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.pickup_path)
        except OSError:
            pass

    def tick(self, now=None):
        """Periodic silence / stagnation checks; call about once a minute."""
        now = time.time() if now is None else now
        alerts = []
        for mid, (cid, since) in list(self.pending_ruru.items()):
            if now - since >= MENTION_SILENCE_SECONDS:
                self._alert(alerts, "ruru_mention_silence", OPERATION_ID,
                            "mention-silence:%s" % mid,
                            "⚠️ 開発者Bot観測: %s でるるへのメンション／返信から"
                            "%d分、るるの投稿がない。拾い直しへ接続した。"
                            % (self.channel_label(cid),
                               int((now - since) // 60)), now)
                self._queue_pickup(mid, now)
                del self.pending_ruru[mid]
        if self.last_ruru_at and self.last_human_at \
                and now - self.last_ruru_at >= GLOBAL_SILENCE_SECONDS \
                and now - self.last_human_at <= HUMAN_ACTIVITY_WINDOW:
            self._alert(alerts, "ruru_global_silence", OPERATION_ID,
                        "global-silence:%d" % int(self.last_ruru_at),
                        "⚠️ 開発者Bot観測: 人間の活動があるのに、るるの投稿が"
                        "%d時間ない。全体沈黙の兆候。"
                        % int((now - self.last_ruru_at) // 3600), now)
        # Errors accumulating with no debug follow-through = stagnation sign.
        err = [t for t in self.category_events["error"] if now - t <= 1800]
        dbg = [t for t in self.category_events["debug"] if now - t <= 1800]
        lib = [t for t in self.category_events["library_debug"] if now - t <= 1800]
        if len(err) >= 5 and not dbg and not lib:
            self._alert(alerts, "debug_stagnation", DEBUG_ID,
                        "debug-stagnation:%d" % int(err[0]),
                        "⚠️ 開発者Bot観測: 30分でerror %d件に対しdebug／"
                        "library_debugの追随が0件。診断→デバッグ滞留の兆候。"
                        % len(err), now)
        self._prune(now)
        return alerts

    def _prune(self, now):
        while self.recent_hashes and now - self.recent_hashes[0][0] > DUPLICATE_WINDOW:
            self.recent_hashes.popleft()
        for events in self.category_events.values():
            while events and now - events[0] > 1800:
                events.popleft()
        self.suppressed = {k: v for k, v in self.suppressed.items()
                           if now - v < SUPPRESS_SECONDS * 24}
