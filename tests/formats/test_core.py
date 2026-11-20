"""Fixed formats: time math, censor, ducking, speed spans and validation (no FFmpeg)."""
import copy
import json
import os
import shutil
import tempfile
import unittest

import numpy as np

from modules.formats import catalog, schema, timeline

VOICE = {"tipo": "voz", "archivo": "p1.wav"}


def momento(desde=10.0, hasta=22.0, **kw):
    return {"tipo": "momento", "clip": "m.mp4", "desde": desde, "hasta": hasta, "cam": [0, 0, 400, 300],
            "cat": "pro", "credito": "twitch:alguien", **kw}


def span(bi, off, clip="c.mp4", **kw):
    return {"en": [bi, off], "clip": clip, "cam": [0, 0, 400, 300], "cat": "pro", "credito": "twitch:x", **kw}


class DiarioTimeline(unittest.TestCase):
    def setUp(self):
        self.blocks = [dict(VOICE, laminas=[["portada", 0], ["a", 5.1]]),
                       momento(laminas=[["clip-m", 0]]),
                       dict(VOICE, archivo="p2.wav", laminas=[["b", 0], ["c", 3.0]])]
        self.durs = {0: 20.0, 2: 10.0}

    def test_blocks_and_total(self):
        tl = timeline.diario(self.blocks, self.durs, [span(0, 0), span(0, 12), span(2, 0)], cola=0.5)
        self.assertEqual([(b["t0"], b["t1"]) for b in tl["blocks"]], [(0, 20), (20, 32), (32, 42)])
        self.assertEqual(tl["total"], 42.5)

    def test_laminas_from_trigger_to_next(self):
        tl = timeline.diario(self.blocks, self.durs, [span(0, 0), span(2, 0)], cola=0.5)
        got = [(l["ref"], l["t0"], l["t1"]) for l in tl["laminas"]]
        self.assertEqual(got, [("portada", 0, 5.1), ("a", 5.1, 20.0), ("clip-m", 20.0, 32.0),
                               ("b", 32.0, 35.0), ("c", 35.0, 42.5)])

    def test_bottom_spans_and_momento_window(self):
        tl = timeline.diario(self.blocks, self.durs, [span(0, 0, desde=2), span(0, 12), span(2, 0)], cola=0.5)
        got = [(a["kind"], a["t0"], a["t1"]) for a in tl["abajo"]]
        self.assertEqual(got, [("tramo", 0, 12.0), ("tramo", 12.0, 20.0), ("momento", 20.0, 32.0),
                               ("tramo", 32.0, 42.5)])
        self.assertEqual(tl["abajo"][0]["desde"], 2)
        self.assertIsNone(tl["abajo"][1]["desde"])              # the renderer finds the peak
        self.assertEqual(tl["abajo"][2]["desde"], 10.0)         # the momento's own second

    def test_lead_in_ends_where_the_clip_says(self):
        tl = timeline.diario(self.blocks, self.durs, [span(0, 0), span(0, 15, hasta_clip=10.0), span(2, 0)], 0.5)
        lead = tl["abajo"][1]
        self.assertEqual((lead["t0"], lead["t1"]), (15.0, 20.0))
        self.assertEqual(lead["desde"], 5.0)

    def test_gap_and_overlap_are_errors(self):
        with self.assertRaisesRegex(ValueError, "hueco"):
            timeline.diario(self.blocks, self.durs, [span(0, 0), span(2, 2)], 0.5)
        with self.assertRaisesRegex(ValueError, "segundo 0"):
            timeline.diario(self.blocks, self.durs, [span(0, 3), span(2, 0)], 0.5)
        with self.assertRaisesRegex(ValueError, "dentro del momento"):
            timeline.diario(self.blocks, self.durs, [span(0, 0), span(1, 3), span(2, 0)], 0.5)

    def test_zoom_peaks(self):
        db = np.full(48, -60.0)                                  # 12 s, step 0.25
        db[12] = db[13] = -5.0                                  # shout at ~3 s
        db[14] = -20.0                                          # its tail: too close to be a second zoom
        db[30] = db[31] = -8.0                                  # another at ~7.5 s
        db[46] = -1.0                                           # loudest, but in the last second: skipped
        z = timeline.zoom_peaks(db, 12.0, n=2, length=1.6, sep=3.0)
        self.assertEqual(len(z), 2)
        self.assertTrue(2.0 <= z[0][0] <= 3.0 and 7.0 <= z[1][0] <= 7.5, z)
        self.assertTrue(all(round(b - a, 2) == 1.6 for a, b in z))
        self.assertEqual(timeline.zoom_peaks(db[:3], 0.75), [])
        self.assertEqual(len(timeline.zoom_peaks(db, 12.0, n=1)), 1)

    def test_zoom_settings_reach_the_bottom(self):
        blocks = [dict(VOICE, laminas=[["a", 0]]), momento(zoom=False), dict(VOICE, laminas=[["b", 0]])]
        tl = timeline.diario(blocks, {0: 5.0, 2: 5.0}, [span(0, 0), span(2, 0)], 0.5)
        self.assertIs(tl["abajo"][1]["zoom"], False)

    def test_peak_window(self):
        db = np.full(40, -60.0)
        db[20:24] = -10.0                                       # loud around 5–6 s (step 0.25)
        start = timeline.peak_window(db, 0.25, 4.0, 10.0)
        self.assertAlmostEqual(start, 5.5 - 0.65 * 4, places=2)            # smoothed peak at 5.5 s
        self.assertEqual(timeline.peak_window(db, 0.25, 9.5, 10.0), 0.0)   # clipped to the start
        late = np.full(40, -60.0)
        late[36:40] = -10.0                                     # loud at the very end
        self.assertEqual(timeline.peak_window(late, 0.25, 4.0, 10.0), 6.0)  # clipped to the end


class TopN(unittest.TestCase):
    def test_short_play_is_whole(self):
        self.assertEqual(timeline.speed_spans(np.zeros(10), 0, 12), [[0, 12, 1.0]])

    def test_action_slow_rest_fast(self):
        step, a, b = 0.25, 0.0, 40.0
        db = np.random.default_rng(1).uniform(-62, -58, int((b - a) / step))   # room noise
        db[int(25 / step):int(26 / step)] = -5.0               # one burst at 25 s
        spans = timeline.speed_spans(db, a, b, step=step, pct=98, fast=3.0, slow=[[5, 8]])
        timeline.validate_spans(spans, a, b)
        speed_at = lambda t: next(v for x, y, v in spans if x <= t < y)
        self.assertEqual(speed_at(0.5), 1.0)                   # first second
        self.assertEqual(speed_at(6.0), 1.0)                   # slow range seen by eye
        self.assertEqual(speed_at(15.0), 3.0)                  # walking
        self.assertEqual(speed_at(24.0), 1.0)                  # 2 s before the burst
        self.assertEqual(speed_at(39.0), 1.0)                  # last 3 s

    def test_retimed(self):
        dur, fast = timeline.retimed([[0, 9.25, 1.0], [9.25, 13.5, 3.0], [13.5, 31.4, 1.0]])
        self.assertAlmostEqual(dur, 9.25 + 4.25 / 3 + 17.9, places=3)
        self.assertEqual(fast, [(9.25, round(9.25 + 4.25 / 3, 3))])

    def test_validate_spans(self):
        with self.assertRaisesRegex(ValueError, "contiguos"):
            timeline.validate_spans([[0, 5, 1], [6, 10, 3]], 0, 10)
        with self.assertRaisesRegex(ValueError, "completa"):
            timeline.validate_spans([[1, 10, 1]], 0, 10)


class Music(unittest.TestCase):
    def test_duck_values(self):
        w = [(10.0, 20.0)]
        self.assertAlmostEqual(timeline.duck_value(0.12, w, 0.4, 5.0), 0.12)
        self.assertAlmostEqual(timeline.duck_value(0.12, w, 0.4, 15.0), 0.0)
        self.assertAlmostEqual(timeline.duck_value(0.12, w, 0.4, 9.8), 0.06)   # halfway down the ramp
        self.assertAlmostEqual(timeline.duck_value(0.12, w, 0.4, 20.6), 0.12)

    def test_duck_expr_shape(self):
        self.assertEqual(timeline.duck_expr(0.1, []), "0.1")
        e = timeline.duck_expr(0.1, [(10, 20), (30, 40)], 0.4)
        self.assertEqual(e.count("clip("), 2)
        self.assertIn("(t-9.600)/0.4", e)
        self.assertIn("(20.400-t)/0.4", e)

    def test_music_must_be_allowed_and_inside_its_folder(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(tmp, "musica"))
        lst = os.path.join(tmp, "lista.txt")
        with open(lst, "w", encoding="utf-8") as fh:
            fh.write("01|RENEGADE|2:42|1|Hip-hop|https://x\n02|CLAIM IT|3:13|1|Electronic|https://y\n")
        b = {"id": "t", "musica": {"carpeta": os.path.join(tmp, "musica"), "permitidas": lst}}
        self.assertTrue(catalog.music_file(b, "RENEGADE.mp3").endswith("RENEGADE.mp3"))
        self.assertTrue(catalog.music_file(b, "Claim It.mp3"))
        with self.assertRaisesRegex(ValueError, "permitidas"):
            catalog.music_file(b, "otra cancion.mp3")
        with self.assertRaisesRegex(ValueError, "dentro de"):
            catalog.music_file(b, os.path.join("..", "RENEGADE.mp3"))


class Censor(unittest.TestCase):
    words = ["coño", "joder", "puta"]

    def test_masks_keep_first_and_last(self):
        self.assertEqual(timeline.censor("¿Qué coño es este lobby?", self.words), "¿Qué c**o es este lobby?")
        self.assertEqual(timeline.censor("JODER, hermano", self.words), "J***R, hermano")
        self.assertEqual(timeline.censor("putas", self.words), "p***s")

    def test_whole_words_only(self):
        self.assertEqual(timeline.censor("computadora disputa", self.words), "computadora disputa")

    def test_brand_list_loads(self):
        words = timeline.load_words(os.path.join(catalog.folder(""), "groserias_es.txt"))
        self.assertIn("coño", words)
        self.assertFalse(any(w.startswith("#") for w in words))


class Recipes(unittest.TestCase):
    def test_shipped_recipes_are_valid(self):
        ids = [r["id"] for r in catalog.listing(catalog.RECIPES)]
        self.assertTrue({"diario_banda", "diario_corto", "top_n"} <= set(ids))
        for ident in ids:
            schema.validate_recipe(catalog.recipe(ident))

    def test_bad_recipe(self):
        r = copy.deepcopy(catalog.recipe("diario_banda"))
        r["motor"] = "otro"
        r["segmentos"] = ["voz", "baile"]
        with self.assertRaises(ValueError) as cm:
            schema.validate_recipe(r)
        self.assertIn("motor desconocido", str(cm.exception))

    def test_names_cannot_escape(self):
        with self.assertRaisesRegex(ValueError, "inválido"):
            catalog.recipe("../brands/axelsine_valo")


class Configs(unittest.TestCase):
    def setUp(self):
        self.b = catalog.brand("axelsine_valo")
        self.cfg = {"receta": "diario_banda", "salida": "x.mp4", "laminas": "deck",
                    "bloques": [dict(VOICE, laminas=[["portada", 0]]), momento(subs=[[0, 1, "hola"]]),
                                dict(VOICE, archivo="p2.wav", laminas=[[{"tarjeta": "cierre_si_no"}, 0]])],
                    "abajo": [span(0, 0), span(2, 0)]}

    def test_valid_diario(self):
        schema.validate_diario(self.cfg, catalog.recipe("diario_banda"), self.b, check_files=False)

    def test_own_slides(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        png = os.path.join(tmp, "gracias.png")
        with open(png, "wb") as fh:
            fh.write(b"x")
        cfg = copy.deepcopy(self.cfg)
        cfg.pop("laminas")                                      # only own slides and cards: no deck needed
        cfg["bloques"][0]["laminas"] = [[png, 0], [{"tarjeta": "gracias", "comentarios": []}, 3]]
        cfg["bloques"][2]["laminas"] = [[os.path.join(tmp, "intro.mp4"), 0]]
        with self.assertRaisesRegex(ValueError, "no existe .*intro.mp4"):
            schema.validate_diario(cfg, catalog.recipe("diario_banda"), self.b, check_files=True)
        cfg["bloques"][2]["laminas"] = [[os.path.join(tmp, "foto.jpg"), 0]]
        with self.assertRaisesRegex(ValueError, r"\.png o \.mp4"):
            schema.validate_diario(cfg, catalog.recipe("diario_banda"), self.b, check_files=False)
        cfg["bloques"][2]["laminas"] = [[png, 0]]
        schema.validate_diario(cfg, catalog.recipe("diario_banda"), self.b, check_files=False)
        self.assertTrue(schema.is_own_slide(png))
        self.assertFalse(schema.is_own_slide("d4-portada"))

    def test_zoom_fields(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["bloques"][1]["zooms"] = [[1.0, 2.6], [6.0, 7.6]]
        schema.validate_diario(cfg, catalog.recipe("diario_banda"), self.b, check_files=False)
        cfg["bloques"][1]["zooms"] = [[3.0, 2.0], [11.0, 14.0]]
        with self.assertRaises(ValueError) as cm:
            schema.validate_diario(cfg, catalog.recipe("diario_banda"), self.b, check_files=False)
        self.assertIn("zooms[0]", str(cm.exception))
        self.assertIn("zooms[1]: termina en 14.0", str(cm.exception))
        cfg["bloques"][1]["zooms"] = None
        cfg["bloques"][1]["zoom"] = "no"
        with self.assertRaisesRegex(ValueError, "zoom: true o false"):
            schema.validate_diario(cfg, catalog.recipe("diario_banda"), self.b, check_files=False)

    def test_short_diario_rejects_momentos(self):
        with self.assertRaisesRegex(ValueError, "no admite bloques «momento»"):
            schema.validate_diario(self.cfg, catalog.recipe("diario_corto"), self.b, check_files=False)

    def test_collects_every_problem(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["bloques"][1]["cat"] = "oro"
        cfg["bloques"][1]["credito"] = "youtube:x"
        cfg["bloques"][1]["subs"] = [[0, 30, "largo"]]
        cfg["abajo"][0]["cam"] = [0, 0]
        with self.assertRaises(ValueError) as cm:
            schema.validate_diario(cfg, catalog.recipe("diario_banda"), self.b, check_files=False)
        msg = str(cm.exception)
        for part in ("categoría", "plataforma «youtube»", "subs[0]", "abajo[0].cam"):
            self.assertIn(part, msg)

    def test_top_n_ranks(self):
        play = {"nombre": "A", "jugada": "ACE", "clip": "c.mp4", "voz": "v.mp3", "desde": 0, "hasta": 20,
                "cam": [0, 0, 400, 300], "cam_caja": [600, 250, 400, 300], "categoria": "pro",
                "credito": "twitch:a"}
        cfg = {"receta": "top_n", "salida": "x.mp4", "intro": {"voz": "i.mp3", "desde": 3},
               "cierre": {"voz": "c.mp3", "desde": 9},
               "jugadas": [dict(play, rank=r) for r in (1, 2, 3, 4, 5)]}
        schema.validate_top_n(cfg, catalog.recipe("top_n"), self.b, check_files=False)
        cfg["jugadas"][0]["rank"] = 2
        with self.assertRaisesRegex(ValueError, "puestos 1 a 5"):
            schema.validate_top_n(cfg, catalog.recipe("top_n"), self.b, check_files=False)


class Emotion(unittest.TestCase):
    def setUp(self):
        self.b = catalog.brand("axelsine_valo")
        self.r = catalog.recipe("top_n")
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        play = {"nombre": "A", "jugada": "ACE", "clip": "c.mp4", "voz": "v.mp3", "desde": 0, "hasta": 20,
                "cam": [0, 0, 400, 300], "cam_caja": [600, 250, 400, 300], "categoria": "pro", "credito": "twitch:a"}
        self.emo = {"tipo": "TILT", "nombre": "AlpaX", "dato": "se enojó", "credito": "twitch:alpax",
                    "clip": os.path.join(self.tmp, "08_alpax_enfado.mp4"), "desde": 0, "hasta": 9,
                    "cam": [60, 80, 400, 290], "cam_caja": [626, 250, 414, 300], "voz": "e.mp3",
                    "subs": [[5.5, 7.2, "¡Qué mierda!"]]}
        self.cfg = {"receta": "top_n", "salida": "x.mp4", "n": 1, "intro": {"voz": "i.mp3", "desde": 3},
                    "cierre": {"voz": "c.mp3", "desde": 9}, "jugadas": [dict(play, rank=1)], "emocion": self.emo}

    def check(self):
        schema.validate_top_n(self.cfg, self.r, self.b, check_files=False)

    def test_valid_and_types(self):
        self.check()
        self.assertEqual(set(self.r["emociones"]), {"tilt", "feliz", "triste", "sorpresa"})
        self.emo["tipo"] = "rabia"
        with self.assertRaisesRegex(ValueError, "emocion.tipo"):
            self.check()

    def test_fields(self):
        self.emo.update(hasta=5, cam=[1, 2], credito="youtube:x")
        with self.assertRaises(ValueError) as cm:
            self.check()
        msg = str(cm.exception)
        for part in ("emocion.cam:", "emocion.credito", "emocion.subs[0]: termina en 7.2"):
            self.assertIn(part, msg)

    def test_camera_to_center(self):
        self.emo["cam_centro"] = [4.0, 8.5]
        self.check()
        for bad, msg in (([5.0, 4.0], "ini < fin"), ([4.0, 4.4], "fundido"), ([4.0, 12.0], "termina en 12.0")):
            self.emo["cam_centro"] = bad
            with self.assertRaisesRegex(ValueError, msg):
                self.check()

    def diario(self, clip):
        path = os.path.join(self.tmp, "diario.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"receta": "diario_banda", "bloques": [{"tipo": "voz", "archivo": "p1.wav"},
                                                             {"tipo": "momento", "clip": "otro.mp4"}],
                       "abajo": [{"en": [0, 0], "clip": clip}]}, fh)
        return path

    def test_rejects_a_clip_already_in_the_diario(self):
        self.cfg["diario"] = self.diario(self.emo["clip"])
        with self.assertRaisesRegex(ValueError, r"ya sale en el diario del día \(abajo\[0\]\)"):
            self.check()
        self.cfg["diario"] = self.diario(os.path.join(self.tmp, "distinto.mp4"))
        self.check()
        self.cfg["diario"] = os.path.join(self.tmp, "no-existe.json")
        with self.assertRaisesRegex(ValueError, "diario: No existe"):
            self.check()


if __name__ == "__main__":
    unittest.main()
