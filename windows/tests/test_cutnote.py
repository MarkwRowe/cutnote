"""Exercise the release with synthetic clips in an isolated workspace."""

import json
import os
import re
import subprocess
import tempfile
import time
import unittest
from io import BytesIO
from pathlib import Path

from PIL import Image

root = tempfile.TemporaryDirectory()
os.environ["CUTNOTE_ROOT"] = root.name
import studio as app


def tearDownModule():
    root.cleanup()


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        self.client.environ_base["HTTP_X_DESKTOP_KEY"]=app.TOKEN

    def test_security(self):
        other=app.app.test_client()
        for path in ("/","/api/library","/api/alive","/media/missing/movie","/ui/app.js"):
            self.assertEqual(other.get(path,base_url=app.URL).status_code,403)
        self.assertEqual(self.client.get("/",base_url=app.URL,headers={"X-Desktop-Key":"invalid"}).status_code,403)
        self.assertEqual(self.client.get("/",base_url=app.URL,environ_overrides={"REMOTE_ADDR":"192.0.2.1"}).status_code,403)
        self.assertEqual(self.client.get("/",base_url="https://example.invalid").status_code,403)
        self.assertEqual(self.client.get("/",base_url=app.URL.replace("https:","http:")).status_code,403)
        self.assertEqual(self.post("round",json={}).status_code,400)
        p=app.DATA/"private-test.json"
        app.put(p,{"value":"never in plaintext"})
        self.assertNotIn(b"never in plaintext",p.read_bytes())
        self.assertEqual(app.get(p)["value"],"never in plaintext")
        raw=bytearray(p.read_bytes())
        raw[-2]^=1
        p.write_bytes(raw)
        with self.assertRaises(OSError): app.get(p)

    def post(self, route, **options):
        return self.client.post(
            "/api/" + route, base_url=app.URL, headers={"X-Cutnote": "local"}, **options
        )

    def finish(self, response):
        self.assertEqual(response.status_code, 200, response.data)
        route = "/api/job/" + response.json["job"]
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            job = self.client.get(route, base_url=app.URL).json
            if job["status"] == "done":
                return job["result"]
            if job["status"] == "failed":
                self.fail(job["error"])
            time.sleep(0.1)
        self.fail("Timed out waiting for media job")

    def sample(self, audio=True):
        source = Path(root.name) / ("clip.mp4" if audio else "silent.mkv")
        cmd = [
            app.FF,
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=30:duration=1",
        ]
        if audio:
            cmd += ["-f", "lavfi", "-i", "sine=frequency=400:duration=1", "-c:a", "aac"]
        subprocess.run(cmd + ["-c:v", "libx264", source], check=True)
        return self.finish(
            self.post("import?name=" + source.name, data=source.read_bytes())
        )


    def test_save_after_snapshot_failure(self):
        from unittest.mock import patch
        clip = self.sample(False)
        route = "save/" + clip["id"]
        clip["writeId"] = "bf6c7cb1-d164-422d-a476-7ab4cd20eae7"
        with patch.object(app, "snapshot", side_effect=OSError("busy")), self.assertLogs(level="ERROR"):
            result = self.post(route, json=clip)
        self.assertEqual(result.status_code, 200)
        self.assertIn("warning", result.json)
        self.assertEqual(result.json["version"], clip["version"] + 1)
        doc = app.get(app.locate(clip["id"]) / "clip.json")
        self.assertEqual(doc["lastWrite"], clip["writeId"])
        self.assertEqual(self.post(route, json=clip).status_code, 409)
        clip["version"] = result.json["version"]
        retry = self.post(route, json=clip)
        self.assertEqual(retry.status_code, 200)
        self.assertNotIn("warning", retry.json)

    def test_join_and_effect(self):
        first=self.sample()
        second=self.sample(False)
        first['look']='mono'
        self.assertEqual(self.post("save/"+first["id"],json=first).status_code,200)
        first["version"]+=1
        first["look"]="unrecognized"
        self.assertEqual(self.post("save/"+first["id"],json=first).status_code,400)
        self.assertEqual(self.post("export/"+first["id"],json={"append":first["id"]}).status_code,400)
        out=app.OUT/self.finish(self.post("export/"+first["id"],json={"append":second["id"]}))
        info=app.probe(out)
        self.assertEqual(info["frames"],120)
        self.assertTrue(info["audio"])
        def color(t):
            rgb=app.run([app.FF,"-v","error","-ss",str(t),"-i",out,"-frames:v","1","-vf","scale=64:36","-f","rawvideo","-pix_fmt","rgb24","pipe:1"])
            return app.np.ptp(app.np.frombuffer(rgb,dtype=app.np.uint8).reshape(-1,3),axis=1).mean()
        self.assertLess(color(0.5),4)
        self.assertGreater(color(1.5),50)


    def test_local_only(self):
        self.assertEqual(
            self.client.get("/api/library", base_url=app.URL).status_code, 200
        )
        self.assertEqual(
            self.client.get(
                "/api/library",
                base_url=app.URL,
                headers={"Origin": "https://example.org"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post("/api/round", base_url=app.URL).status_code, 403
        )

    def test_reference_round(self):
        from io import BytesIO

        from PIL import Image

        clip = self.sample()
        cid = clip["id"]
        payload = BytesIO()
        Image.new("RGBA", (48, 32), (16, 125, 95, 100)).save(payload, "PNG")
        data = payload.getvalue()
        link = self.post(f"images/{cid}?name=sample.png", data=data)
        self.assertEqual(link.status_code, 200, link.data)
        image = link.json
        self.assertEqual(image["role"], "reference")
        url = f"/images/{cid}/{image['file']}"
        with self.client.get(url, base_url=app.URL) as response:
            self.assertEqual(response.data, data)
        with self.client.get(url + "?thumb", base_url=app.URL) as thumb:
            self.assertEqual(thumb.mimetype, "image/png")
        clip["notes"] = [
            dict(
                id="region", a=6, b=31, frame=14, text="Pop up here",
                rect=[0.2, 0.1, 0.35, 0.6], images=[dict(image, role="insert")],
                tag="Graphics", done=False, remember=False,
            ),
            dict(
                id="still", a=44, b=44, frame=44, text="", rect=None,
                images=[image], tag="General", done=False, remember=False,
            ),
        ]
        result = self.post("save/" + cid, json=clip)
        self.assertEqual(result.status_code, 200, result.data)
        clip["version"] = result.json["version"]
        review = Path(self.post("round", json={"confirmed": True, "clip": cid}).json["path"])
        meta = json.loads(review.with_suffix(".json").read_text("utf8"))
        first, second = next(x for x in meta["clips"] if x["id"] == cid)["notes"]
        self.assertEqual(first["frame"], 14)
        self.assertEqual(first["rect"], clip["notes"][0]["rect"])
        self.assertEqual(second["images"][0]["role"], "reference")
        ref = first["images"][0]
        self.assertEqual(ref["role"], "insert")
        frozen = review.parent / ref["relativePath"]
        self.assertEqual(str(frozen), ref["path"])
        self.assertIn(f"place this image in the video: {ref['relativePath']}", review.read_text("utf8"))
        self.assertIn("reference only: References/", review.read_text("utf8"))
        clip["notes"] = []
        self.assertEqual(self.post("save/" + cid, json=clip).status_code, 200)
        (app.LIB / cid / "References" / image["file"]).unlink()
        self.assertEqual(frozen.read_bytes(), data)

    def test_round_is_one_video(self):
        first, second = self.sample(), self.sample(False)
        note = dict(b=0, frame=0, rect=None, tag="General", remember=False, images=[])
        first["notes"] = [dict(note, id="n1", a=0, text="Already fixed", done=True),
                          dict(note, id="n2", a=5, b=5, frame=5, text="Only for the first", done=False)]
        second["notes"] = [dict(note, id="n3", a=0, text="Only for the second", done=False)]
        for clip in (first, second):
            self.assertEqual(self.post("save/" + clip["id"], json=clip).status_code, 200)
        self.assertEqual(self.post("round", json={"confirmed": True}).status_code, 404)
        path = Path(self.post("round", json={"confirmed": True, "clip": first["id"]}).json["path"])
        text = path.read_text("utf8")
        self.assertIn("2. 00:00.05 [General]: Only for the first", text)  # The number on screen.
        for other in ("Only for the second", "Already fixed", second["id"]):
            self.assertNotIn(other, text)
        self.assertNotIn("Only for the second", path.with_suffix(".json").read_text("utf8"))
        self.assertLess(len(text), 2600)
        with Image.open(path.with_name("Notes.jpg")) as sheet:
            self.assertLess(max(sheet.size), 500)  # One open note, one small frame.
        for name in ("Review.md", "Review.json"):
            index = app.read_private(app.DATA / name) if hasattr(app, "read_private") else (app.DATA / name).read_text("utf8")
            self.assertNotIn("Only for the", index)

    def test_draft_plays_before_rendering(self):
        clip = self.sample()
        cid = clip["id"]
        clip["notes"] = [dict(id=f"d{i}", a=i, b=i, frame=i, rect=None, tag="General", text=str(i),
                              done=False, remember=False, images=[]) for i in range(3)]
        self.post("save/" + cid, json=clip)
        folder = Path(self.post("round", json={"confirmed": True, "clip": cid}).json["path"]).parent
        state = lambda have="": self.client.get(f"/api/draft/{cid}?have={have}", base_url=app.URL).json
        self.assertEqual(state(), {"key": None})
        (folder / "Draft.json").write_text('{"edits":[{"do":"cut","from":0,"to":99}]}', "utf8")
        self.assertIn("past the end", state()["error"])
        self.assertIn("edit 1", (folder / "Draft.error.txt").read_text("utf8"))
        edits = [
            {"do": "zoom", "from": 0.5, "to": 0.9, "box": [25, 25, 50, 50], "amount": 2, "note": 2},
            {"do": "cut", "from": 0, "to": "00:00.09", "note": 1},
            {"do": "mute", "from": 0.5, "to": 1, "note": 3},
            {"do": "text", "from": 0.2, "to": 0.4, "text": "Hello there", "color": "red", "note": 3},
            {"do": "blur", "from": 0.2, "to": 0.4, "box": [0, 0, 30, 30]},
            {"do": "outline", "from": 0.2, "to": 0.4, "box": [60, 60, 30, 30]},
            {"do": "look", "from": 0.5, "to": 0.9, "look": "mono"},
        ]
        (folder / "Draft.json").write_text(json.dumps({"edits": edits, "skipped": [{"note": 2, "why": "part"}]}), "utf8")
        new = state()
        self.assertFalse((folder / "Draft.error.txt").exists())
        self.assertEqual([e["kind"] for e in new["edits"]][0], "cut")  # In time order.
        self.assertEqual(new["skipped"][0]["note"], "d1")
        self.assertTrue(state(new["key"])["same"])
        i = next(i for i, e in enumerate(new["edits"]) if e["kind"] == "text")
        with self.client.get(f"/api/layer/{cid}/{new['key']}/{i}.png", base_url=app.URL) as shown:
            self.assertEqual(shown.mimetype, "image/png")
        self.assertEqual(self.post("draft/" + cid, json={"key": "old", "keep": [0]}).status_code, 400)
        mute = next(i for i, e in enumerate(new["edits"]) if e["kind"] == "mute")
        keep = [i for i in range(len(edits)) if i != mute]
        saved = self.post("draft/" + cid, json={"key": new["key"], "keep": keep})
        self.assertEqual(saved.status_code, 200, saved.data)
        # Note 1 is solved. Note 2 was partly skipped by the AI and one change for note 3 was not kept.
        self.assertEqual([n["done"] for n in saved.json["clip"]["notes"]], [True, False, False])
        self.assertEqual(state(), {"key": None})
        self.assertEqual(len(self.client.get("/api/kept/" + cid, base_url=app.URL).json["edits"]), 6)
        out = app.OUT / self.finish(self.post("export/" + cid, json={}))
        info = app.probe(out)
        self.assertEqual((info["frames"], info["width"], info["height"], info["audio"]), (50, 1920, 1080, "aac"))
        raw = app.run([app.FF, "-v", "error", "-i", out, "-vf", "select='eq(n,8)+eq(n,32)',scale=320:180",
                       "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
        early, late = app.np.frombuffer(raw, "u1").reshape(2, 180, 320, 3).astype(int)
        self.assertGreater((early.max(2) - early.min(2)).mean(), 40)
        self.assertLess((late.max(2) - late.min(2)).mean(), 12)  # Black and white while the look runs.
        again = Path(self.post("round", json={"confirmed": True, "clip": cid}).json["path"]).read_text("utf8")
        self.assertIn('{"do":"cut","from":"00:00.00","to":"00:00.09"}', again)
        cleared = self.post("draft/" + cid, json={"clear": True})
        self.assertEqual(cleared.json["clip"]["draft"], [])

    def test_invalid_images(self):
        clip = self.sample()
        cid = clip["id"]
        self.assertEqual(self.post("images/" + cid, data=b"bad image").status_code, 400)
        for value in ("../clip.json", "0" * 64 + ".png"):
            clip["notes"] = [dict(
                id="bad", a=0, b=0, frame=0, rect=None, text="bad", tag="General",
                done=False, remember=False, images=[dict(file=value, role="reference")],
            )]
            self.assertEqual(self.post("save/" + cid, json=clip).status_code, 400)
        self.assertEqual(self.post("images/missing", data=b"image").status_code, 404)


    def test_review(self):
        clip = self.sample()
        self.assertEqual(clip["aspect"], "16:9")
        route = "save/" + clip["id"]
        clip.update(
            notes=[
                dict(
                    id="note",
                    text="Ease in",
                    tag="Zoom",
                    a=7,
                    b=15,
                    frame=9,
                    rect=[0.1, 0.2, 0.5, 0.45],
                    done=False,
                    remember=True,
                )
            ],
            edits=[
                dict(a=0, b=9, kind="cut"),
                dict(a=8, b=11, kind="cut"),
                dict(a=30, b=50, kind="mute"),
            ],
        )
        result = self.post(route, json=clip)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(self.post(route, json=clip).status_code, 409)
        review = Path(self.post("round", json={"confirmed": True, "clip": clip["id"]}).json["path"])
        self.assertIn("00:00.09", review.read_text("utf8"))
        snapshot = json.loads(review.with_suffix(".json").read_text("utf8"))
        self.assertEqual(snapshot["preferences"], ["Ease in"])
        self.assertEqual(
            next(c for c in snapshot["clips"] if c["id"] == clip["id"])["notes"],
            clip["notes"],
        )
        exported = app.OUT / self.finish(self.post("export/" + clip["id"]))
        info = app.probe(exported)
        self.assertEqual(
            [info[k] for k in ("width", "height", "frames", "fps", "codec", "audio")],
            [1920, 1080, 48, 60, "h264", "aac"],
        )
        pcm = app.np.frombuffer(
            app.run(
                [
                    app.FF,
                    "-v",
                    "error",
                    "-i",
                    exported,
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "48000",
                    "-f",
                    "s16le",
                    "-",
                ]
            ),
            "<i2",
        )
        self.assertGreater(abs(pcm[2000:9000]).max(), 300)
        self.assertLess(abs(pcm[18000:25000]).max(), 40)
        clip.update(version=1, edits=[dict(a=0, b=59, kind="cut")])
        self.assertEqual(self.post(route, json=clip).status_code, 400)

    def build(self, name, *args):
        source = Path(root.name) / name
        subprocess.run([app.FF, "-nostdin", "-v", "error", "-y", *args, source], check=True)
        return source

    def bring(self, source, name=None):
        return self.finish(
            self.post("import", query_string={"name": name or source.name}, data=source.read_bytes())
        )

    def test_late_audio_stays_in_sync(self):
        source = self.build(
            "late.mp4", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=2",
            "-itsoffset", "0.5", "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5",
            "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        )
        clip = self.bring(source)
        peaks = app.np.array(clip["peaks"])
        start = app.np.flatnonzero(peaks > 0.3)[0] / len(peaks) * clip["seconds"]
        self.assertAlmostEqual(start, 0.5, delta=0.06)
        out = app.OUT / self.finish(self.post("export/" + clip["id"], json={}))
        pcm = app.np.frombuffer(
            app.run([app.FF, "-v", "error", "-i", out, "-vn", "-ac", "1", "-ar", "48000", "-f", "s16le", "-"]),
            "<i2",
        )
        self.assertAlmostEqual(app.np.flatnonzero(abs(pcm) > 1500)[0] / 48000, 0.5, delta=0.06)

    def test_wide_pixels_keep_their_shape(self):
        source = self.build(
            "wide.mp4", "-f", "lavfi", "-i",
            "color=black:size=640x360:rate=30:duration=1,drawbox=x=220:y=80:w=100:h=200:color=white:t=fill",
            "-vf", "setsar=2/1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
        )
        clip = self.bring(source)
        self.assertEqual((clip["width"], clip["height"]), (1280, 360))
        clip["layout"] = "fit"
        self.assertEqual(self.post("save/" + clip["id"], json=clip).status_code, 200)
        out = app.OUT / self.finish(self.post("export/" + clip["id"], json={}))
        grey = app.np.frombuffer(
            app.run([app.FF, "-v", "error", "-i", out, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"]),
            "u1",
        ).reshape(1080, 1920)
        ys, xs = app.np.nonzero(grey > 128)
        # The stored box is 100 x 200 with double width pixels, so it must look square.
        self.assertAlmostEqual(app.np.ptp(xs) / app.np.ptp(ys), 1, delta=0.05)

    def test_unusual_files(self):
        video = ("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=1", "-c:v", "libx264")
        ten = self.bring(self.build("ten.mp4", *video, "-pix_fmt", "yuv422p10le"))
        self.assertEqual(ten["playback"], "playback.mp4")
        clip = self.bring(self.build("plain.mp4", *video, "-pix_fmt", "yuv420p"), "\U0001f525.mp4")
        self.assertTrue(self.finish(self.post("export/" + clip["id"], json={})).startswith("Cutnote - "))
        for url in ("/api/job/missing", f"/media/{clip['id']}/missing"):
            self.assertEqual(self.client.get(url, base_url=app.URL).status_code, 404)
        clip["notes"] = [dict(id="edge", a=0, b=0, frame=0, rect=[0.75, 0.5, 0.9, 0.9], text="Edge",
                              tag="General", done=False, remember=False)]
        self.assertEqual(self.post("save/" + clip["id"], json=clip).status_code, 200)
        self.assertEqual(app.get(app.LIB / clip["id"] / "clip.json")["notes"][0]["rect"], [0.75, 0.5, 0.25, 0.5])

    def test_lost_image_and_damaged_clip(self):
        from io import BytesIO

        from PIL import Image

        clip = self.sample(False)
        data = BytesIO()
        Image.new("RGB", (9, 9)).save(data, "PNG")
        image = self.post(f"images/{clip['id']}?name=a.png", data=data.getvalue()).json
        clip["notes"] = [dict(id="lost", a=0, b=0, frame=0, rect=None, text="Keep me", tag="General",
                              done=False, remember=False, images=[image])]
        clip["version"] = self.post("save/" + clip["id"], json=clip).json["version"]
        (app.LIB / clip["id"] / "References" / image["file"]).unlink()
        self.assertEqual(self.post("save/" + clip["id"], json=clip).status_code, 200)
        saved = self.post("round", json={"confirmed": True, "clip": clip["id"]})
        self.assertEqual(saved.status_code, 200, saved.data)
        self.assertIn("image file is missing", Path(saved.json["path"]).read_text("utf8"))
        path = app.LIB / clip["id"] / "clip.json"
        raw = path.read_bytes()
        try:
            path.write_bytes(raw[:-20])
            with self.assertLogs(level="ERROR"):
                library = self.client.get("/api/library", base_url=app.URL)
            self.assertEqual(library.status_code, 200)
            self.assertEqual(library.json["damaged"], 1)
            self.assertNotIn(clip["id"], [c["id"] for c in library.json["clips"]])
        finally:
            path.write_bytes(raw)

    def test_requests_become_notes(self):
        clip = self.sample()
        names = [s["key"] for s in self.client.get("/api/styles", base_url=app.URL).json["styles"]]
        self.assertIn("challenge", names)
        view = {"frame": 10, "range": [5, 40], "rect": [0.2, 0.2, 0.3, 0.3]}
        plan = self.post("plan/" + clip["id"], json={"text": "blur this and add pop captions", "view": view})
        self.assertEqual(plan.status_code, 200, plan.data)
        steps = plan.json["steps"]
        saved = self.post("accept/" + clip["id"], json={"steps": steps, "version": clip["version"]})
        self.assertEqual(saved.status_code, 200, saved.data)
        notes = saved.json["clip"]["notes"]
        self.assertEqual([n["tag"] for n in notes], ["Graphics", "Captions"])
        self.assertEqual((notes[0]["a"], notes[0]["b"], notes[0]["rect"]), (5, 40, [0.2, 0.2, 0.3, 0.3]))
        self.assertEqual(saved.json["clip"]["edits"], [])
        stale = self.post("accept/" + clip["id"], json={"steps": steps, "version": clip["version"]})
        self.assertEqual(stale.status_code, 409)
        unread = self.post("plan/" + clip["id"], json={"text": "make it sadder"}).json
        self.assertIn("make it sadder", unread["handoff"])
        reply = '{"steps":[{"note":1,"do":"look","when":"clip","where":"frame","style":"mono"}]}'
        answered = self.post("answer/" + clip["id"], json={"text": "make it sadder", "reply": reply}).json
        self.assertEqual(answered["steps"][0]["notes"][0]["text"],
                         "Whole video: Make it black and white.\nAsked: \u201cmake it sadder\u201d")
        styled = self.post("plan/" + clip["id"], json={"style": "gym", "pace": "fast"}).json
        self.assertEqual(styled["steps"][0]["id"], "brief")
        self.assertEqual(self.post("plan/" + clip["id"], json={"style": "nope"}).status_code, 400)
        self.assertEqual(self.client.get("/api/ai", base_url=app.URL).json["model"], "")
        settings = {"kind": "openai", "url": "http://192.168.1.20:1234/v1", "model": "m", "key": "secret-key"}
        self.assertEqual(self.post("ai", json=settings).json, dict(settings, key=True))
        self.assertEqual(self.post("ai", json={"kind": "bad"}).status_code, 400)
        self.assertEqual(self.post("ai", json=dict(settings, key=None)).json["key"], True)
        self.assertNotIn(b"secret-key", (app.DATA / "ai.json").read_bytes())

    def test_phone_notes(self):
        clip = self.sample()
        self.assertEqual(self.client.get("/api/phone", base_url=app.URL).json["on"], False)
        self.assertEqual(self.post("phone", json={"bogus": True}).status_code, 400)
        state = app.phone.start(address="127.0.0.1", port=0)
        try:
            self.assertTrue(state["on"] and state["qr"].startswith("<svg"))
            phone = app.phone.app.test_client()
            url = app.phone.url
            send = lambda route, **o: phone.post(route, base_url=url, headers={"X-Cutnote": "phone"}, **o)
            with phone.get("/", base_url=url) as page:
                self.assertEqual(page.status_code, 200)
            self.assertEqual(phone.get("/ui/app.js", base_url=url).status_code, 404)
            self.assertEqual(phone.get("/api/library", base_url=url).status_code, 401)
            self.assertEqual(phone.get("/", base_url="http://evil.test").status_code, 403)
            code = app.phone.code[0]
            self.assertEqual(phone.post("/pair", base_url=url, json={"code": code}).status_code, 403)
            self.assertEqual(send("/pair", json={"code": "wrong"}).status_code, 403)
            self.assertEqual(send("/pair", json={"code": code}).status_code, 200)
            self.assertEqual(send("/pair", json={"code": code}).status_code, 403)
            listed = phone.get("/api/library", base_url=url).json["clips"]
            self.assertEqual(listed[0]["id"], clip["id"])  # Newest first.
            self.assertNotIn("playback", listed[0])
            with phone.get("/media/%s/movie" % clip["id"], base_url=url) as movie:
                self.assertEqual(movie.status_code, 200)
            self.assertEqual(phone.get("/media/%s/strip" % clip["id"], base_url=url).status_code, 404)
            added = send("/api/note/" + clip["id"], json={"a": 3, "b": 9, "text": "Too dark here", "rect": [0.1, 0.1, 0.5, 0.5]})
            self.assertEqual(added.status_code, 200, added.data)
            note = added.json["clip"]["notes"][-1]
            self.assertEqual((note["a"], note["b"], note["text"], note["mine"]), (3, 9, "Too dark here", True))
            desk = self.client.get("/api/library", base_url=app.URL).json["clips"]
            self.assertIn("Too dark here", [n["text"] for c in desk for n in c["notes"]])
            plan = send("/api/plan/" + clip["id"], json={"text": "cut this part", "view": {"frame": 2, "range": [2, 20]}}).json
            accepted = send("/api/accept/" + clip["id"], json={"steps": plan["steps"]}).json
            self.assertEqual(accepted["added"], 1)
            self.assertEqual(accepted["clip"]["notes"][-1]["text"], "Cut this section.")
            self.assertEqual(send("/api/remove/%s/%s" % (clip["id"], note["id"])).status_code, 200)
            mark = app.phone.revision
            self.assertEqual(send("/api/round", json={"confirmed": True, "clip": clip["id"]}).status_code, 200)
            self.assertGreater(app.phone.revision, 0)
            self.assertEqual(mark, app.phone.revision)
        finally:
            app.phone.stop()
        self.assertEqual(phone.get("/api/library", base_url=url).status_code, 403)
        self.assertEqual(self.post("prefs", json={"theme": "dark"}).status_code, 200)
        self.assertEqual(self.client.get("/api/library", base_url=app.URL).json["prefs"], {"theme": "dark"})

    def test_ai_page(self):
        clip = self.sample()
        self.assertEqual(self.client.get("/api/agent", base_url=app.URL).json["on"], False)
        state = app.agent.start(port=0)
        try:
            self.assertTrue(state["link"].startswith("http://127.0.0.1:"))
            web = app.agent.app.test_client()
            url = app.agent.url
            self.assertEqual(web.get("/agent", base_url=url).status_code, 401)
            self.assertEqual(web.get("/start?code=wrong", base_url=url).status_code, 403)
            code = state["link"].split("code=")[1]
            joined = web.get("/start?code=" + code + "&clip=" + clip["id"], base_url=url)
            self.assertEqual((joined.status_code, joined.headers["Location"]), (303, "/agent/" + clip["id"]))
            self.assertEqual(app.phone.app.test_client().get("/start?code=" + code, base_url=url).status_code, 403)
            home = web.get("/agent", base_url=url).get_data(as_text=True)
            self.assertIn("Choose a video", home)
            self.assertIn('/agent/%s"' % clip["id"], home)
            page = web.get("/agent/" + clip["id"], base_url=url).get_data(as_text=True)
            token = page.split('name="token" value="')[1].split('"')[0]
            for image in ("sheet.jpg", "frame/30.jpg"):
                with web.get("/agent/%s/%s" % (clip["id"], image), base_url=url) as shot:
                    self.assertEqual(shot.mimetype, "image/jpeg")
                    picture = Image.open(BytesIO(shot.data))
                    self.assertGreater(picture.size[0], picture.size[1])  # The sample clip is wide (16:9).
            bulk = "00:00.10 B2: Blur the name\n- 0.5-0.7: Cut this pause"
            sent = lambda lines: web.post("/agent/%s/notes" % clip["id"], base_url=url, data={"token": token, "lines": lines})
            bad = sent(bulk + "\n0.1 Z9: Nowhere\n99: Too late")
            self.assertEqual(bad.status_code, 400)
            for hint in ("Line 3", "Line 4", "Blur the name"):
                self.assertIn(hint, bad.get_data(as_text=True))
            self.assertIn("Added 2 notes", sent(bulk).get_data(as_text=True))
            form = {"start": "00:00.20", "end": "00:00.40", "change": "mask:blur", "where": "B2", "text": "the logo"}
            self.assertEqual(web.post("/agent/%s/note" % clip["id"], base_url=url, data=form).status_code, 403)
            added = web.post("/agent/%s/note" % clip["id"], base_url=url, data=dict(form, token=token))
            self.assertEqual(added.status_code, 303, added.data)
            no_box = web.post("/agent/%s/note" % clip["id"], base_url=url, data=dict(form, token=token, where=""))
            self.assertEqual(no_box.status_code, 400)
            self.assertIn("Choose Where", no_box.get_data(as_text=True))
            notes = self.client.get("/api/library", base_url=app.URL).json["clips"]
            note = [n for c in notes if c["id"] == clip["id"] for n in c["notes"]][-1]
            self.assertEqual((note["a"], note["b"], note["tag"]), (20, 40, "Graphics"))
            self.assertEqual(note["rect"], [0.33333, 0.33333, 0.33333, 0.33333])
            self.assertEqual(note["text"], "Blur the boxed area and keep it covered as it moves.\nWhy: the logo")
            styled = web.post("/agent/%s/style" % clip["id"], base_url=url, data={"style": "vlog", "token": token})
            ids = re.findall(r'name="step" value="([^"]+)"', styled.get_data(as_text=True))
            self.assertIn("brief", ids)
            kept = web.post("/agent/%s/accept" % clip["id"], base_url=url, data={"style": "vlog", "token": token, "step": ["brief"]})
            self.assertEqual(kept.status_code, 303)
            text = web.get("/agent/%s.txt" % clip["id"], base_url=url).get_data(as_text=True)
            self.assertIn("[00:00.20–00:00.40] Graphics, where B2: Blur the boxed area", text)
            self.assertGreater(self.client.get("/api/phone", base_url=app.URL).json["revision"], 0)
        finally:
            app.agent.stop()
        self.assertEqual(web.get("/agent", base_url=url).status_code, 403)

    def test_formats(self):
        self.assertEqual(app.canvas({"width": 1920, "height": 1080}), (1080, 1920))
        self.assertEqual(app.tc(3601 * 60 + 17), "01:00:01.17")
        self.assertEqual(app.tc(3599 * 60 + 59), "59:59.59")
        self.assertEqual(app.canvas({"aspect": "16:9"}), (1920, 1080))
        self.assertEqual(
            app.keep({"frames": 216310, "edits": [dict(a=8, b=216200, kind="cut")]}),
            [(0, 8), (216201, 216310)],
        )

    def test_silent_proxy(self):
        clip = self.sample(False)
        self.assertEqual(clip["playback"], "playback.mp4")
        clip["aspect"] = "9:16"
        clip["layout"] = "fit"
        self.assertEqual(self.post("save/" + clip["id"], json=clip).status_code, 200)
        info = app.probe(app.OUT / self.finish(self.post("export/" + clip["id"])))
        self.assertEqual((info["width"], info["height"]), (1080, 1920))
        self.assertIsNone(info["audio"])
        self.assertEqual(info["frames"], 60)


if __name__ == "__main__":
    unittest.main()
