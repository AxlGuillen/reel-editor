"""Fixed formats API: catalog, validation errors, recent configs, unknown jobs (no render)."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from flask import Flask

from modules.formats import routes


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        rec = mock.patch.object(routes, "RECENT", os.path.join(self.tmp, "recientes.json"))
        rec.start()
        self.addCleanup(rec.stop)
        app = Flask(__name__)
        app.register_blueprint(routes.bp)
        self.c = app.test_client()

    def touch(self, name):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as fh:
            fh.write(b"0")
        return p

    def top_config(self, **over):
        play = {"nombre": "A", "jugada": "ACE", "clip": self.touch("c.mp4"), "voz": self.touch("v.mp3"),
                "desde": 0, "hasta": 20, "cam": [0, 0, 400, 300], "cam_caja": [600, 250, 400, 300],
                "categoria": "pro", "credito": "twitch:a"}
        cfg = {"receta": "top_n", "titulo": "Prueba", "salida": os.path.join(self.tmp, "out.mp4"),
               "intro": {"voz": self.touch("i.mp3"), "desde": 3}, "cierre": {"voz": self.touch("x.mp3"), "desde": 9},
               "jugadas": [dict(play, rank=r) for r in (1, 2, 3, 4, 5)], **over}
        path = os.path.join(self.tmp, "cfg.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        return path

    def test_catalog(self):
        d = self.c.get("/api/formats/recipes").get_json()
        self.assertIn("diario_banda", [r["id"] for r in d["recetas"]])
        self.assertIn("soloqvalorant", [f["id"] for f in d["fuentes"]])

    def test_validate_ok_and_remembered(self):
        path = self.top_config()
        r = self.c.post("/api/formats/validate", json={"config": path})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["jugadas"], 5)
        self.assertEqual(self.c.get("/api/formats/configs").get_json()["configs"][0]["path"], path)

    def test_validate_problems_are_400(self):
        path = self.top_config(jugadas=[])
        r = self.c.post("/api/formats/validate", json={"config": path})
        self.assertEqual(r.status_code, 400)
        self.assertIn("puestos 1 a 5", r.get_json()["error"])
        self.assertEqual(self.c.post("/api/formats/render", json={"config": ""}).status_code, 400)
        self.assertEqual(self.c.post("/api/formats/validate", json={"config": self.touch("no.json")}).status_code, 400)

    def test_unknown_job(self):
        self.assertEqual(self.c.get("/api/formats/status/nada").status_code, 404)
        self.assertEqual(self.c.get("/api/formats/manifest/nada").status_code, 409)


if __name__ == "__main__":
    unittest.main()
