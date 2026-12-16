import unittest

from core.montage import qa

GOOD = {"video_dur": 30.0, "audio_dur": 30.02, "frames": 900, "freezes": [(10.2, 15.0)],
        "rms": [-20.0] * 6, "preview_mb": 5.0}


def run(**kw):
    return qa.evaluate({**GOOD, **kw}, total=30.0, frames=900, allowed=[(10.0, 15.0)])


class QaTest(unittest.TestCase):
    def test_good(self):
        self.assertTrue(run()["ok"])

    def test_parse_freezes_open_at_the_end(self):
        log = "lavfi.freezedetect.freeze_start: 1.5\n freeze_end: 4\n freeze_start: 28.1\n"
        self.assertEqual(qa.parse_freezes(log, 30.0), [(1.5, 4.0), (28.1, 30.0)])

    def test_unexpected_freeze_keeps_only_what_is_outside(self):
        self.assertEqual(qa.unexpected([(5.0, 15.0)], [(10.0, 15.0)]), [(5.0, 9.25)])
        self.assertEqual(qa.unexpected([(9.0, 16.0)], [(10.0, 15.0)]), [])

    def test_each_failure(self):
        for name, kw in {"duracion": {"audio_dur": 25.0}, "cuadros": {"frames": 899},
                         "congelados": {"freezes": [(20.0, 26.0)]}, "rms": {"rms": [-20, -60]},
                         "preview": {"preview_mb": 31.0}}.items():
            report = run(**kw)
            self.assertFalse(report["ok"], name)
            self.assertEqual([k for k, c in report["checks"].items() if not c["ok"]], [name])


if __name__ == "__main__":
    unittest.main()
