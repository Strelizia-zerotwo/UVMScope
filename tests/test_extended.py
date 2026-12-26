import tempfile
from pathlib import Path
import unittest

from uvmscope import load, summary
from uvmscope.objects import objects
from uvmscope.reader import SUPPORTED_MASK
from uvmscope.report import render


class Extended(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "events"

    def trace(self, *lines, mask=15426, close=True):
        rows = [f"uvmscope,2,v2,synthetic,1024,0,{mask}", *lines]
        if close:
            rows += ["checkpoint,stop,0", f"end,{len(lines)},0"]
        self.path.write_text("\n".join(rows), encoding="utf8")
        return self.path

    def test_six(self):
        self.assertEqual(SUPPORTED_MASK, 15838)
        p = self.trace("cpu_fault,1,0x1010,2,321,45,0xfffa000000000001",
                       "fatal_fault,2,0x1000,0,1,,7",
                       "fatal_fault,3,0x1000,9,1,2,8",
                       "thrashing,4,0x1000,4096,0|1|65",
                       "throttle_start,5,0x1000,1",
                       "map_remote,7,0x1000,8192,1,9,2,0",
                       "throttle_end,29,0x1000,1")
        t = load(p)
        d = summary(p)
        self.assertEqual(t.summary(), d)
        self.assertEqual(t.events[0].pc, 0xfffa000000000001)
        self.assertIsNone(t.events[1].fault_type)
        self.assertEqual(t.events[2].fault_type, 2)
        self.assertEqual(t.events[3].processors, (0, 1, 65))
        self.assertEqual(t.page(8192)[0].kind, "map_remote")
        self.assertEqual(d["remote_mapping"]["routes"], [dict(mapper=1, resident=9, mapped_bytes=8192)])
        self.assertIsNone(d["migration"])
        self.assertIsNone(d["faults"])
        self.assertEqual(d["throttling"]["max_ns"], 24)
        self.assertEqual(d["integrity"]["behavior_equivalence"], "unverified")
        log = p.with_name("alloc")
        log.write_text("managed=a address=0x1000 bytes=4096")
        a = objects(p, log)["objects"]["a"]
        self.assertEqual(a["throttle_end"], 1)
        self.assertEqual(a["fatal_fault"], 2)
        self.assertEqual(a["map_remote_bytes"], 4096)
        self.assertNotIn("migration_bytes", a)
        render(t, p.with_name("report.html"), log)

    def test_mask(self):
        for mask in (0, 32, 1 << 14, 1 << 63):
            with self.assertRaises(ValueError):
                load(self.trace(mask=mask))
        with self.assertRaises(ValueError):
            load(self.trace("throttle_start,5,0x1000,1", mask=2))
        with self.assertRaises(ValueError):
            load(self.trace("fatal_fault,1,0x1000,0,2,5,1"))
        d = summary(self.trace(mask=2))
        self.assertEqual(d["counts"], {"cpu_fault": 0})
        self.assertIsNone(d["throttling"])
        self.assertIsNone(d["remote_mapping"])
        render(load(self.path), self.path.with_name("empty.html"))

    def test_ambiguous(self):
        d = summary(self.trace("throttle_start,5,0x1000,9",
                               "throttle_start,6,0x1000,1",
                               "throttle_end,7,0x1000,9",
                               "throttle_start,8,0x1000,1",
                               "throttle_end,9,0x1000,1",
                               "throttle_end,10,0x2000,9",
                               "throttle_start,11,0x3000,1"))
        self.assertEqual(d["throttling"]["pairs"], 1)
        self.assertEqual(d["throttling"]["mean_ns"], 2)
        self.assertEqual(d["throttling"]["anomalies"],
                         dict(duplicate_starts=1, invalid_pairs=1, orphan_ends=1, open_keys=1))
        self.assertEqual(summary(self.trace(close=False))["throttling"], {"unavailable": "incomplete"})

    def test_lib_and_cli_replay(self):
        p = self.trace("fault,1,0x1000,99,1,1,1,1,1,0,2",
                       "replay,10,101,1,9,1", mask=412)
        self.assertEqual(summary(p)["faults"]["replay_only_keys"], 1)
        self.assertEqual(summary(p)["faults"]["keys_without_replay"], 1)
        self.assertEqual(len(load(p).batch(1, 1)), 1)
