"""Blocks (voices and clips in order), the playlist under them, and what goes stuck to a clip:
credit with platform, automatic subtitles, swear words, blurred filling."""
import tempfile
import unittest
from unittest import mock

from PIL import Image, ImageFont

from core.montage import captions, media, model, sound, text, tracks
from core.montage import timeline as T
from core.montage.model import Clip, Sound

XF = {"entrada": "smoothup", "salida": "smoothdown", "dur": 0.4}


def build(blocks, gap=0.5, fps=10, **kw):
    """blocks: seconds of voice, or (seconds, clip name)."""
    items = [{"clip": isinstance(b, tuple), "dur": b[0] if isinstance(b, tuple) else b, "part": f"p{i}",
              "path": b[1] if isinstance(b, tuple) else f"v{i}.wav"} for i, b in enumerate(blocks)]
    placed, parts, end = T.sequence(items, gap)
    voices = T.place_voice([{"path": b["path"], "dur": b["dur"], "start": b["at"]} for b in placed if not b["clip"]])
    moments = [{"path": b["path"], "en": b["at"], "dur": b["dur"], "video": "abajo"} for b in placed if b["clip"]]
    times = kw.pop("times", {"p0": [["a", 0]]})
    base = dict(fps=fps, voices=voices, starts=T.slide_starts(T.part_times(times, parts)), full_ids={"full"},
                moments=moments, bottom=None, durations={b["path"]: 99.0 for b in placed}, voice_end=end, transition=XF)
    base.update(kw)
    return T.build(**base)


class BlocksTest(unittest.TestCase):
    def test_everything_goes_in_order_with_its_gap(self):
        tl = build([2.0, (3.0, "c1"), (1.0, "c2"), 2.0], times={"p0": [["a", 0], ["b", 1]], "p3": [["c", 0.5]]}, tail=1.0)
        self.assertEqual([(m.f0, m.f1) for m in tl.moments], [(25, 55), (60, 70)])
        self.assertEqual([round(v["at"], 3) for v in tl.voice], [0.0, 7.5])
        self.assertEqual([(s.id, s.f0) for s in tl.slides], [("a", 0), ("b", 10), ("c", 80)])
        self.assertEqual(tl.total_frames, 105)

    def test_without_gap_the_next_part_does_not_start_with_the_clip(self):
        tl = build([2.0, (3.0, "c1"), 2.0], gap=0.0, times={"p0": [["a", 0]], "p2": [["b", 0]]})
        self.assertEqual([(s.id, s.f0) for s in tl.slides], [("a", 0), ("b", 50)])
        self.assertEqual(tl.total_frames, 70)

    def test_it_may_start_and_end_with_clips(self):
        tl = build([(3.0, "c1"), 2.0, (1.0, "c2")], times={"p1": [["a", 0]]})
        self.assertEqual(([(m.f0, m.f1) for m in tl.moments], tl.total_frames), ([(0, 30), (60, 70)], 70))

    def test_odd_lengths_do_not_drift(self):
        # 2.016 s at 30 fps: whole frames would lose half of one in each clip.
        tl = build([1.0, *[(2.016, f"c{k}") for k in range(8)], 1.0], gap=0.3, fps=30)
        self.assertEqual(tl.moments[-1].f1, round((1 + 0.3 * 8 + 2.016 * 8) * 30))

    def test_unknown_part(self):
        with self.assertRaisesRegex(T.SpecError, "p9"):
            build([2.0], times={"p0": [["a", 0]], "p9": [["b", 0]]})

    def test_full_slide_gives_way_to_the_resting_one_under_a_clip(self):
        tl = build([2.0, (3.0, "c1"), 2.0], times={"p0": [["full", 0]], "p2": [["a", 0]]}, rest="r")
        self.assertEqual([(s.id, s.f0, s.f1, s.skip) for s in tl.slides],
                         [("full", 0, 25, 0), ("r", 25, 55, 0), ("full", 55, 60, 55), ("a", 60, 80, 0)])
        self.assertEqual([p.transition for p in tl.pieces], [None, "smoothdown", "smoothup", "smoothdown"])
        short = build([2.0, (3.0, "c1"), 2.0], times={"p0": [["full", 0]], "p2": [["a", 0]]}, rest="r",
                      transition={**XF, "minimo": 0.6})
        self.assertEqual([p.transition for p in short.pieces], [None, "smoothdown", None, "smoothdown"])

    def test_between_two_full_screens(self):
        kw = dict(times={"p0": [["full", 0], ["full2", 1]]}, full_ids={"full", "full2"})
        self.assertEqual([p.transition for p in build([2.0], **kw).pieces], [None, None])
        tl = build([2.0], transition={**XF, "entre": "slideleft"}, **kw)
        self.assertEqual([p.transition for p in tl.pieces], [None, "slideleft"])

    def test_playlist_stops_under_what_covers_it_and_goes_around(self):
        items = [{"source": "x", "desde": 4.0, "hasta": 5.0}, {"source": "y", "desde": 0.0, "hasta": 2.0}]
        kw = dict(times={"p0": [["a", 0]], "p2": [["a", 0]]}, durations={"x": 9.0, "y": 9.0, "c1": 9.0})
        tl = build([2.0, (1.0, "c1"), 2.0], bottom={"continuo": items, "bucle": True}, **kw)
        self.assertEqual([(p.f0, p.f1, p.source, round(p.src, 2)) for p in tl.pieces],
                         [(0, 10, "x", 4.0), (10, 25, "y", 0.0), (25, 35, "c1", 0.0), (35, 40, "y", 1.5),
                          (40, 50, "x", 4.0), (50, 60, "y", 0.0)])
        with self.assertRaisesRegex(T.SpecError, "necesita"):
            build([2.0, (1.0, "c1"), 2.0], bottom={"continuo": items}, **kw)

    def test_a_change_of_file_does_not_shorten_the_transition(self):
        items = [{"source": "x", "hasta": 0.1}, {"source": "y", "hasta": 9.0}]
        tl = build([4.0], times={"p0": [["full", 0], ["a", 2]]}, bottom={"continuo": items}, durations={"x": 9.0, "y": 9.0})
        self.assertEqual([(p.f0, p.transition, p.window) for p in tl.pieces],
                         [(0, None, 20), (20, "smoothdown", 20), (21, None, 0)])


WORDS = [("Hola,", 1.0, 1.2), ("puta", 1.2, 1.5), ("mierda.", 1.5, 2.0), ("Son", 2.5, 2.7), ("unos", 2.7, 2.8),
         ("Cabrones", 2.8, 3.2), ("Beltran", 3.2, 3.6)]


class CaptionsTest(unittest.TestCase):
    def of(self, subtitles=None, censorship=None, src=0.0, dur=10.0, speed=1.0):
        with mock.patch.object(captions, "hear", lambda p, o: WORDS), \
                mock.patch.object(media, "probe", lambda p: media.Media(1920, 1080, 60.0, 30.0, True)):
            return captions.of("a.mp4", src, dur, speed, subtitles, censorship)

    def test_lines(self):
        got = self.of({"palabras": 3, "cambios": {"beltrán": "Baldu"}})
        self.assertEqual(got.lines, [(1.0, 2.0, "Hola, puta mierda."), (2.5, 3.2, "Son unos Cabrones"), (3.2, 3.6, "Baldu")])
        self.assertEqual((got.heard, got.dips), (got.lines, []))

    def test_swear_words_are_covered_and_lowered(self):
        got = self.of({"palabras": 3}, True, src=1.0, speed=2.0)
        self.assertEqual([t for _, _, t in got.lines], ["Hola, put4 m13rd4.", "Son unos C4br0n3s", "Beltran"])
        self.assertEqual(got.heard[0][2], "Hola, puta mierda.")
        self.assertEqual([(round(a, 3), round(b, 3), v) for a, b, v in got.dips],
                         [(0.05, 0.3, 0.12), (0.2, 0.55, 0.12), (0.85, 1.15, 0.12)])
        mine = self.of({"palabras": 9}, {"palabras": ["beltran"], "vocales": {"a": "@"}, "volumen": 0})
        self.assertEqual((mine.lines[-1][2], mine.dips[-1][2]), ("Son unos C@brones Beltr@n", 0))

    def test_lines_by_hand_and_nothing_asked(self):
        got = self.of({"lineas": [[0, 2, "una puta línea"]]}, True)
        self.assertEqual(([x[2] for x in got.lines], got.heard, len(got.dips)), (["una put4 línea"], None, 3))
        with mock.patch.object(captions, "hear", side_effect=AssertionError("no hacía falta oír")):
            self.assertEqual(captions.of("a.mp4", 0, 9, 1, {"lineas": [[0, 2, "x"]]}, None).lines, [(0.0, 2.0, "x")])
            self.assertEqual(captions.of("a.mp4", 0, 9, 1, None, None), captions.Caption())

    def test_whisper_is_asked_once_per_file(self):
        from modules.subtitles import processor
        folder = tempfile.mkdtemp(prefix="oido-")
        said = [{"words": [{"word": "hola", "start": 0.0, "end": 0.0}]}]
        with mock.patch.object(captions, "KEEP", folder), mock.patch.object(media, "stamp", lambda p: [p, 1]), \
                mock.patch.object(processor, "transcribe", return_value=said) as ask:
            self.assertEqual(captions.hear("a.mp4", {}), captions.hear("a.mp4", {"palabras": 2}))
            self.assertEqual(ask.call_count, 1)
            captions.hear("a.mp4", {"modelo": "small"})
            self.assertEqual(ask.call_count, 2)


class StuckTest(unittest.TestCase):
    class Ctx:
        rate, canvas, lufs, marks, data = 10.0, (1080, 1920), -16.0, {}, {}

        def __init__(self):
            self.work = tempfile.mkdtemp(prefix="pegado-")

        def file(self, p, what):
            return p

        def anchor(self, where):
            return float(where)

    def build(self, *items):
        ctx = self.Ctx()
        with mock.patch.object(media, "probe", lambda p: media.Media(1920, 1080, 60.0, 30.0, True)):
            return tracks.Tracks(list(items), ctx).build(20.0)

    def test_a_clip_of_a_track_carries_its_credit_and_subtitles(self):
        clips, sounds = self.build({"archivo": "a.mp4", "en": 2, "dur": 4, "tamano": [540, 600], "posicion": [100, 200],
                                    "credito": ["kick", "baldu"], "subtitulos": [[1, 2, "hola"]],
                                    "audio": {"bajar": [[1, 2]], "limite": "-1dB"}})
        video, badge, line = clips
        self.assertEqual((badge.x, badge.y, badge.f0, badge.f1), (124, 224, 20, 60))
        self.assertEqual((line.f0, line.f1), (30, 40))
        self.assertAlmostEqual(line.x + line.w / 2, 370, delta=2)
        self.assertTrue(video.layer < badge.layer < line.layer)
        self.assertAlmostEqual(sounds[0].limit, 0.891, places=3)
        (a, b, left, _, _), = model.duck_windows(sounds[0], sounds)
        self.assertEqual((round(a, 2), round(b, 2), left), (2.95, 4.05, 0.12))

    def test_credit_styles(self):
        ctx, clip = self.Ctx(), Clip("a.mp4", 0, 10, 1080, 1240, y=680)
        ctx.data = {"credito": {"plataformas": {"kick": ["#ff0000", "white"]}}}
        with Image.open(tracks.credit(ctx, ["kick", "x"], clip)[0].path) as im:
            self.assertEqual(im.getpixel((30, 3))[:3], (255, 0, 0))
        low, = tracks.credit(ctx, {"plataforma": "twitch", "texto": "x", "desde_abajo": 70}, clip)
        self.assertEqual((low.x, low.y), (24, 1850))

    def test_filling(self):
        box = lambda **d: tracks.place({"ajuste": "contener", "tamano": [1080, 1240], **d}, (1080, 1920), (1920, 1080))
        got = box(relleno=True)
        self.assertEqual((got["w"], got["h"]), (1080, 1240))
        self.assertIn("boxblur=24:2,eq=brightness=-0.3[bg];[b]scale=1080:608[fg];[bg][fg]overlay=0:316", got["geometry"])
        self.assertNotIn("boxblur", box(relleno={"difuso": 0})["geometry"])
        self.assertTrue(box(relleno="#102030")["geometry"].endswith("pad=1080:1240:0:316:0x102030"))
        self.assertNotIn("geometry", box())

    def test_limit_goes_after_the_volume(self):
        p = model.Project("p", "", "", "", "10", 10)
        s = Sound("a.wav", 0.0, 1.0, volume=2.0, limit=0.9)
        with mock.patch.object(media, "probe", lambda q: media.Media(0, 0, 0.0, 1.0, True)):
            graph = " ".join(sound.mix_command(p, (0.0, 1.0, {}), [(s, s.path, 0.0, 6.0, [])], "o.wav"))
        self.assertRegex(graph, r"volume=6.00dB,volume=2\.0+,alimiter=limit=0.9:level=0")


class RowsTest(unittest.TestCase):
    def test_full_rows_and_a_box_per_row(self):
        font = ImageFont.truetype(text.font_path("arialbd.ttf"), 46)
        line = "Ni uno ha parado a Nate, ni uno, ni entre tres"
        self.assertEqual(text.fill(line, font, 940), ["Ni uno ha parado a Nate, ni uno, ni entre", "tres"])
        folder = tempfile.mkdtemp(prefix="renglon-")
        one, = text.draw("hola", tracks.SUBTITLE, folder)
        two, = text.draw(line, tracks.SUBTITLE, folder)
        self.assertEqual(two.bh - one.bh, 64)
        with Image.open(two.path) as im:                    # beside the short row there is no box
            self.assertEqual(im.getpixel((two.ox + 30, two.oy + 90))[3], 0)
            self.assertGreater(im.getpixel((two.ox + 30, two.oy + 3))[3], 0)


if __name__ == "__main__":
    unittest.main()
