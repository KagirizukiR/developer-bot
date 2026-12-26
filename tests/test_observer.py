import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import observer
from observer import Observer, RURU_ID, DEVELOPER_ID

def msg(cid="100", aid="200", content="hi", bot=False, webhook=None, **kw):
    m = {"id": kw.pop("id", "1"), "channel_id": cid, "content": content,
         "author": {"id": aid, "username": kw.pop("username", "user"), "bot": bot},
         "mentions": kw.pop("mentions", [])}
    if webhook: m["webhook_id"] = webhook
    m.update(kw); return m

class ObserverTest(unittest.TestCase):
    def setUp(self): self.o = Observer()
    def test_duplicate_ruru_suppressed(self):
        a = self.o.observe(msg(aid=RURU_ID, bot=True, content="同じ文だよ", id="1"), now=1000)
        b = self.o.observe(msg(aid=RURU_ID, bot=True, content="同じ文だよ", id="2"), now=1100)
        c = self.o.observe(msg(aid=RURU_ID, bot=True, content="同じ文だよ", id="3"), now=1200)
        self.assertEqual(a, [])
        self.assertEqual([x["kind"] for x in b], ["ruru_duplicate"])
        self.assertNotIn("ruru_duplicate", [x["kind"] for x in c])
    def test_consecutive_and_human_reset_and_atelier_exempt(self):
        kinds = []
        for i in range(3):
            kinds += [x["kind"] for x in self.o.observe(
                msg(aid=RURU_ID, bot=True, content="文%d" % i, id=str(i)), now=1000 + i)]
        self.assertIn("ruru_consecutive", kinds)
        self.o.observe(msg(content="人間"), now=1010)
        self.assertEqual(self.o.consecutive["100"], 0)
        for i in range(4):
            out = self.o.observe(msg(cid=observer.ATELIER_ID, aid=RURU_ID, bot=True,
                                     content="文x%d" % i, id="a%d" % i), now=2000 + i)
            self.assertNotIn("ruru_consecutive", [x["kind"] for x in out])
    def test_identity_anomaly_bot_in_webhook_channel(self):
        out = self.o.observe(msg(cid=observer.DEBUG_ID, aid=RURU_ID, bot=True,
                                 username="るる"), now=1000)
        self.assertEqual([x["kind"] for x in out], ["identity_anomaly"])
        self.assertEqual(out[0]["channel_id"], observer.OPERATION_ID)
        ok = self.o.observe(msg(cid=observer.DEBUG_ID, aid="999", bot=True,
                                webhook="555", username="VLD"), now=1100)
        self.assertEqual(ok, [])
    def test_webhook_impersonating_ruru_in_conversation(self):
        out = self.o.observe(msg(cid="100", aid="999", bot=True, webhook="555",
                                 username="白兎るる"), now=1000)
        self.assertEqual([x["kind"] for x in out], ["webhook_impersonation"])
    def test_tomorrow_weather_webhook_is_home_channel(self):
        # 明日の天気はwebhook配送が正経路（2026-12-26誤検知の再発防止）。
        out = self.o.observe(msg(cid="1586062182628462715", aid="999", bot=True,
                                 webhook="555",
                                 username="白兎るる ( Webhook for Tomorrow )"),
                             now=1000)
        self.assertEqual(out, [])
    def test_own_messages_ignored(self):
        out = self.o.observe(msg(cid=observer.DEBUG_ID, aid=DEVELOPER_ID, bot=True), now=1000)
        self.assertEqual(out, [])
    def test_report_burst_and_stagnation(self):
        out = []
        for i in range(10):
            out += self.o.observe(msg(cid=observer.ERROR_ID, aid="999", bot=True,
                                      webhook="555", id=str(i)), now=1000 + i)
        self.assertIn("report_burst", [x["kind"] for x in out])
        tick = self.o.tick(now=1100)
        self.assertIn("debug_stagnation", [x["kind"] for x in tick])
        self.assertEqual(self.o.tick(now=1200), [])  # suppressed
    def test_library_burst_destination(self):
        out = []
        for i in range(8):
            out += self.o.observe(msg(cid=observer.LIBRARY_DEBUG_ID, aid="999",
                                      bot=True, webhook="555", id=str(i)), now=1000 + i)
        burst = [x for x in out if x["kind"] == "report_burst"]
        self.assertEqual(burst[0]["channel_id"], observer.LIBRARY_DEBUG_ID)
    def test_mention_silence_and_recovery(self):
        # 応答フラグ猶予は5分。299秒では出ず、300秒で出る。
        self.assertEqual(observer.MENTION_SILENCE_SECONDS, 300)
        self.o.observe(msg(mentions=[{"id": RURU_ID}]), now=1000)
        self.assertEqual(self.o.tick(now=1299), [])
        out = self.o.tick(now=1300)
        self.assertEqual([x["kind"] for x in out], ["ruru_mention_silence"])
        self.o.observe(msg(mentions=[{"id": RURU_ID}], id="2"), now=3000)
        self.o.observe(msg(aid=RURU_ID, bot=True, content="返事", id="3"), now=3100)
        self.assertEqual(self.o.tick(now=5000), [])

    def test_mention_silence_queues_pickup_exactly_once(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "unreplied_pickup.json")
            o = Observer(pickup_path=path)
            o.observe(msg(mentions=[{"id": RURU_ID}], id="42"), now=1000)
            o.tick(now=1300)
            with open(path) as fh:
                targets = json.load(fh)["targets"]
            self.assertEqual(list(targets), ["42"])
            self.assertEqual(targets["42"]["kind"],
                             "unreplied_response_flag")
            # 再検知しても同じ対象を重ねて積まない。
            o.observe(msg(mentions=[{"id": RURU_ID}], id="42"), now=2000)
            o.tick(now=2300)
            with open(path) as fh:
                self.assertEqual(len(json.load(fh)["targets"]), 1)

    def test_heart_consecutive_and_webhook_home_exempt(self):
        # 心の中の連続投稿と占い/天気webhook名義は仕様どおりで
        # 警告にしない(本物の沈黙が埋もれるため)。
        for i in range(5):
            out = self.o.observe(
                msg(cid=observer.HEART_ID, aid=RURU_ID, bot=True,
                    content="心%d" % i, id="h%d" % i), now=1000 + i)
            self.assertEqual(out, [])
        for cid in observer.WEBHOOK_HOME_CHANNELS:
            out = self.o.observe(
                msg(cid=cid, aid="999", bot=True, webhook="555",
                    username="白兎るる ( Webhook for Fortune )"),
                now=2000)
            self.assertEqual(out, [])
    def test_global_silence_needs_human_activity(self):
        self.o.observe(msg(aid=RURU_ID, bot=True, content="投稿"), now=1000)
        self.o.observe(msg(content="人間", id="2"), now=1000 + 6 * 3600)
        out = self.o.tick(now=1000 + 6 * 3600 + 60)
        self.assertIn("ruru_global_silence", [x["kind"] for x in out])
    def test_suppression_persists(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "observer.json")
            o1 = Observer(path)
            o1.observe(msg(cid=observer.DEBUG_ID, aid=RURU_ID, bot=True), now=1000)
            o2 = Observer(path)
            out = o2.observe(msg(cid=observer.DEBUG_ID, aid=RURU_ID, bot=True), now=1100)
            self.assertEqual(out, [])

if __name__ == "__main__": unittest.main()

class AtelierWebhookTest(unittest.TestCase):
    def test_atelier_webhook_is_watched_not_impersonation(self):
        o = observer.Observer()
        out = o.observe(msg(cid=observer.ATELIER_ID, aid="999", bot=True,
                            webhook="555", username="るる",
                            content="転送返信だよ"), now=2000)
        self.assertEqual(out, [])
        self.assertEqual(o.last_ruru_at, 2000)
