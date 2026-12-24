"""Draft.json rules that need no video or FFmpeg."""

import json
import sys
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import draft

FONT = Path(__file__).resolve().parents[1] / "ui" / "Manrope.ttf"


def missing(name):
    raise ValueError("Image is missing.")


def read(*edits, frames=600):
    return draft.read(json.dumps({"edits": edits}), frames, missing)[0]


class Drafts(unittest.TestCase):
    def test_times_and_boxes(self):
        edit, = read({"do": "zoom", "from": "00:01.30", "to": 10, "box": [80, 90, 40, 40]})
        self.assertEqual((edit["a"], edit["b"]), (90, 599))
        self.assertEqual(edit["box"], [0.8, 0.9, 0.2, 0.1])
        self.assertEqual(read({"do": "cut", "from": "1:15:00.00", "to": "75:01.00"}, frames=400000)[0]["a"], 270000)

    def test_every_problem_is_listed_once(self):
        with self.assertRaises(ValueError) as caught:
            read({"do": "sparkle", "from": 0, "to": 1}, {"do": "cut", "from": 2, "to": 1},
                 {"do": "image", "from": 0, "to": 1, "box": [0, 0, 10, 10], "image": "../../x.png"},
                 {"do": "zoom", "from": 0, "to": 1, "amount": 90}, {"do": "text", "from": 0, "to": 1, "color": "red;x", "text": "a"})
        for number in range(1, 6):
            self.assertIn(f"edit {number}:", str(caught.exception))

    def test_bad_files_are_refused(self):
        for text in ("", "{", "{}", '{"edits":3}', "[1]", '{"edits":[{"do":"cut","from":0,"to":10}]}'):
            with self.assertRaises(ValueError):
                draft.read(text, 600, missing)
        zoom = {"do": "zoom", "from": 0, "to": 2}
        with self.assertRaisesRegex(ValueError, "overlap"):
            read(zoom, dict(zoom, **{"from": 1}))

    def test_kept_edits_round_trip(self):
        edits = read({"do": "text", "from": 1, "to": 2, "text": "Café, 'quoted': 100%", "color": "pink"},
                     {"do": "zoom", "from": 3, "to": 4, "ease": "push", "box": [10, 20, 30, 40]})
        self.assertEqual(draft.read(draft.compact(edits), 600, missing)[0], edits)

    def test_long_text_stays_on_the_canvas(self):
        edit, = read({"do": "text", "from": 0, "to": 1, "text": "every word of this long caption should fit " * 4, "size": "large"})
        for size in ((1080, 1920), (1920, 1080)):
            picture, x, y = draft.layer(edit, size, FONT, missing)
            self.assertIsInstance(picture, Image.Image)
            self.assertTrue(x >= 0 and x + picture.width <= size[0], (x, picture.size))

    def test_guide_example_is_valid(self):
        example = next(line for line in draft.GUIDE.splitlines() if line.startswith("{"))
        edits, skipped = draft.read(example, 600, missing)
        self.assertEqual((len(edits), len(skipped)), (2, 1))


if __name__ == "__main__":
    unittest.main()
