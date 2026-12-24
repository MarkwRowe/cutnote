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
if not (APP / "engine").is_dir():
    sys.path.append(str(APP.parents[1]))  # Running from the source tree.
from engine import actions, brain, draft, models as ai, phone as phones, rounds, styles  # noqa: E402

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
    # Anamorphic footage stores narrow pixels. Use the size a player shows.
    wide, _, tall = s.get("sample_aspect_ratio", "1:1").partition(":")
    square = wide == tall or not int(wide or 0) or not int(tall or 0)
    if not square:
        w = max(2, round(w * int(wide) / int(tall)))
    sound = next((x for x in inf["streams"] if x["codec_type"] == "audio"), None)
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
        audio=sound["codec_name"] if sound else None,
        delay=float(sound.get("start_time") or 0) - float(s.get("start_time") or 0)
        if sound
        else 0,
        pixels=s.get("pix_fmt"),
        square=square,
    )


# Convert narrow or wide pixels to square ones before framing.
SQUARE = "scale='if(eq(sar,1)+eq(sar,0),iw,trunc(iw*sar/2)*2)':ih,setsar=1"


def align(delay, rate):
    """Keep sound that starts before or after the picture in sync with it."""
    samples = round(abs(delay) * rate)
    if not samples:
        return ""
    if delay > 0:
        return f",adelay={samples}S:all=1"
    return f",atrim=start_sample={samples},asetpts=PTS-STARTPTS"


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
        "-af",
        f"aresample={rate},asetpts=PTS-STARTPTS" + align(meta["delay"], rate),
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
        or meta["pixels"] not in ("yuv420p", "yuvj420p")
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


damaged = set()


def docs():
    """Read every clip. One unreadable file must not hide the rest of the library."""
    found = []
    for p in sorted(LIB.glob("*/clip.json"), key=lambda f: f.parent.stat().st_ctime):
        try:
            found.append(get(p))
            damaged.discard(p.parent.name)
        except (OSError, ValueError):
            if p.parent.name not in damaged:
                logging.exception("Could not read clip %s", p.parent.name)
            damaged.add(p.parent.name)
    return found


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


def validate_images(note, clip, known=()):
    images = note.get("images", [])
    if not isinstance(images, list) or len(images) > 8:
        raise ValueError("Attach up to eight images per note.")
    for i, image in enumerate(images):
        if not isinstance(image, dict) or image.get("role") not in IMAGE_ROLES:
            raise ValueError("Choose how to use this image.")
        try:
            file = reference_path(clip, image.get("file")).name
        except ValueError:
            # A saved image can be deleted outside Cutnote. Keep the note editable.
            if image.get("file") not in known:
                raise
            file = image["file"]
        images[i] = dict(
            file=file, name=image_name(image.get("name", "")), role=image["role"]
        )


def review_images(clips, folder):
    # Work on the in-memory snapshot. Never trust a path supplied by the client.
    for clip in clips:
        for note in clip["notes"]:
            for image in note.get("images", []):
                source = LIB / clip["id"] / "References" / image["file"]
                if not source.is_file():
                    image.update(missing=True, path=str(source), relativePath=None)
                    continue
                source = reference_path(LIB / clip["id"], image["file"])
                dest = folder / "References" / source.name
                if not dest.exists():
                    dest.parent.mkdir(exist_ok=True)
                    shutil.copyfile(source, dest)
                image["path"] = str(dest)
                image["relativePath"] = dest.relative_to(folder).as_posix()


def snapshot():
    """Refresh the workspace's style file and video list. Notes are only written per video, in rounds."""
    clips = docs()
    manual, remembered = rounds.preferences(sys.modules[__name__], clips)
    put(DATA / "Editing style.md", "\n".join(["# Editing preferences", "", manual, "", *("- " + x for x in remembered)]) + "\n")
    put(DATA / "Review.md", rounds.index(sys.modules[__name__], clips))
    put(DATA / "Review.json", dict(videos=[
        dict(id=c["id"], title=c["title"], open=sum(not n["done"] for n in c["notes"])) for c in clips]))


LOOKS = {"none":"", "mono":",hue=s=0", "vivid":",eq=saturation=1.35:contrast=1.08", "mirror":",hflip"}


def update(doc, data):
    known = {i["file"] for n in doc["notes"] for i in n.get("images", [])}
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
                validate_images(x, LIB / doc["id"], known)
                r = x["rect"]
                if r is not None and (
                    not isinstance(r, list)
                    or len(r) != 4
                    or not all(isinstance(i, (float, int)) and 0 <= i <= 1 for i in r)
                ):
                    raise ValueError("Bad selection.")
                if r is not None:
                    r[2:] = min(r[2], 1 - r[0]), min(r[3], 1 - r[1])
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


def timeline(doc):
    """Timeline edits plus the changes kept from an AI draft."""
    return doc["edits"] + doc.get("draft", [])


def keep(doc):
    a = 0
    seg = []
    for e in sorted(timeline(doc), key=lambda x: x["a"]):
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
    with tempfile.TemporaryDirectory() as art:
        return render(j, doc, Path(art), dest)


def render(j, doc, art, dest):
    width, height = canvas(doc)
    spans = keep(doc)
    if not spans:
        raise ValueError("The whole clip is cut.")
    length = sum(b - a for a, b in spans)
    name = (
        (re.sub(r"[^\w .-]", "", doc["title"])[:60].strip(" .") or "Cutnote")
        + " - "
        + stamp()
        + " - 1080p60.mp4"
    )
    temp = dest / (uuid.uuid4().hex + ".partial.mp4")
    audio = bool(doc["audio"])
    delay = probe(LIB / doc["id"] / doc["original"])["delay"] if audio else 0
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
        not timeline(doc) and doc.get("look","none")=="none"
        and (doc["width"], doc["height"], doc["fps"], doc["codec"], doc["audio"])
        == (width, height, 60, "h264", "aac")
        and doc.get("square", True)
        and doc.get("pixels", "yuv420p") == "yuv420p"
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
                "[0:a:0]aresample=48000,asetpts=PTS-STARTPTS"
                + align(delay, 48000)
                + ",apad=whole_len="
                + str(doc["frames"] * 800)
                + ",asetnsamples=n=800:p=1"
            )
            for e in timeline(doc):
                if e["kind"] in ("mute", "volume"):
                    level = e["amount"] / 100 if e["kind"] == "volume" else 0
                    af += f",volume={level:g}:enable='between(n,{e['a']},{e['b']})'"
            fc.append(af + "[a0]")
        # Both streams select the same frame indices.
        expr = "+".join(f"between(n,{a},{b - 1})" for a, b in spans)
        changes = doc.get("draft", [])
        if draft.visual(changes):
            fc.append(f"[v0]{SQUARE},{zoom},setsar=1,format=yuv420p[c0]")
            steps, last, layers = draft.video(changes, (width, height), "c0", 1)
            for i, e in enumerate(layers):
                data, (x, y, _, _) = rounds.layer_png(sys.modules[__name__], doc, e)
                (art / f"{i}.png").write_bytes(data)
                cmd += ["-i", f"{i}.png"]
                steps = [s.replace(f"@X{i}@", f"{x}:{y}") for s in steps]
            fc += steps
            fc.append(f"[{last}]select='{expr}',setpts=N/(60*TB),setsar=1,format=yuv420p[vid]")
        else:
            fc.append(
                f"[v0]select='{expr}',setpts=N/(60*TB),{SQUARE},{zoom},setsar=1,format=yuv420p[vid]"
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
                cwd=art,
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
            damaged=len(damaged),
            voice=dictation_ready(),
            style=get(DATA / "style.json", {"text": ""})["text"],
            prefs=get(DATA / "prefs.json", {}),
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
    if kind not in ("movie", "poster", "strip"):
        abort(404)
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
    """Save a round for one video. Other videos' notes never go along."""
    data = request.json or {}
    if data.get("confirmed") is not True:
        abort(400)
    with lock:
        doc = get(locate(str(data.get("clip") or "")) / "clip.json")
        clips = docs()
        folder = ROUNDS / rounds.folder_name(doc, stamp())
        folder.mkdir()
    try:
        return {"path": str(rounds.write(sys.modules[__name__], doc, clips, folder))}
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


@app.get("/api/draft/<id>")
def draft_state(id):
    """A new draft from an editing AI, if there is one that was not kept or skipped yet."""
    doc = get(locate(id) / "clip.json")
    found = rounds.find(sys.modules[__name__], doc)
    if not found or found[2] == doc.get("draftSeen"):
        return dict(key=None)
    if found[2] == request.args.get("have"):
        return dict(key=found[2], same=True)
    result = rounds.load(sys.modules[__name__], doc, found)
    if "edits" in result:
        result["edits"] = rounds.placed(sys.modules[__name__], doc, result["edits"])
    return result


@app.get("/api/kept/<id>")
def draft_kept(id):
    doc = get(locate(id) / "clip.json")
    return dict(edits=rounds.placed(sys.modules[__name__], doc, doc.get("draft", [])))


@app.get("/api/layer/<id>/<which>/<int:i>.png")
def draft_layer(id, which, i):
    doc = get(locate(id) / "clip.json")
    edits = doc.get("draft", [])
    if which != "kept":
        found = rounds.find(sys.modules[__name__], doc)
        if not found or found[2] != which:
            abort(404)
        edits = rounds.load(sys.modules[__name__], doc, found).get("edits", [])
    if i >= len(edits) or edits[i]["kind"] not in draft.LAYERS:
        abort(404)
    return send_file(io.BytesIO(rounds.layer_png(sys.modules[__name__], doc, edits[i])[0]), mimetype="image/png")


@app.post("/api/draft/<id>")
def draft_settle(id):
    """Keep the chosen changes, skip the draft or clear what was kept. Nothing renders here."""
    with lock:
        p = locate(id) / "clip.json"
        doc = get(p)
        rounds.settle(sys.modules[__name__], doc, request.json or {})
        doc["version"] += 1
        put(p, doc)
        try:
            snapshot()
        except Exception:
            logging.exception("Review refresh failed after a draft")
        return dict(clip={k: v for k, v in doc.items() if k != "peaks"})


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


def ai_settings():
    return get(DATA / "ai.json", None)


def request_items(doc, data):
    """One typed request, with the time and box selected in the editor."""
    text = str(data.get("text") or "").strip()
    if not text:
        return []
    view = data.get("view") or {}
    frame = max(0, min(doc["frames"] - 1, int(view.get("frame") or 0)))
    chosen = view.get("range")
    chosen = (int(chosen[0]), int(chosen[1])) if chosen else None
    rect = actions._rect(view["rect"]) if view.get("rect") else None
    return [dict(text=text[:600], range=chosen, frame=frame, rect=rect)]


def plan_style(data):
    style = data.get("style") or None
    if style is not None and style not in styles.STYLES:
        raise ValueError("Unknown style.")
    pace = data.get("pace") if data.get("pace") in styles.PACE else "normal"
    skip = tuple(str(x) for x in (data.get("skip") or ())[:20])
    return style, pace, skip


@app.get("/api/styles")
def style_list():
    return dict(styles=[
        dict(key=k, name=s["name"], group=s["group"], aspect=s["aspect"], about=s["about"], skills=s["skills"])
        for k, s in styles.STYLES.items()
    ])


@app.post("/api/plan/<id>")
def make_plan(id):
    """Propose notes for a request or a creator style. Nothing is saved yet."""
    doc = get(locate(id) / "clip.json")
    data = request.json or {}
    items = request_items(doc, data)
    style, pace, skip = plan_style(data)
    if not items and not style:
        raise ValueError("Type a request or choose a style first.")
    return brain.understand(doc, items, ai_settings(), style, pace, skip)


@app.post("/api/answer/<id>")
def read_reply(id):
    """Read an answer pasted back from Claude, ChatGPT or any other AI app."""
    doc = get(locate(id) / "clip.json")
    data = request.json or {}
    return brain.answer(doc, request_items(doc, data), str(data.get("reply") or "")[:20000])


@app.post("/api/accept/<id>")
def accept_notes(id):
    """Save the notes from the steps the user accepted."""
    with lock:
        p = locate(id) / "clip.json"
        doc = get(p)
        data = request.json or {}
        if data.get("version") is not None and doc["version"] != data["version"]:
            return jsonify(error="This clip changed in another window. Reload before editing."), 409
        steps = data.get("steps")
        if not isinstance(steps, list) or not steps or len(steps) > 60:
            raise ValueError("Choose at least one step to add.")
        result = brain.apply(doc, steps)
        doc["version"] += 1
        put(p, doc)
        try:
            snapshot()
        except Exception:
            logging.exception("Review refresh failed after adding notes")
        return dict(result, version=doc["version"], clip=doc)


@app.get("/api/ai")
def ai_get():
    s = ai_settings() or dict(ai.DEFAULT)
    return dict(kind=s["kind"], url=s["url"], model=s["model"], key=bool(s.get("key")))


def ai_form():
    data, old = request.json or {}, ai_settings() or {}
    key = data.get("key")
    return dict(kind=data.get("kind", "ollama"), url=data.get("url", ""), model=data.get("model", ""),
                key=old.get("key", "") if key is None else key)


@app.post("/api/ai")
def ai_save():
    with lock:
        put(DATA / "ai.json", ai.clean(ai_form()))
    return ai_get()


@app.post("/api/ai/models")
def ai_models():
    return dict(models=ai.models(ai_form())[:200])


changes = phones.Changes()
phone = phones.Phone(sys.modules[__name__], changes)
agent = phones.Phone(sys.modules[__name__], changes, mode="agent")


@app.get("/api/phone")
def phone_state():
    return dict(phone.state(), agent=agent.server is not None)


@app.post("/api/phone")
def phone_switch():
    """Turn phone notes on or off, or show a fresh pairing code."""
    data = request.json or {}
    if data.get("on") is True:
        return phone.start()
    if data.get("on") is False:
        return phone.stop()
    if data.get("renew") is True:
        return phone.renew()
    abort(400)


@app.get("/api/agent")
def agent_state():
    return agent.state()


@app.post("/api/agent")
def agent_switch():
    """Turn the AI page on or off, or make a fresh link. It listens on this computer only."""
    data = request.json or {}
    if data.get("on") is True:
        return agent.start()
    if data.get("on") is False:
        return agent.stop()
    if data.get("renew") is True:
        return agent.renew()
    abort(400)


@app.post("/api/prefs")
def prefs_save():
    theme = (request.json or {}).get("theme")
    if theme not in ("light", "dark"):
        raise ValueError("Unknown theme.")
    with lock:
        put(DATA / "prefs.json", dict(get(DATA / "prefs.json", {}), theme=theme))
    return {}


@app.get("/api/job/<key>")
def status(key):
    return jobs.get(key) or abort(404)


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
