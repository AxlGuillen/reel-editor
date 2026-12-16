"""The `pistas` section: times, boxes, sounds, ducking and how the timeline is cut."""
import tempfile
import unittest
from unittest import mock

from core.montage import media, model, sound, tracks, values
from core.montage.model import Clip, Project, Sound
from core.montage.timeline import SpecError


class Ctx:
    rate, canvas, lufs, marks = 10.0, (1080, 1920), -16.0, {"lamina": (3.0, 5.0)}

    def __init__(self):
        self.work = tempfile.mkdtemp(prefix="pistas-")

    def file(self, p, what):
        return p

    def anchor(self, where):
        return float(where) if not isinstance(where, str) else self.marks[where][0]


def build(*items, total=20.0):
    with mock.patch.object(media, "probe", lambda p: media.Media(1920, 1080, 60.0, 30.0, True)):
        t = tracks.Tracks(list(items), Ctx())
        clips, sounds = t.build(total)
    return clips, sounds, t.warnings + values.take_notes()


class TimesTest(unittest.TestCase):
    def test_anchors(self):
        clips, _, notes = build(
            {"clips": [{"id": "a", "archivo": "a.mp4", "desde": 5, "dur": 2}, {"archivo": "b.mp4", "dur": 1},
                       {"archivo": "c.mp4", "en": "lamina", "offset": 0.5, "fin": {"final": 6}}]},
            {"clips": [{"archivo": "d.mp4", "con": "a"}, {"archivo": "e.mp4", "tras": "a", "offset": 1, "dur": 1},
                       {"archivo": "f.mp4", "final": 9, "hasta": 12, "desde": 6, "velocidad": 3}]})
        self.assertEqual([(c.f0, c.f1) for c in clips], [(0, 20), (20, 30), (35, 60), (0, 20), (30, 40), (90, 110)])
        self.assertEqual([c.layer for c in clips], [10, 10, 10, 11, 11, 11])
        self.assertEqual(notes, [])

    def test_circular_and_unknown_references(self):
        with self.assertRaisesRegex(SpecError, "vueltas"):
            build({"clips": [{"id": "a", "archivo": "a.mp4", "tras": "b"}, {"id": "b", "archivo": "b.mp4", "tras": "a"}]})
        with self.assertRaisesRegex(SpecError, "no existe"):
            build({"archivo": "a.mp4", "tras": "zz"})

    def test_odd_values_warn_and_still_mount(self):
        clips, _, notes = build({"archivo": "a.mp4", "dur": 2, "ajuste": "raro", "velocidad": -1, "brillo": 3,
                                 "entrada": "voltereta", "recorte": [4000, 100, 0, 0]})
        self.assertEqual((clips[0].fit, clips[0].speed, clips[0].enter, clips[0].crop),
                         ("cubrir", 1.0, ("fade", 4), [1920, 100, 0, 0]))
        self.assertEqual(len(notes), 5)

    def test_subtitles_and_text_are_images(self):
        clips, _, _ = build({"tipo": "texto", "tam": 40, "posicion": ["centro", 1000],
                             "subtitulos": [[1, 2, "hola"], [2, 3, "adiós"]]})
        self.assertEqual([(c.kind, c.f0, c.f1) for c in clips], [("imagen", 10, 20), ("imagen", 20, 30)])
        self.assertAlmostEqual(clips[0].x + clips[0].w / 2, 540, delta=2)
        self.assertAlmostEqual(clips[0].y + clips[0].h / 2, 1000, delta=2)


class BoxTest(unittest.TestCase):
    def test_fit(self):
        box = lambda **d: tracks.place(d, (1080, 1920), (1920, 1080))
        self.assertEqual([box()[k] for k in "xywh"], [0, 0, 1080, 1920])
        c = box(ajuste="contener")
        self.assertEqual([c[k] for k in "xywh"] + [c["fit"]], [0, 656, 1080, 608, "estirar"])
        self.assertEqual([box(tamano=[400, None], posicion=["derecha", 100])[k] for k in "xywh"], [680, 100, 400, 224])
        moving = box(tamano=[100, 100], posicion=[[[0, 0], [1, 50]], 0], ancla=[0.5, 0])
        self.assertEqual(moving["x"], [(0.0, -50.0, "lineal"), (1.0, 0.0, "lineal")])


class SoundTest(unittest.TestCase):
    def test_options(self):
        _, sounds, _ = build({"id": "v", "archivo": "a.mp4", "dur": 4, "velocidad": 2, "desde": 1,
                              "audio": {"volumen": [[0, 1], [2, "-20dB"]], "nivelar": -18}},
                             {"rol": "musica", "archivo": "m.mp3", "dur": 10, "volumen": "-20dB",
                              "ducking": {"con": "v", "db": -6, "rampa": [0.2, 1]}})
        v, m = sounds
        self.assertEqual((v.track, v.speed, v.src, v.level["lufs"], v.level["modo"]), ("v", 2.0, 1.0, -18.0, "ganancia"))
        self.assertAlmostEqual(values.at(v.volume, 2), 0.1)
        self.assertEqual((m.track, m.level["modo"], round(m.volume, 3)), ("musica", "loudnorm", 0.1))
        (a, b, left, down, up), = model.duck_windows(m, sounds)
        self.assertEqual((a, b, round(left, 2), down, up), (0.0, 4.0, 0.5, 0.2, 1))

    def test_ducking_only_where_it_is_heard(self):
        voice = Sound("v.wav", 2.0, 5.0, "voz")
        music = Sound("m.mp3", 0.0, 20.0, "musica", duck=tracks.ducking({"con": ["voz"], "umbral": -40, "rampa": 0.1}))
        windows = model.duck_windows(music, [voice, music], lambda s, db: [(2.0, 2.1), (2.1, 2.2), (6.0, 6.1)])
        self.assertEqual([w[:2] for w in windows], [(2.0, 2.2), (6.0, 6.1)])

    def test_duck_expression(self):
        e = model.duck_expr([(1, 2, 0.4, 0.5, 1.0)], 0.0)
        at = lambda t: eval("1" + e, {"clip": lambda x, a, b: min(max(x, a), b), "min": min, "t": t})
        self.assertEqual([round(at(t), 3) for t in (0, 0.75, 1, 2, 2.5, 3)], [1, 0.7, 0.4, 0.4, 0.7, 1])

    def test_tempo(self):
        self.assertEqual((sound.tempo(1), sound.tempo(3), sound.tempo(0.25)),
                         ("", "atempo=2,atempo=1.5", "atempo=0.5,atempo=0.5"))


class PiecesTest(unittest.TestCase):
    def clip(self, f0, f1, **kw):
        return Clip("x", f0, f1, **{"w": 1080, "h": 1920, **kw})

    def test_only_videos_cut_and_hidden_clips_are_dropped(self):
        p = Project("p", "", "", "", "10", 100, clips=[
            self.clip(0, 100, name="fondo"), self.clip(40, 60, layer=1, name="tapa"),
            self.clip(10, 20, layer=2, kind="imagen", alpha=True, name="texto")], changes={40: ("smoothup", 4)})
        self.assertEqual([(q.f0, q.f1, [c.name for c in q.clips], q.change) for q in model.pieces(p)],
                         [(0, 40, ["fondo", "texto"], None), (40, 60, ["tapa"], ("smoothup", 4, 40)),
                          (60, 100, ["fondo"], None)])

    def test_a_translucent_clip_does_not_hide(self):
        p = Project("p", "", "", "", "10", 10, clips=[self.clip(0, 10), self.clip(0, 10, layer=1, opacity=0.5)])
        self.assertEqual(len(model.pieces(p)[0].clips), 2)


if __name__ == "__main__":
    unittest.main()
