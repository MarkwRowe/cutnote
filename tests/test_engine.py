"""Requests and creator styles become notes for the editor. No media tools or model server needed."""

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import actions, brain, models, styles  # noqa: E402

BOX = [0.4, 0.3, 0.2, 0.2]


def clip(peaks=(0.5,) * 100, notes=(), edits=(), audio="aac", frames=1800):
    return dict(frames=frames, peaks=list(peaks), audio=audio, aspect="9:16", notes=list(notes), edits=list(edits))


def ask(text, rng=(240, 419), rect=BOX, frame=300, model=None, video=None):
    item = dict(text=text, range=rng, frame=frame, rect=rect)
    return brain.understand(video or clip(), [item], model)


def notes(plan):
    return [n for s in plan["steps"] for n in s["notes"]]


class Requests(unittest.TestCase):
    def test_everyday_wording_becomes_precise_notes(self):
        (note,) = notes(ask("highlight this in yellow"))
        self.assertEqual(note, dict(a=240, b=419, frame=300, rect=BOX, tag="Graphics",
                                    text="Outline the boxed area in yellow and keep the outline on it as it moves."))
        (note,) = notes(ask("blur everyone's faces", rng=None, rect=None))
        self.assertEqual((note["a"], note["b"], note["rect"], note["text"]),
                         (0, 1799, None, "Whole video: Blur every face and keep it covered as it moves."))
        (note,) = notes(ask("add big bouncy captions at the top", rng=None, rect=None))
        self.assertEqual(note["tag"], "Captions")
        self.assertTrue(note["text"].startswith("Whole video: Pop captions (big bold words"))
        self.assertIn("at the top of the frame", note["text"])
        zoom, look = notes(ask("punch in 20% here and make it black and white", rng=None, rect=None))
        self.assertEqual((zoom["a"], zoom["b"], zoom["tag"], zoom["text"]), (300, 300, "Zoom", "Punch in 20%."))
        self.assertEqual((look["tag"], look["text"]), ("Color", "Whole video: Make it black and white."))
        (text,) = notes(ask("write 'NO WAY' over the first two seconds", rng=None, rect=None))
        self.assertEqual((text["a"], text["b"]), (0, 119))
        self.assertEqual(text["text"], "First 2 s: Show the text “NO WAY” in the middle in pop style.")
        (cut,) = notes(ask("cut this"))
        self.assertEqual((cut["a"], cut["b"], cut["tag"], cut["text"]), (240, 419, "Timing", "Cut this section."))
        self.assertEqual(notes(ask("pixelate this"))[0]["text"], "Pixelate the boxed area and keep it covered as it moves.")
        self.assertEqual(notes(ask("turn the sound down 6 db"))[0]["text"], "Lower the volume by 6 dB.")

    def test_subject_words_are_kept_without_a_box(self):
        plan = ask("highlight the iron ore", rng=None, rect=None)
        (note,) = notes(plan)
        self.assertEqual(note["text"], "Outline the subject in yellow and keep the outline on it as it moves."
                                       "\nAsked: “highlight the iron ore”")
        self.assertIn("Draw a box", plan["tips"][0])
        plan = ask("cut here", rng=None, rect=None)
        self.assertEqual(notes(plan)[0]["text"], "Cut at this moment.")
        self.assertIn("Select the part", plan["tips"][0])

    def test_styles_by_everyday_name(self):
        for text, key in [("edit it like a MrBeast video", "challenge"), ("make this a gym edit", "gym"),
                          ("cut it like a podcast clip", "podcast"), ("documentary style please", "documentary"),
                          ("minecraft lets play", "playthrough")]:
            plan = ask(text, rng=None, rect=None)
            self.assertEqual(plan["style"], key, text)
            self.assertEqual(plan["steps"][0]["id"], "brief", text)

    def test_unread_requests_are_handed_off_not_guessed(self):
        plan = ask("make it feel more emotional")
        self.assertEqual((plan["steps"], plan["waiting"]), ([], [1]))
        self.assertIn("Reply with the JSON only", plan["handoff"])
        self.assertIn("make it feel more emotional", plan["handoff"])
        self.assertLess(len(plan["handoff"]), 4500)

    def test_forgiving_with_weak_answers(self):
        chatty = 'Sure! Here you go:\n```json\n{"steps":[{"do":"Highlight","when":"Selection","where":"Box",' \
                 '"style":"Glowing","color":"Yellow"},{"do":"zoom","when":"now","where":"frame","amount":"20%"}]}\n```'
        glow, zoom = actions.read_answer(chatty)
        self.assertEqual((glow["do"], glow["style"], glow["color"]), ("highlight", "glow", "yellow"))
        self.assertEqual(zoom["amount"], 1.2)
        self.assertEqual(actions.read_answer('[{"action":"mask","when":"clip","where":"faces","style":"pixelated"}]')[0]["style"], "pixelate")
        self.assertEqual(actions.read_answer({"do": "zoom", "amount": 5})[0]["amount"], 1.05)
        with self.assertRaises(actions.Question):
            actions.read_answer('{"steps": [], "question": "Which person?"}')
        with self.assertRaises(actions.Unclear):
            actions.read_answer('{"steps":[{"do":"teleport"}]}')
        with self.assertRaises(actions.Unclear):
            actions.read_answer("I can't help with that.")

    def test_pasted_answer_from_any_ai_app(self):
        item = dict(text="make the part where I fall feel dramatic", range=(240, 419), frame=300, rect=BOX)
        reply = 'Here is the JSON:\n{"steps":[{"note":1,"do":"zoom","when":"selection","where":"box","style":"smooth","amount":1.3}]}'
        plan = brain.answer(clip(), [item], reply)
        (note,) = notes(plan)
        self.assertEqual(note["text"], "Ease into a zoom of 30% on the boxed area.\n"
                                       "Asked: “make the part where I fall feel dramatic”")
        self.assertEqual((plan["handoff"], plan["waiting"]), (None, []))

    def test_accept_adds_notes_only(self):
        video = dict(clip(), notes=[], edits=[{"kind": "cut", "a": 0, "b": 10}], version=3)
        plan = ask("blur this and add pop captions", video=video)
        result = brain.apply(video, plan["steps"])
        self.assertEqual(result["added"], 2)
        self.assertEqual([n["tag"] for n in video["notes"]], ["Graphics", "Captions"])
        self.assertTrue(all(len(n["id"]) == 36 and n["done"] is False and n["images"] == [] for n in video["notes"]))
        self.assertEqual(video["edits"], [{"kind": "cut", "a": 0, "b": 10}])
        with self.assertRaises(ValueError):
            brain.apply(video, [dict(notes=[dict(a=5, b=1, text="x")])])
        with self.assertRaises(ValueError):
            brain.apply(video, [dict(notes=[dict(a=1, b=5, text=" ")])])


class Plans(unittest.TestCase):
    def speech(self):
        # 30 s of speech with a silent first second and pauses every five seconds.
        peaks = [0.6] * 3000
        for start in (0, 500, 1000, 1500, 2000):
            peaks[start:start + 100] = [0.02] * 100
        peaks[1200:1210] = [1.0] * 10
        return peaks

    def test_short_form_plan_is_notes(self):
        marked = dict(id="n1", rect=BOX, done=False, a=600, b=650, frame=620)
        result = styles.plan("challenge", clip(self.speech(), [marked]))
        ids = [s["id"] for s in result["steps"]]
        self.assertEqual(ids, ["brief", "opening", "pauses", "captions", "zooms", "highlights", "color"])
        self.assertTrue(all("edits" not in s for s in result["steps"]))
        brief = result["steps"][0]["notes"][0]
        self.assertIn("\n- Say the goal", brief["text"])
        self.assertNotIn("\\n", brief["text"])
        pauses = result["steps"][2]["notes"]
        self.assertEqual(len(pauses), 1)
        self.assertRegex(pauses[0]["text"], r"Trim these pauses .*\d\d:\d\d\.\d\d–\d\d:\d\d\.\d\d")
        zooms = result["steps"][4]["notes"]
        self.assertTrue(1 <= len(zooms) <= styles.MAX_ZOOMS)
        self.assertTrue(all(z["tag"] == "Zoom" and z["text"].startswith("Punch in 14%") for z in zooms))
        for step in result["steps"]:
            for note in step["notes"]:
                self.assertLessEqual(note["a"], note["frame"])
                self.assertLessEqual(note["frame"], note["b"])
        calm = styles.plan("documentary", clip(self.speech()))
        self.assertEqual(calm["steps"][1]["id"], "framing")
        self.assertEqual(calm["steps"][1]["settings"], {"aspect": "16:9"})
        skipped = styles.plan("challenge", clip(self.speech()), skip=("pauses", "color"))
        self.assertNotIn("pauses", [s["id"] for s in skipped["steps"]])

    def test_silent_clip(self):
        result = styles.plan("vlog", clip([0] * 3000, audio=None))
        self.assertIn("no sound", " ".join(result["missing"]))
        self.assertEqual([s["id"] for s in result["steps"]], ["brief"])


class FakeModel(BaseHTTPRequestHandler):
    replies = []
    seen = []

    def do_GET(self):
        body = {"models": [{"name": "tiny:1b"}]} if self.path == "/api/tags" else {"data": [{"id": "mini"}]}
        self._send(200, body)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeModel.seen.append((self.path, body))
        status, text = FakeModel.replies.pop(0)
        if status != 200:
            return self._send(status, {"error": "unsupported"})
        if self.path == "/api/chat":
            return self._send(200, {"message": {"content": text}})
        self._send(200, {"choices": [{"message": {"content": text}}]})

    def _send(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


class Models(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        FakeModel.seen.clear()

    def test_small_model_retry_and_notes(self):
        FakeModel.replies[:] = [(200, "I think you want a blur."),
                                (200, '{"steps":[{"note":1,"do":"mask","when":"selection","where":"box","style":"blur"}]}')]
        settings = dict(kind="ollama", url=self.url, model="tiny:1b")
        plan = ask("make the license plate unreadable", model=settings)
        (note,) = notes(plan)
        self.assertEqual(note["text"], "Blur the boxed area and keep it covered as it moves.\n"
                                       "Asked: “make the license plate unreadable”")
        first, second = (body for _, body in FakeModel.seen)
        self.assertEqual(first["format"], actions.SCHEMA)
        self.assertNotIn("format", second)
        sent = json.dumps(first, ensure_ascii=False)
        self.assertNotIn("peaks", sent)
        self.assertIn("1. [00:04.00 to 00:06.59, box] make the license plate unreadable", sent)
        self.assertLess(len(sent), 9000)
        self.assertEqual(models.models(settings), ["tiny:1b"])

    def test_openai_server_without_forms(self):
        FakeModel.replies[:] = [(400, ""), (200, '{"steps":[{"do":"zoom","when":"now","where":"frame","amount":1.3}]}')]
        settings = dict(kind="openai", url=self.url + "/v1", model="mini", key="k")
        steps = models.ask(settings, "facts", ["vlog"])
        self.assertEqual(steps[0]["amount"], 1.3)
        self.assertIn("response_format", FakeModel.seen[0][1])
        self.assertNotIn("response_format", FakeModel.seen[1][1])

    def test_question_is_not_retried(self):
        FakeModel.replies[:] = [(200, '{"steps": [], "question": "Which sheep?"}')]
        plan = ask("make the sheep obvious", model=dict(kind="ollama", url=self.url, model="tiny:1b"))
        self.assertEqual(plan["questions"], ["Which sheep?"])
        self.assertEqual(len(FakeModel.seen), 1)

    def test_settings_and_errors(self):
        with self.assertRaises(ValueError):
            models.clean(dict(url="file:///etc/passwd"))
        with self.assertRaises(ValueError):
            models.clean(dict(url="http://user:pw@host:1"))
        with self.assertRaisesRegex(ValueError, "Could not reach"):
            models.ask(dict(kind="ollama", url="http://127.0.0.1:9", model="x"), "f", [])
        plan = ask("make it feel sad", model=dict(kind="ollama", url="http://127.0.0.1:9", model="x"))
        self.assertIn("Could not reach", plan["questions"][0])
        self.assertTrue(plan["handoff"])


if __name__ == "__main__":
    unittest.main()
