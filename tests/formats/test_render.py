"""Fixed formats: card HTML, the filter graphs the engines build, the voice key, the manifest."""
import io
import json
import os
import shutil
import tempfile
import unittest
import urllib.error
from unittest import mock

from modules.formats import cards, catalog, manifest, render, voice
from modules.formats.engines import diario, top_n

B = catalog.brand("axelsine_valo")


class Cards(unittest.TestCase):
    def test_credit_uses_the_platform(self):
        h = cards.credit_html(B, "kick", "mixwell")
        self.assertIn("KICK.COM/MIXWELL", h)
        self.assertIn("#53FC18", h)

    def test_text_is_escaped(self):
        h = cards.sub_html(B, "<b>hola</b> & chau")
        self.assertIn("&lt;b&gt;hola&lt;/b&gt; &amp; chau", h)

    def test_top_play_card(self):
        j = {"rank": 3, "nombre": "Morthe1", "categoria": "pro", "dato": "19.º de la Pro", "jugada": "ACE",
             "credito": "twitch:morthe1", "cam_caja": [627, 250, 413, 300]}
        h = cards.topn_play(B, catalog.recipe("top_n")["tarjetas"], 5, 4, j)
        for part in ("#3", "MORTHE1", "TWITCH.TV/MORTHE1", "TOP 5 JUGADAS", "DÍA 4", "contornos.svg"):
            self.assertIn(part, h)

    def test_diario_cards(self):
        rows = [{"puesto": k, "nombre": f"J{k}", "rango": "Inmortal 1", "victorias": 10, "derrotas": k,
                 "sube": 1 if k % 2 else -1} for k in range(1, 13)]
        h = cards.tabla_top10(B, rows, "elo")
        self.assertIn("ELO ALTO", h)
        self.assertIn("J10", h)
        self.assertNotIn("J11", h)
        self.assertIn("¿SIGUE?", cards.cierre_si_no(B, {"pregunta": "¿Sigue?"}))
        e = cards.espacio_creador(B, {"nombre": "AlpaX", "datos": [["#16", "puesto"], ["24-8", "récord"]]})
        self.assertIn("EL ESPACIO DE ALPAX", e)
        self.assertIn("24-8", e)
        for doc in (h, e, cards.cierre_si_no(B, {"pregunta": "x"})):    # the band's top 190 px stay free
            self.assertNotRegex(doc, r'class="abs" style="left:60px;(right:60px;)?top:(\d|[1-9]\d|1[0-8]\d)px')

    def test_thanks_card_like_gracias_py(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        photo = os.path.join(tmp, "horcus.jpg")
        with open(photo, "wb") as fh:
            fh.write(b"x")
        a = cards.agradecimientos(B, {"dia": 5, "titulo": "LOS CREADORES QUE NOS COMENTARON", "comentarios": [
            {"nombre": "horcus", "foto": photo, "texto": "VAMOOOOS", "creador": True},
            {"nombre": "pam", "foto": os.path.join(tmp, "no-existe.jpg"), "texto": "jaja"}]})
        self.assertIn("SOLOQ VALORANT · DÍA 5", a)
        self.assertIn("@horcus", a)
        self.assertEqual(a.count(">CREADOR</span>"), 1)              # only the creator gets the gold seal
        self.assertIn("horcus.jpg", a)                              # the photo of the comment
        self.assertIn(">P</div>", a)                                # no photo: the initial
        self.assertEqual(diario.card_doc({"tarjeta": "gracias", "comentarios": []}, B, None, 7).count("DÍA 7"), 1)

    def test_own_slide_source(self):
        deck = os.path.join("C:\\", "deck")
        self.assertEqual(diario.slide_source("d4-portada", deck), (os.path.join(deck, "d4-portada.mp4"), False))
        own = os.path.join(os.path.expanduser("~"), "gracias.png")
        self.assertEqual(diario.slide_source(own, deck), (own, True))

    def test_creator_space_fills_from_the_table(self):
        rows = [{"id": "alpax-pro", "nombre": "AlpaX", "categoria": "pro", "puesto": 16, "victorias": 24,
                 "derrotas": 8, "hoy_v": 5, "hoy_d": 3, "foto": None}]
        h = diario.card_doc({"tarjeta": "espacio_creador", "jugador": "alpax-pro"}, B, rows)
        for part in ("#16", "24-8", "5-3"):
            self.assertIn(part, h)
        with self.assertRaisesRegex(ValueError, "fuente"):
            diario.card_doc({"tarjeta": "tabla_top10", "categoria": "pro"}, B, None)


class Graphs(unittest.TestCase):
    def test_tempo_chain(self):
        self.assertEqual(render.tempo_chain(1.0), "anull")
        self.assertEqual(render.tempo_chain(2.0), "atempo=2")
        self.assertEqual(render.tempo_chain(3.0), "atempo=2,atempo=1.5")
        self.assertEqual(render.tempo_chain(5.0), "atempo=2,atempo=2,atempo=1.25")

    def test_music_chain_ducks_the_windows(self):
        f = render.music_chain(4, 60.0, {"archivo": "x.mp3", "vol": 0.1}, catalog.recipe("diario_banda")["musica"],
                               [(10.0, 20.0)])
        self.assertTrue(f.startswith("[4:a]atrim=0:60.0"))
        self.assertIn("loudnorm=I=-14", f)
        self.assertIn("volume='0.1*(1-clip(", f)
        self.assertIn("afade=t=out:st=58.50:d=1.5[mus]", f)

    def test_bottom_span_graph(self):
        r = catalog.recipe("diario_banda")
        canvas = r["lienzo"]
        it = {"kind": "tramo", "cam": [50, 100, 490, 310], "cat": "pro"}
        f = diario._bottom_filter(it, r, B, canvas, 1, [], None, 0.07)
        self.assertIn("scale=-2:1240,crop=1080:1240", f)
        self.assertIn("crop=490:310:50:100,scale=420:266,pad=428:274:4:4:color=0xFF4655", f)
        self.assertIn("[v0][1:v]overlay=24:398[v1]", f)        # 110 + 266 + 8 + 14
        self.assertIn("volume=0.07[a]", f)
        m = dict(it, kind="momento", cat="elo")
        f = diario._bottom_filter(m, r, B, canvas, 1, [(0.0, 1.4, "s.png", 2)], -3.4, 1.0)
        self.assertIn("scale=560:", f)
        self.assertIn("color=0xB489F0", f)
        self.assertIn("overlay=(W-w)/2:H-h-170:enable='between(t,0.0,1.4)'", f)
        self.assertIn("volume=-3.4dB,alimiter=limit=0.89", f)
        big = dict(it, modo="camara")
        self.assertIn("boxblur=20:2", diario._bottom_filter(big, r, B, canvas, 1, [], None, 0.07))

    def test_top_segment_graph(self):
        r = catalog.recipe("top_n")
        cmd = top_n.segment_cmd("rt.mp4", 0, 30.0, "j5.png", "v.mp3", 4.0, "out.mp4", r, B,
                                cam=[60, 80, 400, 290], box=[626, 250, 414, 300], fast=[(9.25, 10.67)], label="x3.png")
        g = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("crop=400:290:60:80,scale=414:300", g)
        self.assertIn("overlay=40:712:enable='between(t,9.25,10.67)'", g)
        self.assertIn("overlay=x='-1080+t*7200'", g)              # the red sweep, as the script
        self.assertIn("between(t,0.15,4.45),0.2,1)", g)            # game down while the voice talks
        self.assertIn("adelay=250|250,volume=1.35", g)
        dark = top_n.segment_cmd("c.mp4", 40.5, 6.0, "c.png", "v.mp3", 5.0, "o.mp4", r, B, dark=True, game_vol=0.4)
        g = dark[dark.index("-filter_complex") + 1]
        self.assertIn("eq=brightness=-0.18:saturation=0.6", g)
        self.assertIn("[c]nullsink", g)

    def test_momento_zoom_graph(self):
        r = catalog.recipe("diario_banda")
        m = {"kind": "momento", "cam": [30, 0, 400, 380], "cat": "pro"}
        f = diario._bottom_filter(m, r, B, r["lienzo"], 1, [(0.0, 1.4, "s.png", 2)], -2.0, 1.0,
                                  [[1.2, 2.8], [6.0, 7.6]])
        self.assertIn("split=3[g][c][cz]", f)
        self.assertIn("[cz]crop=400:380:30:0,scale=1000:950,pad=1012:962:6:6:color=0xFF4655[camz]", f)
        self.assertIn("[v1][camz]overlay=(W-w)/2:120:enable='between(t,1.20,2.80)+between(t,6.00,7.60)'[vz]", f)
        self.assertIn("[vz][2:v]overlay=(W-w)/2:H-h-170", f)       # the subtitles stay on top of the zoom
        self.assertNotIn("[cz]", diario._bottom_filter(m, r, B, r["lienzo"], 1, [], -2.0, 1.0, None))
        self.assertNotIn("[cz]", diario._bottom_filter(dict(m, modo="camara"), r, B, r["lienzo"], 1, [], -2.0, 1.0,
                                                        [[1.0, 2.0]]))

    def test_emotion_card_and_segment(self):
        r = catalog.recipe("top_n")
        e = {"tipo": "triste", "nombre": "Leviathan", "dato": "se quedó a una", "credito": "kick:levi",
             "cam_caja": [626, 250, 414, 300]}
        kind = top_n.emotion_kind(r, "TRISTE")
        self.assertEqual(kind, {"color": "#5AA9E6", "titulo": "LA TRISTEZA"})
        h = cards.topn_emotion(B, r["tarjetas"], 5, 4, e, kind)
        for part in ("Y DE REGALO…", "LA TRISTEZA<br>DEL DÍA", "LEVIATHAN", "SE QUEDÓ A UNA", "KICK.COM/LEVI", "#5AA9E6"):
            self.assertIn(part, h)
        self.assertIn("EL TILT", cards.topn_emotion(B, r["tarjetas"], 5, 4, dict(e, tipo="tilt"),
                                                    top_n.emotion_kind(r, "tilt")))
        cmd = top_n.segment_cmd("c.mp4", 0, 9.0, "e.png", "v.mp3", 3.0, "o.mp4", r, B, cam=[60, 80, 400, 290],
                                box=[626, 250, 414, 300], subs=[(5.5, 7.2, "s0.png"), (7.2, 9.0, "s1.png")])
        g = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("[sw][3:v]overlay=(W-w)/2:H-h-230:enable='between(t,5.5,7.2)'[s0]", g)
        self.assertIn("[s0][4:v]overlay=(W-w)/2:H-h-230:enable='between(t,7.2,9.0)'[s1]", g)
        self.assertIn("between(t,0.15,3.45),0.2,1)", g)        # the game at 20 % under the short voice
        self.assertEqual(cmd.count("s0.png"), 1)

    def test_camera_to_center_graph(self):
        r = catalog.recipe("top_n")
        cmd = top_n.segment_cmd("c.mp4", 0, 9.0, "e.png", "v.mp3", 3.0, "o.mp4", r, B, cam=[60, 80, 400, 290],
                                box=[626, 250, 414, 300], center=(4.0, 8.5))
        g = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("split=3[g][c][cc]", g)
        self.assertIn("[g]scale=-2:1240,crop=1080:1240,setsar=1,split=2[game][gb]", g)
        fades = "fade=t=in:st=4.0:d=0.3:alpha=1,fade=t=out:st=8.2:d=0.3:alpha=1"
        self.assertIn(f"[gb]boxblur=18:2,eq=brightness=-0.25:saturation=0.7,format=rgba,{fades}[gblur]", g)
        self.assertIn("[b2][gblur]overlay=0:680:enable='between(t,4.0,8.5)'[b2b]", g)
        self.assertIn(f"[cc]crop=400:290:60:80,scale=1000:724,setsar=1,pad=1012:736:6:6:color=0xFF4655,format=rgba,{fades}[camc]", g)
        self.assertIn("[b2b][camc]overlay=(W-w)/2:932:enable='between(t,4.0,8.5)'[b2c]", g)   # 680 + (1240-736)/2
        self.assertIn("[b2c][cam]overlay=626:250[b3]", g)          # the small camera stays in its frame
        plain = top_n.segment_cmd("c.mp4", 0, 9.0, "e.png", "v.mp3", 3.0, "o.mp4", r, B, center=(4.0, 8.5))
        self.assertNotIn("[cc]", plain[plain.index("-filter_complex") + 1])   # no camera: nothing to center

    def test_retime_graph(self):
        cmd = top_n.retime_cmd("c.mp4", [[0.0, 9.25, 1.0], [9.25, 13.5, 3.0], [13.5, 31.4, 1.0]], "o.mp4", 30)
        g = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("[0:v]trim=9.25:13.5,setpts=(PTS-STARTPTS)/3[v1]", g)
        self.assertIn("atempo=2,atempo=1.5[a1]", g)
        self.assertIn("concat=n=3:v=1:a=1", g)


class Voice(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = os.path.join(self.tmp, ".env")
        with open(self.env, "w", encoding="utf-8") as fh:
            fh.write('OTRA=1\nFISH_API_KEY="secreto-123"\n')

    def test_key_is_read_and_never_in_errors(self):
        self.assertEqual(voice.read_key(self.env), "secreto-123")
        with self.assertRaises(RuntimeError) as cm:
            voice.read_key(os.path.join(self.tmp, "no.env"))
        self.assertIn("FISH_API_KEY", str(cm.exception))

    def test_tts_writes_one_file_per_take(self):
        sent = []

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout=0):
            sent.append(json.loads(req.data)["text"])
            self.assertEqual(req.headers["Model"], "s2.1-pro-free")
            return Resp(b"x" * 20000)
        out = voice.tts({"p1": "hola"}, self.tmp, B["voz"], takes=2, env_file=self.env, opener=opener)
        self.assertEqual(sorted(os.path.basename(r["archivo"]) for r in out), ["p1_t1.mp3", "p1_t2.mp3"])
        self.assertEqual(sent, ["hola", "hola"])
        voice.tts({"p1": "hola"}, self.tmp, B["voz"], takes=2, env_file=self.env, opener=opener)
        self.assertEqual(len(sent), 2)                               # kept, not asked again

    def test_auth_error_does_not_leak_the_key(self):
        def opener(req, timeout=0):
            raise urllib.error.HTTPError(voice.FISH_URL, 401, "no", {}, io.BytesIO())
        with self.assertRaises(RuntimeError) as cm:
            voice.tts({"p1": "hola"}, os.path.join(self.tmp, "o"), B["voz"], env_file=self.env, opener=opener)
        self.assertNotIn("secreto", str(cm.exception))


class Manifest(unittest.TestCase):
    def test_build_and_write(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        video = os.path.join(tmp, "v.mp4")
        with open(video, "wb") as fh:
            fh.write(b"0" * 1000)
        cfg = {"receta": "diario_banda", "_path": "c.json", "salida": video}
        result = {"video": video, "total": 12.5, "partes": [{"tipo": "voz"}], "laminas": [{"ref": "a"}],
                  "tramos": [{"clip": "c.mp4"}], "voces": [{"archivo": "p1.wav", "toma": "p1_t4"}],
                  "musica": {"pista": "RENEGADE.mp3", "vol": 0.12, "desde": 0}, "lufs_clips": [-19.1]}
        data = manifest.build(cfg, catalog.recipe("diario_banda"), B, result, {"lufs": -20.1, "peak": -1.6}, 33.3, "abc123")
        self.assertEqual(data["receta"]["version"], catalog.recipe("diario_banda")["version"])
        self.assertNotIn("_path", data["config"])
        self.assertEqual(data["config_archivo"], "c.json")
        self.assertEqual((data["lufs"]["final"], data["lufs"]["objetivo_final"]), (-20.1, -20))
        self.assertEqual(data["musica"]["pista"], "RENEGADE.mp3")
        path = manifest.write(data)
        self.assertEqual(path, os.path.join(tmp, "v.manifest.json"))
        self.assertEqual(manifest.read(path)["voces"][0]["toma"], "p1_t4")
        self.assertNotIn("emocion", data)
        result["emocion"] = {"tipo": "tilt", "nombre": "AlpaX", "t0": 31.9, "t1": 40.9}
        data = manifest.build(cfg, catalog.recipe("top_n"), B, result, {"lufs": -16.5}, 10.0)
        self.assertEqual(data["emocion"]["tipo"], "tilt")


if __name__ == "__main__":
    unittest.main()
