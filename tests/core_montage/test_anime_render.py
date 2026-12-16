"""End to end of the anime template with synthetic media (and a 60 fps source)."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import config
from core.montage import __main__ as cli
from core.montage.anime import layout, spec

ASS = """[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:08.20,0:00:09.50,D,,0,0,0,,{\\i1}Hola,\\Nmundo
"""


def ff(*args):
    subprocess.run([config.FFMPEG_PATH, "-v", "error", "-y", *args], check=True)


class FramingTest(unittest.TestCase):
    def test_filters(self):
        vf = layout.video_filter("B", 0.5, (1920, 1080), [1920, 860, 0, 0], 1.0)
        self.assertTrue(vf.startswith("crop=1920:860:0:0,split"))
        self.assertIn("crop=860:860:530:0,scale=1080:1080", vf)
        self.assertIn("crop=608:1080:656:0", layout.video_filter("A", 0.5, (1920, 1080), None, 1.0))


@unittest.skipUnless(shutil.which(config.FFMPEG_PATH) or os.path.isfile(config.FFMPEG_PATH), "sin ffmpeg")
class AnimeRenderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="montage-anime-")
        p = lambda n: os.path.join(cls.dir, n)
        ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=60:d=20", "-f", "lavfi", "-i", "sine=f=500:d=20",
           "-pix_fmt", "yuv420p", "-shortest", p("peli.mp4"))
        for name, secs in (("a01", 3), ("cta", 1)):
            ff("-f", "lavfi", "-i", f"sine=f=220:d={secs}", p(f"{name}.mp3"))
        ff("-f", "lavfi", "-i", "sine=f=330:d=30", p("musica.mp3"))
        ff("-f", "lavfi", "-i", "testsrc=s=1080x1920:r=30:d=2", "-pix_fmt", "yuv420p", p("cierre.mp4"))
        with open(p("es.ass"), "w", encoding="utf-8") as fh:
            fh.write(ASS)
        json.dump({"a01": [{"w": " Día", "s": 0.1, "e": 0.5}, {"w": " once.", "s": 0.6, "e": 1.0}]},
                  open(p("palabras.json"), "w"))
        cls.data = {"tipo": "anime", "salida": "final.mp4", "trabajo": "trabajo",
                    "fuentes": {"p": {"archivo": "peli.mp4", "ass": "es.ass"}}, "voz": {"carpeta": "."},
                    "bloques": [{"voz": "a01", "tomas": [["1", 1.5], {"toma": "4", "encuadre": "C"}]},
                                {"original": ["8", "10"]}],
                    "musica": {"archivo": "musica.mp3"}, "cierre": {"lamina": "cierre.mp4", "voz": "cta.mp3"}}
        with open(p("v.json"), "w", encoding="utf-8") as fh:
            json.dump(cls.data, fh)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_render_and_qa(self):
        path = os.path.join(self.dir, "v.json")
        video = spec.AnimeVideo(path)
        self.assertEqual(video.orig_events[0][2], "Hola,\nmundo")
        self.assertEqual(video.voice_events[0][2], "Día once")
        p = video.project
        self.assertEqual([c.blend for c in p.clips if c.name == "Día once"], ["normal", "diferencia"])   # shadow, mask
        self.assertEqual([s.track for s in p.sounds], ["originales", "voz", "musica", "musica-cierre", "voz"])
        self.assertEqual(len(p.sections), 2)
        self.assertEqual(cli.main([path, "--check"]), 0)
        self.assertEqual(cli.main([path]), 0)
        report = json.load(open(os.path.join(self.dir, "trabajo", "qa.json"), encoding="utf-8"))
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["checks"]["cuadros"]["medidos"], video.total_frames)

    def test_missing_inputs_are_listed_together(self):
        path = os.path.join(self.dir, "mal.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({**self.data, "fuentes": {"p": {"archivo": "no.mkv"}}, "musica": {"archivo": "no.flac"}}, fh)
        with self.assertRaises(spec.SpecError) as ctx:
            spec.AnimeVideo(path)
        self.assertIn("no.mkv", str(ctx.exception))
        self.assertIn("no.flac", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
