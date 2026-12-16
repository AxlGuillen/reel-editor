"""End to end with synthetic media: full-screen slide, moment with its own audio,
credit, music, final mux and the QA (also failing on a frozen gameplay)."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image

import config
from core.montage import __main__ as cli
from core.montage import picture, spec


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
           "-pix_fmt", "yuv420p", "-shortest", "-colorspace", "bt709", p("momento.mp4"))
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
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        return path

    def test_render_and_qa(self):
        path = self.write("v.json", self.base)
        self.assertEqual(cli.main([path]), 0)
        with open(os.path.join(self.dir, "trabajo", "qa.json"), encoding="utf-8") as fh:
            report = json.load(fh)
        self.assertEqual(report["checks"]["cuadros"]["medidos"], 420)          # 12 s of voice + a 2 s moment
        # One source says bt709 and the rest say nothing: the pieces must not disagree.
        folder = os.path.join(self.dir, "trabajo", "piezas")
        labels = {subprocess.run([config.FFPROBE_PATH, "-v", "error", "-select_streams", "v", "-show_entries",
                                  "stream=color_space,color_range", "-of", "csv=p=0", os.path.join(folder, f)],
                                 capture_output=True, check=True).stdout for f in os.listdir(folder) if f.endswith(".mp4")}
        self.assertEqual(len(labels), 1)
        self.assertEqual(cli.main([path]), 2)                                  # never overwrites by itself

    def rendered(self, data, name):
        """Mounts and returns how many pieces were really rendered."""
        path, count = self.write(name, data), []
        real = picture.ffrun
        with mock.patch.object(picture, "ffrun", lambda cmd, cwd=None: (
                count.append(1) if "-frames:v" in cmd else None, real(cmd, cwd))):
            self.assertEqual(cli.main([path, "--sobrescribir"]), 0)
        return len(count)

    def test_only_what_changed_is_rendered_again(self):
        data = {**self.base, "salida": "cache.mp4", "trabajo": "trabajo-cache"}
        self.assertEqual(self.rendered(data, "c.json"), 5)
        self.assertEqual(self.rendered({**data, "musica": {**data["musica"], "volumen": 0.1}}, "c.json"), 0)
        data["pistas"] = [{"texto": "encima", "en": 1, "dur": 1}]              # only inside the first piece
        # ...and the two after it: each transition leaves from the last frame of the piece before.
        self.assertEqual(self.rendered(data, "c.json"), 3)

    def test_free_montage(self):
        red = os.path.join(self.dir, "logo.png")
        Image.new("RGBA", (100, 60), (255, 0, 0, 255)).save(red)
        data = {"fps": 30, "salida": "libre.mp4", "trabajo": "trabajo-libre", "lienzo": {"ancho": 540, "alto": 960},
                "pistas": [
            {"id": "juego", "audio": {"volumen": [[0, 1], [2, 0.2]]}, "clips": [
                {"id": "uno", "archivo": "momento.mp4", "dur": 2, "zoom": [[0, 1], [1, 2, "suave"]]},
                {"id": "dos", "archivo": "momento.mp4", "dur": 1, "velocidad": 3, "salida": "wipeleft"}]},
            {"clips": [{"con": "uno", "archivo": "momento.mp4", "recorte": [160, 90, 0, 0], "tamano": [200, None],
                        "posicion": [20, 30], "radio": 12, "borde": 4, "entrada": {"tipo": "slideright", "dur": 0.5}}]},
            {"archivo": "logo.png", "en": 1, "fin": {"final": 2.5}, "posicion": [[[0, 0], [1, 300]], 500],
             "opacidad": [[0, 0], [0.5, 1]], "escala": [[0, 1], [1, 1.5]]},
            {"texto": "diferencia", "mezcla": "diferencia", "sombra": True, "en": "dos"},
            {"rol": "musica", "archivo": "musica.mp3", "dur": 3, "ducking": {"con": "juego", "db": -12}}],
            "transiciones": [{"en": "dos", "tipo": "circleopen", "dur": 0.3}]}
        self.assertEqual(self.rendered(data, "libre.json"), 2)
        out = os.path.join(self.dir, "libre.mp4")
        raw = subprocess.run([config.FFMPEG_PATH, "-v", "error", "-i", out, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                             capture_output=True, check=True).stdout
        frames = np.frombuffer(raw, np.uint8).reshape(-1, 960, 540, 3).astype(int)
        self.assertEqual(len(frames), 90)
        red_at = lambda f, x, y: frames[f, y, x, 0] > 150 and frames[f, y, x, 1] < 90
        self.assertFalse(red_at(29, 50, 530))
        self.assertTrue(red_at(50, 250, 530))                                  # moved, opaque and bigger
        self.assertFalse(red_at(80, 350, 530))                                 # already gone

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
