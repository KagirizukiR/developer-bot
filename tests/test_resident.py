import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import resident

class TriggerTest(unittest.TestCase):
    def setUp(self):
        self.r = resident.Resident(); self.r.bot_id = "999"
        self.tmp = tempfile.TemporaryDirectory(); resident.STATE = self.tmp.name
    def tearDown(self): self.tmp.cleanup()
    def msg(self, **kw):
        m = {"id": "1", "channel_id": "2", "guild_id": "3",
             "author": {"id": "4", "username": "a"}, "content": "hi", "mentions": []}
        m.update(kw); return m
    def test_plain_message_only_ring_buffered(self):
        self.r.on_message(self.msg())
        self.assertEqual(len(self.r.rings["2"]), 1)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "outbox")))
    def test_mention_creates_request_with_recent(self):
        self.r.on_message(self.msg(id="0", content="before"))
        self.r.on_message(self.msg(mentions=[{"id": "999"}]))
        files = os.listdir(os.path.join(self.tmp.name, "outbox"))
        self.assertEqual(len(files), 1)
        req = json.load(open(os.path.join(self.tmp.name, "outbox", files[0])))
        self.assertEqual([x["content"] for x in req["recent"]], ["before", "hi"])
    def test_reply_and_bot_exclusion(self):
        self.assertTrue(self.r.is_trigger(self.msg(referenced_message={"author": {"id": "999"}})))
        self.assertFalse(self.r.is_trigger(self.msg(author={"id": "5", "bot": True},
                                                    mentions=[{"id": "999"}])))
    def test_intents_and_vc(self):
        self.assertEqual(resident.INTENTS, 33409)
        self.assertEqual(resident.VC_ID, "1449169222050648169")

if __name__ == "__main__": unittest.main()
