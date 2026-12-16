"""End to end with synthetic media: full-screen slide, moment with its own audio,
credit, music, final mux and the QA (also failing on a frozen gameplay)."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import config
from core.montage import __main__ as cli
from core.montage import spec


def ff(*args):
    subprocess.run([config.FFMPEG_PATH, "-v", "error", "-y", *args], check=True)


@unittest.skipUnless(shutil.which(config.FFMPEG_PATH) or os.path.isfile(config.FFMPEG_PATH), "sin ffmpeg")
class RenderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="montage-test-")
        p = lambda n: os.path.join(cls.dir, n)
        for name, color, size in (("a", "red", "1080x680"), ("full", "green", "1080x1920"), ("b", "blue", "1080x680")):
            ff("-f", "lavfi", "-i", f"color={color}:s={size}:r=30:d=1", "-pix_fmt", "yuv420p", p(f"{name}.mp4"))
        json.dump([{"id": "a", "archivo": "a.mp4"}, {"id": "full", "archivo": "full.mp4", "completa": True},
                   {"id": "b", "archivo": "b.mp4"}], open(p("manifest.json"), "w"))
        ff("-f", "lavfi", "-i", "testsrc2=s=1080x1240:r=30:d=20", "-pix_fmt", "yuv420p", p("gp.mp4"))
        ff("-f", "lavfi", "-i", "color=gray:s=1080x1240:r=30:d=20", "-pix_fmt", "yuv420p", p("quieto.mp4"))
        ff("-f", "lavfi", "-i", "testsrc=s=640x360:r=30:d=4", "-f", "lavfi", "-i", "sine=f=600:d=4",
           "-pix_fmt", "yuv420p", "-shortest", p("momento.mp4"))
        ff("-f", "lavfi", "-i", "sine=f=220:d=12", p("voz.wav"))
        ff("-f", "lavfi", "-i", "sine=f=330:d=8", p("musica.mp3"))
        cls.base = {"fps": 30, "salida": "final.mp4", "trabajo": "trabajo",
                    "laminas": {"carpeta": ".", "tiempos": [["a", 0], ["full", 4], ["b", 7]]}, "voz": "voz.wav",
                    "abajo": {"archivo": "gp.mp4", "credito": "PRUEBA: 'x', 100%"},
                    "momentos": [{"archivo": "momento.mp4", "en": "b", "offset": 2, "desde": 0.5, "dur": 2}],
                    "musica": {"pistas": ["musica.mp3"], "cruce": 1}}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def write(self, name, data):
        path = os.path.join(self.dir, name)
        json.dump(data, open(path, "w", encoding="utf-8"))
        return path

    def test_render_and_qa(self):
        path = self.write("v.json", self.base)
        self.assertEqual(cli.main([path]), 0)
        with open(os.path.join(self.dir, "trabajo", "qa.json"), encoding="utf-8") as fh:
            report = json.load(fh)
        self.assertEqual(report["checks"]["cuadros"]["medidos"], 420)          # 12 s of voice + a 2 s moment
        self.assertEqual(cli.main([path]), 2)                                  # never overwrites by itself

    def test_frozen_gameplay_fails(self):
        data = {**self.base, "salida": "quieto-final.mp4", "trabajo": "trabajo2",
                "abajo": {"archivo": "quieto.mp4"}}
        self.assertEqual(cli.main([self.write("q.json", data)]), 1)

    def test_every_missing_input_is_listed(self):
        data = {**self.base, "voz": "no.wav", "abajo": {"archivo": "no.mp4"}}
        with self.assertRaisesRegex(ValueError, "(?s)no.wav.*no.mp4"):
            spec.Video(self.write("m.json", data))


if __name__ == "__main__":
    unittest.main()
