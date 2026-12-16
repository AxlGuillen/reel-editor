"""Line breaking of the texts."""
import unittest

from PIL import ImageFont

from core.montage import text


class WrapTest(unittest.TestCase):
    font = ImageFont.truetype(text.font_path("Poppins-ExtraBold.ttf"), 70)

    def test_two_even_rows_with_the_short_one_first(self):
        for line, rows in (("la ambición de los hombres", ["la ambición", "de los hombres"]),
                           ("pero tampoco lo dejaba vivir", ["pero tampoco", "lo dejaba vivir"])):
            self.assertEqual(text.wrap(line, self.font, 940), rows)

    def test_a_long_text_takes_more_rows_and_fits(self):
        rows = text.wrap("una frase bastante más larga que de ninguna manera cabe en solo dos renglones", self.font, 940)
        self.assertGreater(len(rows), 2)
        self.assertTrue(all(self.font.getbbox(r)[2] <= 940 for r in rows))


if __name__ == "__main__":
    unittest.main()
