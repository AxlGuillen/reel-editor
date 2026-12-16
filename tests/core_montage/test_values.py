import unittest

from core.montage import values as V
from core.montage.timeline import SpecError


class ValuesTest(unittest.TestCase):
    def tearDown(self):
        V.take_notes()

    def test_volume(self):
        self.assertAlmostEqual(V.factor("-6dB"), 0.5012, 3)
        self.assertEqual(V.factor(0.4), 0.4)
        with self.assertRaises(SpecError):
            V.factor("fuerte")

    def test_keyframes(self):
        v = V.parse([[2, 10], [0, 0], [4, 10], [5, 0, "fijo"]])
        self.assertEqual([V.at(v, t) for t in (-1, 0, 1, 3, 4.9, 5, 9)], [0, 0, 5, 10, 10, 0, 0])
        self.assertEqual(V.at(V.parse([[0, 0], [2, 1, "suave"]]), 0.5), 0.15625)
        self.assertEqual(V.parse([[0, 7]]), 7)                      # one keyframe is a fixed value

    def test_expression_is_the_same_curve(self):
        v = V.parse([[0, 1], [1, 3], [2, 2, "suave"], [3, 5, "fijo"]])
        env = {"clip": lambda x, a, b: min(max(x, a), b), "gte": lambda a, b: float(a >= b)}
        for t in (0, 0.3, 1, 1.7, 2.9, 3, 8):
            self.assertAlmostEqual(eval(V.expr(v, "t", 0.5), {**env, "t": t - 0.5}), V.at(v, t), 4)

    def test_odd_ease_is_a_warning(self):
        self.assertEqual(V.at(V.parse([[0, 0], [2, 2, "rebote"]]), 1), 1)
        self.assertIn("rebote", V.take_notes()[0])


if __name__ == "__main__":
    unittest.main()
