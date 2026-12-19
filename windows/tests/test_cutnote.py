"""Exercise the release with synthetic clips in an isolated workspace."""

import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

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
        review = Path(self.post("round", json={"confirmed":True}).json["path"])
        meta = json.loads(review.with_suffix(".json").read_text("utf8"))
        first, second = next(x for x in meta["clips"] if x["id"] == cid)["notes"]
        self.assertEqual(first["frame"], 14)
        self.assertEqual(first["rect"], clip["notes"][0]["rect"])
        self.assertEqual(second["images"][0]["role"], "reference")
        ref = first["images"][0]
        self.assertEqual(ref["role"], "insert")
        frozen = review.parent / ref["relativePath"]
        self.assertEqual(str(frozen), ref["path"])
        self.assertIn(f"[Use in video 1]({ref['relativePath']})", review.read_text("utf8"))
        self.assertIn("[Visual reference 1]", review.read_text("utf8"))
        self.assertIn(f"Library/{cid}/References/", app.read_private(app.DATA / "Review.md"))
        clip["notes"] = []
        self.assertEqual(self.post("save/" + cid, json=clip).status_code, 200)
        (app.LIB / cid / "References" / image["file"]).unlink()
        self.assertEqual(frozen.read_bytes(), data)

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
        review = Path(self.post("round", json={"confirmed":True}).json["path"])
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
