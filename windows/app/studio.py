"""Cutnote. Single-user, loopback-only editor and review desk."""

import hashlib, secrets, protect
TOKEN=secrets.token_urlsafe(32)
import io
import json
import logging
import os
import re
import shutil
import subprocess as sp
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np
from flask import Flask, abort, jsonify, request, send_file, send_from_directory
from PIL import Image, ImageOps
from werkzeug.exceptions import HTTPException
from werkzeug.serving import make_server

from settings import DATA, MODEL

APP = Path(__file__).resolve().parent

LIB = DATA / "Library"
OUT = DATA / "Exports"
ROUNDS = DATA / "Rounds"
for d in [LIB, OUT, ROUNDS]:
    d.mkdir(exist_ok=True, parents=True)
PORT = int(os.environ.get("CUTNOTE_PORT", "47892"))
HOST = f"127.0.0.1:{PORT}"
URL = "https://" + HOST


def media_tools():
    directory = APP.parent / "media"
    tools = [directory / name for name in ("ffmpeg.exe", "ffprobe.exe")]
    if not all(tool.is_file() for tool in tools):
        raise SystemExit("The bundled media tools are missing. Reopen Cutnote.")
    return tuple(map(str, tools))


FF, FP = media_tools()


def dictation_ready():
    import importlib.util

    return MODEL.is_file() and importlib.util.find_spec("pywhispercpp") is not None


silent = {"creationflags": getattr(sp, "CREATE_NO_WINDOW", 0)}


def run(args, data=None):
    r = sp.run(args, input=data, stdout=sp.PIPE, stderr=sp.PIPE, **silent)
    if r.returncode:
        raise ValueError(
            r.stderr.decode(errors="replace")[-500:] or "Could not process this file."
        )
    return r.stdout


def put(p, v):
    tmp = p.with_suffix(".tmp-" + uuid.uuid4().hex)
    raw=(v if isinstance(v,str) else json.dumps(v,indent=2,ensure_ascii=False)).encode()
    if ROUNDS not in p.parents:
        raw=protect.crypt(raw,p.relative_to(DATA).as_posix().encode(),True)
    tmp.write_bytes(raw)
    os.replace(tmp,p)


def read_private(p):
    return protect.crypt(p.read_bytes(),p.relative_to(DATA).as_posix().encode(),False).decode()


def get(p,default=None):
    return json.loads(read_private(p)) if p.exists() else default


def probe(file):
    inf = json.loads(
        run(
            [
                FP,
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                "-protocol_whitelist",
                "file,pipe",
                file,
            ]
        )
    )
    s = next(
        (
            s
            for s in inf["streams"]
            if s["codec_type"] == "video" and not s["disposition"]["attached_pic"]
        ),
        None,
    )
    if not s:
        raise ValueError("Select a video file.")
    rotation = next(
        (
            int(item["rotation"])
            for item in s.get("side_data_list", [])
            if "rotation" in item
        ),
        0,
    )
    w, h = s["width"], s["height"]
    if rotation % 180:
        w, h = h, w
    a, b = map(float, s["avg_frame_rate"].split("/"))
    dur = float(s.get("duration") or inf["format"]["duration"])
    if not 0 < dur <= 21600:
        raise ValueError("Select a clip longer than zero and up to six hours.")
    return dict(
        width=w,
        height=h,
        seconds=dur,
        fps=round(a / (b or 1), 3),
        frames=max(1, round(dur * 60)),
        codec=s["codec_name"],
        audio=next(
            (s["codec_name"] for s in inf["streams"] if s["codec_type"] == "audio"),
            None,
        ),
    )


CANVASES = {"9:16": (1080, 1920), "16:9": (1920, 1080)}


def canvas(clip):
    # Clips saved before v1.1 were always reviewed in portrait, even for wide sources.
    return CANVASES[clip.get("aspect", "9:16")]


def waveform(movie, meta):
    # Bound the working set regardless of the duration. Use the video timebase
    # for bin positions so a shorter audio stream does not stretch to fill it.
    rate = 4000
    total = max(1, round(meta["seconds"] * rate))
    bins = max(1200, min(24000, round(meta["seconds"] * 10)))
    levels = np.zeros(bins, np.float32)
    if not meta["audio"]:
        return levels.tolist()
    cmd = [
        FF,
        "-nostdin",
        "-v",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        movie,
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(rate),
        "-f",
        "s16le",
        "-",
    ]
    offset = 0
    with (
        tempfile.TemporaryFile() as errors,
        sp.Popen(cmd, stdout=sp.PIPE, stderr=errors, **silent) as proc,
    ):
        while block := proc.stdout.read(262144):
            samples = np.frombuffer(block, "<i2")
            stop = min(total, offset + samples.size)
            if offset < stop:
                idx = np.arange(offset, stop, dtype=np.int64) * bins // total
                starts = np.r_[0, np.flatnonzero(np.diff(idx)) + 1]
                peak = np.maximum.reduceat(
                    np.abs(samples[: stop - offset].astype(np.float32)), starts
                )
                np.maximum.at(levels, idx[starts], peak)
            offset += samples.size
        if proc.wait():
            errors.seek(0)
            raise ValueError(errors.read().decode(errors="replace")[-480:])
    return np.round(
        np.minimum(1, levels / max(np.percentile(levels, 99), 1)) ** 0.58, 3
    ).tolist()


def prepare(d, title, original):
    meta = probe(original)
    movie = original
    if (
        original.suffix.lower() != ".mp4"
        or meta["codec"] != "h264"
        or meta["audio"] not in (None, "aac")
    ):
        movie = d / "playback.mp4"
        run(
            [
                FF,
                "-loglevel",
                "error",
                "-y",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                original,
                "-map",
                "0:v:0",
                "-map",
                "0:a:0?",
                "-vf",
                "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "17",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                movie,
            ]
        )
    count = min(120, max(24, int(meta["seconds"] * 1.25)))
    run(
        [
            FF,
            "-v",
            "error",
            "-y",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            movie,
            "-vf",
            f"fps={count}/{meta['seconds']}:round=up,scale=90:128:force_original_aspect_ratio=increase,crop=90:128,tile={count}x1",
            "-frames:v",
            "1",
            "-q:v",
            "4",
            d / "strip.jpg",
        ]
    )
    run(
        [
            FF,
            "-v",
            "error",
            "-y",
            "-ss",
            str(min(4.5, meta["seconds"] * 0.25)),
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            movie,
            "-frames:v",
            "1",
            "-vf",
            "scale=176:220:force_original_aspect_ratio=increase,crop=176:220",
            "-q:v",
            "3",
            d / "poster.jpg",
        ]
    )
    peaks = waveform(movie, meta)
    doc = dict(
        id=d.name,
        title=title,
        original=original.name,
        playback=movie.name,
        count=count,
        peaks=peaks,
        notes=[],
        edits=[],
        aspect="16:9" if meta["width"] > meta["height"] else "9:16",
        layout="fill",
        pan=50,
        version=0,
        **meta,
    )
    put(d / "clip.json", doc)
    return doc


def stamp():
    return datetime.now().strftime("%Y-%m-%d %H-%M-%S-%f")[:-3]


def tc(i):
    hours, rest = divmod(i, 216000)
    return (
        f"{hours:02}:" if hours else ""
    ) + f"{rest // 3600:02}:{rest // 60 % 60:02}.{rest % 60:02}"


def locate(id):
    if (
        not re.fullmatch("[a-z0-9_-]{1,48}", id)
        or not (LIB / id / "clip.json").is_file()
    ):
        abort(404)
    return LIB / id


def docs():
    return [
        get(p)
        for p in sorted(LIB.glob("*/clip.json"), key=lambda f: f.parent.stat().st_ctime)
    ]


REFERENCE_LIMIT = 12 * 1024 * 1024
IMAGE_FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
IMAGE_ROLES = {"reference": "Visual reference", "insert": "Use in video"}


def reference_path(clip, name):
    if not isinstance(name, str) or not re.fullmatch(
        r"[a-f0-9]{64}\.(png|jpg|webp)", name
    ):
        raise ValueError("Invalid image reference.")
    path = clip / "References" / name
    if not path.is_file() or path.is_symlink():
        raise ValueError("Image is missing. Remove it or attach it again.")
    return path


def image_name(value):
    filename = str(value).replace("\\", "/").split("/")[-1]
    return " ".join(filename.split())[:120] or "Image"


def validate_images(note, clip):
    images = note.get("images", [])
    if not isinstance(images, list) or len(images) > 8:
        raise ValueError("Attach up to eight images per note.")
    for i, image in enumerate(images):
        if not isinstance(image, dict) or image.get("role") not in IMAGE_ROLES:
            raise ValueError("Choose how to use this image.")
        path = reference_path(clip, image.get("file"))
        images[i] = dict(
            file=path.name, name=image_name(image.get("name", "")), role=image["role"]
        )


def review_images(clips, folder):
    # Work on the in-memory snapshot. Never trust a path supplied by the client.
    for clip in clips:
        for note in clip["notes"]:
            for image in note.get("images", []):
                source = LIB / clip["id"] / "References" / image["file"]
                if folder:
                    source = reference_path(LIB / clip["id"], image["file"])
                    dest = folder / "References" / source.name
                    if not dest.exists():
                        dest.parent.mkdir(exist_ok=True)
                        shutil.copyfile(source, dest)
                    source = dest
                image["path"] = str(source)
                image["relativePath"] = source.relative_to(folder or DATA).as_posix()


def snapshot(folder=None):
    clips = docs()
    review_images(clips, folder)
    rules = list(
        dict.fromkeys(
            n["text"]
            for c in clips
            for n in c["notes"]
            if n["remember"] and n["text"].strip()
        )
    )
    manual = get(DATA / "style.json", {"text": ""})
    style = (
        "# Editing preferences\n\n"
        + manual["text"]
        + "\n\n"
        + "\n".join("- " + x for x in rules)
    )
    put(DATA / "Editing style.md", style)
    text = [
        "# Cutnote review",
        datetime.now().isoformat(timespec="seconds"),
        "",
        "Timecodes are [HH:]MM:SS.FF at 60 fps on the original clip. Range ends are inclusive. Areas use normalized output canvas coordinates from the top left. Review notes are creative requests for the next pass. Keep annotations out of the final video.",
        "",
        style.replace("# Editing", "## Editing"),
    ]
    for c in clips:
        text += [
            "",
            "## " + c["title"],
            str(LIB / c["id"] / c["original"]),
            f"Canvas {canvas(c)[0]} × {canvas(c)[1]}. Framing {c['layout']}, position {c['pan']}%.",
            "",
        ]
        for e in c["edits"]:
            text.append(f"- Timeline {e['kind']} {tc(e['a'])} – {tc(e['b'])}")
        for n in sorted(c["notes"], key=lambda v: v["a"]):
            span = tc(n["a"]) + (" – " + tc(n["b"]) if n["b"] > n["a"] else "")
            reg = n["rect"]
            area = (
                "full frame"
                if not reg
                else "x, y, width, height = " + ", ".join(f"{x:.1%}" for x in reg)
            )
            if n.get("frame", n["a"]) != n["a"]:
                area += " · marked at " + tc(n["frame"])
            text += [
                "",
                f"- [{'x' if n['done'] else ' '}] **{span}** · {n['tag']} · {area}"
                + (" · reusable" if n["remember"] else ""),
            ]
            if n["text"]:
                text.append("  " + n["text"].replace("\n", "\n  "))
            for i, image in enumerate(n.get("images", []), 1):
                purpose = IMAGE_ROLES[image["role"]]
                text.append(f"  - [{purpose} {i}]({image['relativePath']})")
    dest = folder or DATA
    put(dest / "Review.md", "\n".join(text) + "\n")
    put(
        dest / "Review.json",
        dict(
            fps=60,
            style=manual["text"],
            preferences=rules,
            clips=[
                {
                    **{k: v for k, v in c.items() if k != "peaks"},
                    "aspect": c.get("aspect", "9:16"),
                    "output": dict(width=canvas(c)[0], height=canvas(c)[1], fps=60),
                    "path": str(LIB / c["id"] / c["original"]),
                }
                for c in clips
            ],
        ),
    )


LOOKS = {"none":"", "mono":",hue=s=0", "vivid":",eq=saturation=1.35:contrast=1.08", "mirror":",hflip"}


def update(doc, data):
    look=data.get("look","none")
    if look not in LOOKS:
        raise ValueError("Unknown clip effect.")
    doc["look"]=look
    for key in ("notes", "edits"):
        items = data[key]
        if not isinstance(items, list) or len(items) > (500 if key == "notes" else 80):
            raise ValueError("Too many entries.")
        for x in items:
            if (
                not all(type(x[k]) is int for k in ("a", "b"))
                or not 0 <= x["a"] <= x["b"] < doc["frames"]
            ):
                raise ValueError("Invalid time range.")
            if key == "edits":
                if x["kind"] not in ("mute", "cut"):
                    raise ValueError("Unknown edit.")
            else:
                frame = x.get("frame", x["a"])
                if type(frame) is not int or not x["a"] <= frame <= x["b"]:
                    raise ValueError("Marked frame must be within the note range.")
                validate_images(x, LIB / doc["id"])
                r = x["rect"]
                if r is not None and (
                    not isinstance(r, list)
                    or len(r) != 4
                    or not all(isinstance(i, (float, int)) and 0 <= i <= 1 for i in r)
                ):
                    raise ValueError("Bad selection.")
                if not isinstance(x["text"], str) or len(x["text"]) > 12000:
                    raise ValueError("Check note length.")
                for k in ["id", "tag", "done", "remember"]:
                    x[k]
        doc[key] = items
    if data["layout"] not in ("fit", "fill"):
        raise ValueError("Unknown layout.")
    aspect = data.get("aspect", doc.get("aspect", "9:16"))
    if aspect not in CANVASES:
        raise ValueError("Choose 9:16 or 16:9.")
    doc.update(
        aspect=aspect,
        layout=data["layout"],
        pan=max(0, min(100, float(data["pan"]))),
        version=doc["version"] + 1,
    )


def keep(doc):
    a = 0
    seg = []
    for e in sorted(doc["edits"], key=lambda x: x["a"]):
        if e["kind"] == "cut":
            if e["a"] > a:
                seg.append((a, e["a"]))
            a = max(a, e["b"] + 1)
    if a < doc["frames"]:
        seg.append((a, doc["frames"]))
    return seg


lock = threading.RLock()
pool = ThreadPoolExecutor(max_workers=2)
jobs = {}


def job(target, *args):
    key = uuid.uuid4().hex
    j = jobs[key] = dict(progress=0, status="busy")

    def work():
        try:
            result = target(j, *args)
            j.update(status="done", progress=100, result=result)
        except Exception as exc:
            logging.exception("Job failed")
            j.update(status="failed", error=str(exc))

    pool.submit(work)
    return {"job": key}


def export(j, doc, dest=OUT):
    width, height = canvas(doc)
    spans = keep(doc)
    if not spans:
        raise ValueError("The whole clip is cut.")
    length = sum(b - a for a, b in spans)
    name = (
        re.sub(r"[^\w .-]", "", doc["title"])[:60].strip()
        + " - "
        + stamp()
        + " - 1080p60.mp4"
    )
    temp = dest / (uuid.uuid4().hex + ".partial.mp4")
    audio = bool(doc["audio"])
    cmd = [
        FF,
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-progress",
        "pipe:1",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        LIB / doc["id"] / doc["original"],
    ]
    # Keep approved video and AAC packets untouched for conforming clips.
    if (
        not doc["edits"] and doc.get("look","none")=="none"
        and (doc["width"], doc["height"], doc["fps"], doc["codec"], doc["audio"])
        == (width, height, 60, "h264", "aac")
        and doc["original"] == "source.mp4"
    ):
        cmd += ["-map", "0:v:0", "-map", "0:a:0", "-c", "copy"]
    else:
        pan = doc["pan"] / 100
        zoom = f"scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2,crop={width}:{height}:(iw-{width})*{pan}:(ih-{height})*{pan}"
        if doc["layout"] == "fit":
            zoom = f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black"
        zoom += LOOKS[doc.get("look","none")]
        fc = [
            "[0:v:0]setpts=PTS-STARTPTS,fps=60,tpad=stop_mode=clone:stop_duration=0.1,trim=end_frame="
            + str(doc["frames"])
            + "[v0]"
        ]
        if audio:
            af = (
                "[0:a:0]aresample=48000,asetpts=PTS-STARTPTS,apad=whole_len="
                + str(doc["frames"] * 800)
                + ",asetnsamples=n=800:p=1"
            )
            for e in doc["edits"]:
                if e["kind"] == "mute":
                    af += f",volume=0:enable='between(n,{e['a']},{e['b']})'"
            fc.append(af + "[a0]")
        # Both streams select the same frame indices.
        expr = "+".join(f"between(n,{a},{b - 1})" for a, b in spans)
        fc.append(
            f"[v0]select='{expr}',setpts=N/(60*TB),{zoom},setsar=1,format=yuv420p[vid]"
        )
        if audio:
            fc.append(
                "[a0]asplit="
                + str(len(spans))
                + "".join(f"[s{i}]" for i in range(len(spans)))
            )
            for i, (a, b) in enumerate(spans):
                fc.append(
                    f"[s{i}]atrim=start_sample={a * 800}:end_sample={b * 800},asetpts=PTS-STARTPTS[r{i}]"
                )
            fc.append(
                "".join(f"[r{i}]" for i in range(len(spans)))
                + f"concat=n={len(spans)}:v=0:a=1[aud]"
            )
        cmd += [
            "-filter_complex",
            ";".join(fc),
            "-map",
            "[vid]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "16",
            "-threads",
            "8",
            "-r",
            "60",
            "-g",
            "120",
        ]
        if audio:
            cmd += ["-map", "[aud]", "-c:a", "aac", "-b:a", "256k", "-ar", "48000"]
    try:
        with tempfile.TemporaryFile() as err:
            with sp.Popen(
                cmd + ["-movflags", "+faststart", temp],
                stdout=sp.PIPE,
                stderr=err,
                **silent,
            ) as p:
                for raw in p.stdout:
                    if (
                        raw.startswith(b"out_time_us=")
                        and raw.split(b"=")[1].strip().isdigit()
                    ):
                        j["progress"] = min(
                            99, int(int(raw.split(b"=")[1]) * 60 / length / 10000)
                        )
                if p.wait():
                    err.seek(0)
                    raise ValueError(err.read().decode(errors="replace")[-480:])
        info = probe(temp)
        if (
            (info["width"], info["height"], info["fps"]) != (width, height, 60)
            or abs(info["frames"] - length) > 1
            or (audio and not info["audio"])
        ):
            raise ValueError("Export verification failed.")
        temp.rename(dest / name)
        return name
    finally:
        temp.unlink(missing_ok=True)


def add_file(j, d, title, original):
    try:
        c = prepare(d, title, original)
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise
    with lock:
        snapshot()
    return c


app = Flask(__name__, static_folder=None)
last_visit = time.monotonic()


@app.before_request
def local():
    global last_visit
    token=request.headers.get("X-Desktop-Key","")
    if not request.is_secure or not secrets.compare_digest(token.encode(),TOKEN.encode()):
        abort(403)
    if request.method=="POST" and request.endpoint not in ("upload","upload_image","voice"):
        request.max_content_length=4*1024*1024
    if request.host != HOST or request.remote_addr != "127.0.0.1":
        abort(403)
    if (
        request.headers.get("Origin", URL) != URL
        or request.headers.get("Sec-Fetch-Site") == "cross-site"
    ):
        abort(403)
    if request.method == "POST" and request.headers.get("X-Cutnote") != "local":
        abort(403)
    last_visit = time.monotonic()


@app.after_request
def headers(r):
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Cache-Control"] = "no-store"
    r.headers.update({"Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff",
        "Cross-Origin-Resource-Policy":"same-origin","Permissions-Policy":"camera=(),geolocation=(),payment=(),usb=()"})

    r.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; media-src 'self' blob:; img-src 'self' data: blob:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; worker-src 'none'"
    )
    return r


@app.errorhandler(Exception)
def error(e):
    if not isinstance(e, (HTTPException, ValueError)):
        logging.exception("Request failed")
    return jsonify(error=str(e) if isinstance(e,(HTTPException,ValueError)) else "Request failed."), e.code if isinstance(e, HTTPException) else 400


@app.get("/")
def home():
    return send_file(APP / "ui/index.html")


@app.get("/ui/<name>")
def asset(name):
    return send_from_directory(APP / "ui", name)


@app.get("/api/alive")
def alive():
    return "cutnote-v1"


@app.get("/api/library")
def library():
    with lock:
        return dict(
            clips=docs(),
            voice=dictation_ready(),
            style=get(DATA / "style.json", {"text": ""})["text"],
            root=str(DATA),
            exports=sorted(
                [p.name for p in OUT.glob("*1080p60.mp4")],
                key=lambda name: (OUT / name).stat().st_mtime,
                reverse=True,
            ),
        )


@app.get("/media/<id>/<kind>")
def media(id, kind):
    d = locate(id)
    return send_file(
        d
        / {
            "movie": get(d / "clip.json")["playback"],
            "poster": "poster.jpg",
            "strip": "strip.jpg",
        }[kind],
        conditional=True,
    )


@app.post("/api/images/<id>")
def upload_image(id):
    clip = locate(id)
    request.max_content_length = REFERENCE_LIMIT
    raw = request.get_data(cache=False)
    try:
        with Image.open(io.BytesIO(raw), formats=list(IMAGE_FORMATS)) as image:
            if image.width * image.height > 25_000_000 or getattr(
                image, "is_animated", False
            ):
                raise ValueError("Choose a still image up to 25 megapixels.")
            suffix = IMAGE_FORMATS[image.format]
            image.load()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("Choose a valid PNG, JPEG or WebP image.") from exc
    name = hashlib.sha256(raw).hexdigest() + "." + suffix
    folder = clip / "References"
    folder.mkdir(exist_ok=True)
    target = folder / name
    if not target.exists():
        tmp = target.with_suffix("." + uuid.uuid4().hex)
        try:
            tmp.write_bytes(raw)
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
    return dict(
        file=name, name=image_name(request.args.get("name", "Image")), role="reference"
    )


@app.get("/images/<id>/<name>")
def get_image(id, name):
    path = reference_path(locate(id), name)
    if "thumb" in request.args:
        thumb = path.parent / "thumbs" / (path.stem + ".png")
        if not thumb.exists():
            thumb.parent.mkdir(exist_ok=True)
            tmp = thumb.with_suffix("." + uuid.uuid4().hex)
            try:
                with Image.open(path) as image:
                    image.thumbnail((160, 160))
                    ImageOps.exif_transpose(image).convert("RGBA").save(tmp, format="PNG")
                tmp.replace(thumb)
            finally:
                tmp.unlink(missing_ok=True)
        path = thumb
    response = send_file(path, conditional=True)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.post("/api/import")
def upload():
    name = Path(request.args["name"])
    if name.suffix.lower() not in {".mp4", ".m4v", ".mkv", ".mov", ".webm", ".avi"}:
        raise ValueError("Choose MP4, MOV, MKV, AVI or WebM.")
    if (
        not request.content_length
        or request.content_length + 400000000 > shutil.disk_usage(LIB).free
    ):
        raise ValueError("Insufficient free space for local copy.")
    d = LIB / uuid.uuid4().hex
    d.mkdir()
    path = d / ("source" + name.suffix.lower())
    try:
        with path.open("wb") as f:
            shutil.copyfileobj(request.stream, f, 1024 * 1024)
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise
    return job(add_file, d, name.stem[:128], path)


@app.post("/api/save/<id>")
def save(id):
    with lock:
        p = locate(id) / "clip.json"
        doc = get(p)
        if doc["version"] != request.json["version"]:
            return jsonify(
                error="This clip changed in another window. Reload before editing."
            ), 409
        update(doc, request.json)
        write_id = request.json.get("writeId")
        doc["lastWrite"] = str(uuid.UUID(write_id)) if write_id else None
        if not keep(doc):
            raise ValueError("Leave at least one frame.")
        put(p, doc)
        try:
            snapshot()
        except Exception:
            logging.exception("Review refresh failed after saving clip")
            return dict(version=doc["version"], warning="Clip saved. Retry save to refresh the review.")
        return dict(version=doc["version"])


@app.post("/api/style")
def style():
    with lock:
        put(DATA / "style.json", dict(text=str(request.json["text"])[:32000]))
        snapshot()
    return {}


@app.post("/api/round")
def round_notes():
    if request.json.get("confirmed") is not True:
        abort(400)
    with lock:
        folder = ROUNDS / stamp()
        folder.mkdir()
        try:
            snapshot()
            snapshot(folder)
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return {"path": str(folder / "Review.md")}


@app.post("/api/voice")
def voice():
    if not dictation_ready():
        raise ValueError("Run run.py --voice and restart to enable dictation.")
    if not request.content_length or request.content_length > 12 * 1024 * 1024:
        raise ValueError("Record a shorter note.")
    with tempfile.TemporaryDirectory(dir=DATA) as t:
        wav = Path(t) / "dictation.wav"
        run(
            [
                FF,
                "-v",
                "error",
                "-protocol_whitelist",
                "pipe",
                "-i",
                "pipe:0",
                "-t",
                "125",
                "-ar",
                "16000",
                "-ac",
                "1",
                wav,
            ],
            request.data,
        )
        from pywhispercpp.model import Model

        model = Model(
            str(MODEL),
            language="en",
            n_threads=min(5, os.cpu_count() or 1),
            print_progress=False,
            print_realtime=False,
        )
        txt = " ".join(
            segment.text.strip() for segment in model.transcribe(str(wav))
        ).strip()
        return dict(text=txt)


@app.post("/api/export/<id>")
def do_export(id):
    doc=get(locate(id) / "clip.json")
    other=(request.get_json(silent=True) or {}).get("append")
    if not other:
        return job(export,doc)
    second=get(locate(other) / "clip.json")
    if other==id or canvas(doc)!=canvas(second):
        raise ValueError("Choose another clip with matching aspect ratio.")
    return job(join_pair,doc,second)


def join_pair(j,first,second):
    # Generate verified, edited intermediates. Align silent and voiced clips to video time.
    target=OUT/("Sequence - "+stamp()+"-"+uuid.uuid4().hex[:5]+" - 1080p60.mp4")
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        path=Path(temp)
        cmd=[FF,"-nostdin","-v","error","-y"]
        filters=[]
        frames=0
        for index,doc in enumerate((first,second)):
            movie=path/export({},doc,path)
            cmd.extend(["-protocol_whitelist","file,pipe","-i",movie])
            n=sum(b-a for a,b in keep(doc))
            frames+=n
            filters.append(f"[{index}:v]setsar=1,setpts=PTS-STARTPTS[v{index}]")
            audio=f"[{index}:a]aresample=48000,aformat=channel_layouts=stereo,apad" if doc["audio"] else "anullsrc=r=48000:cl=stereo"
            filters.append(f"{audio},atrim=end_sample={800*n},asetpts=PTS-STARTPTS[a{index}]")
            j["progress"]=(index+1)*26
        filters.append("[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
        final=path/"joined.mp4"
        run(cmd+["-filter_complex",";".join(filters),"-map","[v]","-map","[a]","-c:v","libx264",
                 "-preset","veryfast","-threads","6","-crf","16","-pix_fmt","yuv420p","-r","60",
                 "-c:a","aac","-b:a","192k","-movflags","+faststart",final])
        info=probe(final)
        if abs(info["frames"]-frames)>1 or not info["audio"] or info["fps"]!=60 or (info["width"],info["height"])!=canvas(first):
            raise ValueError("Joined export failed validation.")
        final.rename(target)
    return target.name


@app.get("/api/job/<key>")
def status(key):
    return jobs[key]


@app.get("/output/<name>")
def output(name):
    return send_from_directory(OUT, name, as_attachment=True)


@app.post("/api/folder/<what>")
def folder(what):
    path = str(dict(rounds=ROUNDS, library=LIB, exports=OUT, root=DATA)[what])
    if os.name == "nt":
        os.startfile(path)
    else:
        sp.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
    return {}


if __name__ == "__main__":
    raise SystemExit("Start the private edition with Cutnote.exe")
