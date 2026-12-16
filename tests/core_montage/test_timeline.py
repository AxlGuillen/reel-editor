import unittest

from core.montage import align
from core.montage import timeline as T

XF = {"entrada": "smoothup", "salida": "smoothdown", "dur": 0.4}


def build(**kw):
    base = dict(fps=10, voices=T.place_voice([{"path": "v.wav", "dur": 20.0}]),
                starts=[("a", 0.0), ("full", 5.0), ("b", 8.0)], full_ids={"full"},
                bottom={"continuo": {"source": "gp", "desde": 2.0}}, durations={"gp": 100.0}, transition=XF)
    base.update(kw)
    return T.build(**base)


class TimelineTest(unittest.TestCase):
    def test_full_screen_stops_the_continuous_gameplay(self):
        tl = build()
        self.assertEqual(tl.total_frames, 200)
        self.assertEqual([(p.f0, p.f1, p.slide, p.full) for p in tl.pieces],
                         [(0, 50, "a", False), (50, 80, "full", True), (80, 200, "b", False)])
        self.assertEqual(tl.pieces[2].src, 7.0)                       # resumes where it stopped
        self.assertEqual([p.transition for p in tl.pieces], [None, "smoothup", "smoothdown"])
        self.assertEqual(tl.full_ranges(), [(5.0, 8.0)])
        self.assertAlmostEqual(tl.used["gp"], 19.0)

    def test_gameplay_too_short(self):
        with self.assertRaisesRegex(T.SpecError, "necesita"):
            build(durations={"gp": 18.0})

    def test_cuts_and_rest_slide(self):
        self.assertEqual(T.slide_starts([("a", 1.0), ("b", 9.0)], {"a": {"hasta": 3, "luego": "r"}}, "r"),
                         [("r", 0.0), ("a", 1.0), ("r", 4.0), ("b", 9.0)])
        self.assertEqual(T.slide_starts([("a", 0.5)]), [("a", 0.0)])
        with self.assertRaises(T.SpecError):
            T.slide_starts([("a", 0.0), ("b", 2.0)], {"a": {"hasta": 5, "luego": "r"}})

    def test_timed_spans_keep_running_under_a_full_screen(self):
        tl = build(bottom={"tramos": [{"source": "x", "en": 0, "desde": 1.0},
                                      {"source": "y", "en": "full", "offset": 1.0, "desde": 4.0}]},
                   durations={"x": 10.0, "y": 100.0})
        after = next(p for p in tl.pieces if p.slide == "b")
        self.assertEqual((after.source, after.src), ("y", 6.0))

    def test_span_longer_than_its_clip(self):
        with self.assertRaisesRegex(T.SpecError, "pide hasta"):
            build(bottom={"tramos": [{"source": "x", "en": 0, "desde": 85.0}]}, durations={"x": 100.0})
        with self.assertRaisesRegex(T.SpecError, "segundo 0"):
            build(bottom={"tramos": [{"source": "x", "en": 1.0}]}, durations={"x": 100.0})

    def test_moment_pauses_the_voice(self):
        tl = build(moments=[{"path": "m.mp4", "en": "b", "offset": 2.0, "desde": 1.0, "dur": 3.0}],
                   durations={"gp": 100.0, "m.mp4": 10.0})
        self.assertEqual(tl.total_frames, 230)
        self.assertEqual([(v["src0"], v["src1"], v["at"]) for v in tl.voice], [(0.0, 10.0, 0.0), (10.0, 20.0, 13.0)])
        m = next(p for p in tl.pieces if p.moment == 0)
        self.assertEqual((m.f0, m.f1, m.source, m.src, m.slide), (100, 130, "m.mp4", 1.0, "b"))
        after = tl.pieces[-1]
        self.assertEqual((after.f0, after.src), (130, 9.0))           # gameplay paused during the moment

    def test_moment_at_a_slide_start_holds_that_slide(self):
        tl = build(moments=[{"path": "m.mp4", "en": "b", "dur": 2.0}], durations={"gp": 100.0, "m.mp4": 10.0})
        self.assertEqual(next(s for s in tl.slides if s.id == "b").f0, 80)
        with self.assertRaisesRegex(T.SpecError, "completa"):
            build(moments=[{"path": "m.mp4", "en": "full", "dur": 1.0}], durations={"gp": 100.0, "m.mp4": 10.0})

    def test_music_plan(self):
        self.assertEqual(T.music_plan([100, 100], 250, 3), [0, 1, 0])
        self.assertEqual(T.music_plan([100, 100], 150, 3), [0, 1])
        self.assertEqual(T.music_plan([50], 400, 3, loop=False), [0])

    def test_speed_uses_more_of_the_source(self):
        tl = build(bottom={"continuo": {"source": "gp", "desde": 2.0, "velocidad": 3.0}})
        self.assertEqual(tl.pieces[2].src, 2.0 + 5 * 3)
        self.assertAlmostEqual(tl.used["gp"], 2.0 + 17 * 3)

    def test_every_section_is_optional(self):
        tl = T.build(fps=10, voices=[], starts=[], full_ids=set(), bottom=None, durations={}, length=4.0)
        self.assertEqual((tl.total_frames, len(tl.pieces), tl.pieces[0].source), (40, 1, None))


class AlignTest(unittest.TestCase):
    def test_voice_times(self):
        text = "⟦lamina:a⟧ Hola a todos. ⟦lamina:b⟧ Esta es la guía."
        heard = [(w, i, i + 0.5) for i, w in enumerate("Hola a todos esta es la guia".split())]
        data, ratio = align.voice_times(text, heard, 8.0)
        self.assertEqual(ratio, 1.0)
        self.assertEqual(data["laminas"]["a"]["inicio"], 0.0)
        self.assertEqual(data["laminas"]["b"], {"inicio": 2.85, "dur": 5.15, "palabras": [
            ["esta", 0.15], ["es", 1.15], ["la", 2.15], ["guia", 3.15]]})


if __name__ == "__main__":
    unittest.main()
