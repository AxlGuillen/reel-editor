import unittest

from core.montage.anime import timeline as A
from core.montage.timeline import SpecError

F = A.FPS


def build(blocks, sources=("p",), dur=None, **kw):
    return A.build(blocks, list(sources), dur or {"a1": 4.0, "a2": 2.0}, **kw)


class TimeTest(unittest.TestCase):
    def test_seconds_and_refs(self):
        self.assertEqual(A.seconds("1:02:03.5"), 3723.5)
        self.assertEqual(A.ref("e53 17:47", ["e40", "e53"]), ("e53", 1067.0))
        self.assertEqual(A.ref("2:00", ["p"]), ("p", 120.0))
        with self.assertRaises(SpecError):
            A.ref("2:00", ["e40", "e53"])


class BuildTest(unittest.TestCase):
    def test_times_come_from_the_voice(self):
        cut = build([{"voz": "a1", "tomas": [["10", 2.0], ["20"]]}, {"original": ["30", "35"]},
                     {"voz": "a2", "tomas": [["40"]]}])
        self.assertEqual([s.frames for s in cut.shots],
                         [round(2.15 * F), round((0.15 + 4.0 + 0.30 - 2.15) * F), round(5 * F), round(2.45 * F)])
        self.assertEqual([s.role for s in cut.shots], ["bg", "bg", "orig", "bg"])
        self.assertAlmostEqual(cut.voices[0][1], 0.15)
        self.assertAlmostEqual(cut.voices[1][1], cut.shots[3].f0 / F + 0.15)
        self.assertAlmostEqual(cut.origs[0][0], cut.shots[2].f0 / F)
        self.assertEqual(cut.total_frames, sum(s.frames for s in cut.shots))

    def test_picture_replaced_over_the_original(self):
        cut = build([{"original": ["10", "20"], "imagen": [["50", 4], ["60"]]}])
        self.assertEqual([(s.src, s.vsrc) for s in cut.shots], [(10, 50), (14, 60)])

    def test_tail_runs_into_the_next_original(self):
        cut = build([{"voz": "a1", "tomas": [["10"]], "desemboca": 2}, {"original": ["30", "33"]}])
        self.assertEqual((cut.shots[1].vsrc, cut.shots[1].frames), (28.0, round(2 * F)))

    def test_bad_blocks(self):
        for blocks in ([{"voz": "a1", "tomas": [["10", 9.0], ["20"]]}],       # past the voice
                       [{"voz": "a1", "tomas": [["10"], ["20"]]}],            # «hasta» missing
                       [{"voz": "zz", "tomas": [["10"]]}],
                       [{"original": ["20", "10"]}],
                       []):
            with self.assertRaises(SpecError, msg=blocks):
                build(blocks)


class SegmentTest(unittest.TestCase):
    SCENES = {"p": [{"id": 1, "start": 0, "end": 12}, {"id": 2, "start": 12, "end": 40}]}

    def test_cut_at_scene_changes_and_split_long_ones(self):
        cut = build([{"original": ["10", "20"]}])
        segs = A.segments(cut, self.SCENES)
        # 10–12 (B) and 12–20 (8 s > 5.5: B then C)
        self.assertEqual([s.framing for s in segs], ["B", "B", "C"])
        self.assertEqual(sum(s.frames for s in segs), cut.total_frames)
        self.assertEqual([s.f0 for s in segs], [0, segs[0].frames, segs[0].frames + segs[1].frames])

    def test_framing_of_the_shot_wins_over_the_range(self):
        cut = build([{"original": ["1", "4"], "encuadre": "A", "foco": 0.2}])
        segs = A.segments(cut, {}, [{"fuente": "p", "desde": 0, "hasta": 9, "encuadre": "C"}])
        self.assertEqual([(s.framing, s.focus) for s in segs], [("A", 0.2)])

    def test_scene_report(self):
        cut = build([{"voz": "a2", "tomas": [["11.5"]]}, {"voz": "a2", "tomas": [["3"]]},
                     {"voz": "a2", "tomas": [["6"]]}])
        warnings, repeated = A.scene_report(cut, self.SCENES)
        self.assertEqual(len(warnings), 1)
        self.assertEqual(len(repeated), 1)


class TextTest(unittest.TestCase):
    def test_orig_events_move_to_the_timeline(self):
        cut = build([{"voz": "a2", "tomas": [["1"]]}, {"original": ["10", "14"]}])
        start = cut.shots[1].f0 / F
        (a, z, text), = A.orig_events(cut, {"p": [(9.0, 11.0, "hola"), (50, 51, "no")]})
        self.assertAlmostEqual(a, start)
        self.assertAlmostEqual(z, start + 1.0)
        self.assertEqual(text, "hola")

    def test_voice_words_are_grouped_and_fixed(self):
        words = [{"w": w, "s": i * 0.4, "e": i * 0.4 + 0.3} for i, w in enumerate(
            [" Dia", " 11.", " Recordando", " lo", " cruel", " que", " es", " el", " anime."])]
        events = A.voice_events([("a1", 2.0)], {"a1": words}, {"Dia": "Día", "11": "once"})
        texts = [t for _, _, t in events]
        self.assertEqual(texts[0], "Día once")
        self.assertEqual(" ".join(texts[1:]), "Recordando lo cruel que es el anime")
        self.assertTrue(all(z <= events[i + 1][0] + 1e-9 for i, (_, z, _) in enumerate(events[:-1])))

    def test_music_pauses_and_ends_with_the_piece(self):
        holes = A.music_holes([(10, 15), (20, 22)], 30, 100)
        self.assertEqual(holes[:2], [(0.0, 10, 0.0), (15, 20, 10.0)])
        self.assertAlmostEqual(holes[2][2], 100 - 8 - 0.3)

    def test_short_piece_jumps_back_instead_of_going_silent(self):
        self.assertAlmostEqual(A.music_holes([(20, 25)], 40, 30)[1][2], 30 - 15 - 0.3)
        self.assertAlmostEqual(A.music_holes([(20, 25)], 40, 30, cover=False)[1][2], 20.0)


if __name__ == "__main__":
    unittest.main()
