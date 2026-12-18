import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from iotracker import iolist, ladder, proto               # noqa: E402
from iotracker.groups import fmt_addr, group_of, parse_addr  # noqa: E402
from iotracker.state import Tracker                       # noqa: E402

LST = os.path.join(os.path.dirname(__file__), "..", "..", "controller_data", "CIOPRG.LST")


class LadderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.refs = ladder.parse(LST)

    def test_bmov_ignored(self):
        # BMOV #20090,492,#00010 / #10010,492,#30090 / #60110,2,#40250 only
        for a in (20090, 10, 30090, 60110, 40250):
            self.assertNotIn(a, self.refs, fmt_addr(a))

    def test_byte_ops_expand(self):
        for a in range(30010, 30018):          # GSTR #30010
            self.assertIn(a, self.refs)
        for a in range(60130, 60138):          # WAND 64,#60130,M110
            self.assertIn(a, self.refs)
        for a in range(79990, 79998):          # MOV M108,#79990
            self.assertIn(a, self.refs)

    def test_known_restart_signals(self):
        for a in (60131, 60133, 79984, 79985, 41140, 41200, 79931, 20010, 20070, 25125, 25105):
            self.assertIn(a, self.refs, fmt_addr(a))
        self.assertTrue(self.refs[79984].driven)
        self.assertFalse(self.refs[20010].driven)

    def test_alarm_text_not_parsed(self):
        last_line = max(n for r in self.refs.values() for n, _t in r.lines)
        self.assertLess(last_line, 2316)       # //ALARM1 starts at 2316

    def test_all_readable(self):
        for a in self.refs:
            self.assertIsNotNone(group_of(a), a)


class GroupsTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_addr("#00010"), 10)
        self.assertEqual(parse_addr("35107"), 35107)
        self.assertEqual(parse_addr("M112"), 1000112)
        self.assertIsNone(parse_addr("20018"))     # bit 8 does not exist
        self.assertIsNone(parse_addr("M600"))
        self.assertIsNone(parse_addr("abc"))
        self.assertEqual(fmt_addr(1000112), "M112")
        self.assertEqual(group_of(25125), "ext_in")
        self.assertEqual(group_of(35107), "ext_out")


class IoListTest(unittest.TestCase):
    def test_parse(self):
        text = ("; arc overlap signals\n"
                "20010\n"
                "#20070, #25125 35107   // external\n"
                "M112 60131 20010\n"
                "20018 hello\n")
        addrs, bad = iolist.parse_text(text)
        self.assertEqual(addrs, [20010, 20070, 25125, 35107, 60131, 1000112])
        self.assertEqual(bad, [(5, "20018"), (5, "hello")])


class ProtoStateTest(unittest.TestCase):
    def pkt(self, typ, seq, t, ents, wid=7):
        return proto.decode(proto.encode(typ, wid, seq, t, ents))

    def test_roundtrip(self):
        p = self.pkt(proto.PKT_EVENT, 3, 1234, [(60131, 1), (1000112, 8)])
        self.assertEqual((p.type, p.watch_id, p.seq, p.t_ms), (proto.PKT_EVENT, 7, 3, 1234))
        self.assertEqual(p.entries, [(60131, 1), (1000112, 8)])
        self.assertEqual(proto.HDR_SIZE, 20)
        self.assertEqual(proto.ENTRY_SIZE, 6)
        self.assertIsNone(proto.decode(b"XXXX" + bytes(16)))
        self.assertIsNone(proto.decode(proto.encode(1, 1, 1, 1, [(1, 1)])[:-1]))

    def test_tracking(self):
        t = Tracker()
        t.start_watch(7, [60131, 60133])
        t.set_clock(1000, 5000.0)                       # ctrl 1.000 s == pc 5000 s

        r = t.feed(self.pkt(proto.PKT_SNAPSHOT, 0, 1000, [(60131, 0), (60133, 0)]))
        self.assertEqual([x.kind for x in r], ["INIT", "INIT"])

        r = t.feed(self.pkt(proto.PKT_EVENT, 1, 1500, [(60131, 1)]))
        self.assertEqual([(x.kind, x.addr, x.old, x.new) for x in r], [("EVT", 60131, 0, 1)])
        self.assertAlmostEqual(r[0].pc_time, 5000.5)

        # seq 2 lost (60133 went 1), seq 3 is a snapshot that reveals it
        r = t.feed(self.pkt(proto.PKT_SNAPSHOT, 3, 2000, [(60131, 1), (60133, 1)]))
        self.assertEqual([x.kind for x in r], ["GAP", "RESYNC"])
        self.assertEqual(r[0].new, 1)
        self.assertEqual(t.stats["gaps"], 1)
        self.assertEqual(t.signals[60133].changes, 1)

        # packets from an old watch list are dropped
        self.assertEqual(t.feed(self.pkt(proto.PKT_EVENT, 4, 2100, [(60131, 0)], wid=6)), [])
        self.assertEqual(t.stats["stale"], 1)


if __name__ == "__main__":
    unittest.main()
