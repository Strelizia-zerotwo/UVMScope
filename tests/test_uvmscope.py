import tempfile
import unittest
from pathlib import Path

import uvmscope as u
from uvmscope.objects import objects
from uvmscope.report import render

DEMO = Path(__file__).resolve().parents[1] / "examples/demo.csv"


class Offline(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.file = Path(d.name) / "in"
        self.out = self.file.with_name("out")

    def write(self, text):
        self.file.write_text(text, encoding="utf8")
        return self.file

    def test_demo(self):
        t = u.load(DEMO)
        self.assertEqual(t.reader.status, "closed")
        self.assertEqual(t.events[0].gpu_time, 9007199254740993)
        self.assertEqual(len(t.page(0x2001)), 1)
        self.assertFalse(t.page(0x3000))
        self.assertEqual(len(t.batch(1, 7)), 3)
        self.assertEqual(len(t.batch(9, 7)), 2)
        self.assertEqual(t.summary()["faults"]["repeated_page_records"], 1)
        self.assertEqual(t.page(4096)[-1].resident, 1)
        self.assertEqual(t.summary(), u.summary(DEMO))

    def test_four_layouts(self):
        for row, address in [
            ("fault,11,1000,12,1,2,3,4\nreplay,15,14,1,2", 4096),
            ("F,2,1,2,1,1000,11,12\nR,2,1,15,14", 4096),
            ("F,2,1,1,2,1,1000,11,12\nR,2,1,1,15,14", 1000),
            ("duplicate,11,0x1000,4096,1|9\ninvalidate,12,0x1000,4096,1", 4096),
        ]:
            self.write(row + "\ncheckpoint,x,0\n")
            out = self.out.with_name(row.split(",")[0] + str(address))
            u.convert(self.file, out)
            t = u.load(out)
            self.assertEqual(t.events[0].address, address)
            self.assertEqual(t.events, u.load(self.file).events)
            self.assertEqual(t.reader.status, "legacy-unverified")

    def test_loss_and_truncation(self):
        self.write("checkpoint,a,1\ncheckpoint,b,1\n")
        self.assertEqual(u.summary(self.file)["integrity"]["dropped"], 1)
        self.assertEqual(u.load(self.file).reader.status, "loss")
        self.write(DEMO.read_text().split("end,")[0])
        self.assertEqual(u.load(self.file).reader.status, "incomplete")
        self.write("uvmscope,1,v2,x,8,0\ndrop,3,2\ncheckpoint,stop,2\nend,0,2")
        self.assertEqual(u.load(self.file).reader.status, "loss")

    def test_invalid(self):
        for text in ["", "F,1", "uvmscope,2,v2,x,8,0", "checkpoint,x,2\ncheckpoint,x,1",
                     DEMO.read_text().replace("end,11", "end,9"), DEMO.read_text()+"\nR,1,2,3,4"]:
            with self.assertRaises(ValueError):
                u.load(self.write(text))
        with self.assertRaises(ValueError):
            u.load(DEMO, 3000)

    def test_batch_gaps(self):
        self.write("F,1,2,1,2,1,10,11,12\ncheckpoint,x,0\nR,1,2,2,15,16\nR,1,2,2,17,18\ncheckpoint,x,0")
        d = u.summary(self.file)["faults"]
        for name in ("keys_without_replay", "replay_only_keys", "multi_replay_keys"):
            self.assertEqual(d[name], 1)

    def test_objects(self):
        self.write("managed=a address=0x1000 bytes=4096\nmanaged=b address=0x2000 bytes=128\n")
        r = objects(DEMO, self.file)["objects"]
        self.assertEqual(r["a"]["migration_bytes"], 8192)
        self.assertEqual(r["b"]["migration_bytes"], 128)
        self.assertEqual(r["<unmapped>"]["migration_bytes"], 3968)
        self.assertEqual(objects(DEMO, self.file, "load")["objects"]["b"]["migration_bytes"], 0)
        self.write("managed=a address=0x1000 bytes=5\nmanaged=b address=0x1001 bytes=1")
        with self.assertRaises(ValueError):
            objects(DEMO, self.file)

    def test_offline_report(self):
        self.write(DEMO.read_text().replace("load", "</script><x>"))
        render(u.load(self.file), self.out)
        s = self.out.read_text(encoding="utf8")
        self.assertNotIn("</script><x>", s)
        self.assertIn('"9007199254740993"', s)
        with self.assertRaises(FileExistsError):
            render(u.load(self.file), self.out)


if __name__ == "__main__":
    unittest.main()
