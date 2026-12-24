"""Draft edits: a small Draft.json from an editing AI, played live in Cutnote before any render.

The AI writes one short file beside the saved round. Cutnote checks it, plays it over the
original video and lets the person keep or skip each change. Only kept changes are rendered,
once, when the person exports. Text, images and outlines use the same picture in the preview
and in the export, and zooms use the same formula, so what was approved is what is rendered.
"""

import hashlib
import json
import re

from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import actions

FPS = actions.FPS
LIMIT = 120
KINDS = ("cut", "mute", "volume", "zoom", "text", "image", "outline", "blur", "look")
LAYERS = ("text", "image", "outline")
LOOKS = {"mono": "hue=s=0", "vivid": "eq=saturation=1.35:contrast=1.08", "mirror": "hflip"}
EASE = {"punch": 8, "smooth": 40, "push": 0}
SIZES = {"small": 0.045, "medium": 0.065, "large": 0.095}
PLACES = {"top": 0.16, "middle": 0.5, "bottom": 0.8}

# Sent with every round, so each line has to earn its tokens.
GUIDE = """## Reply with Draft.json, not a render
Write Draft.json in this folder. Cutnote plays it live over the original so I can approve it. Don't render, re-encode or copy the video.
{"edits":[{"do":"cut","from":"00:01.00","to":"00:01.59","note":1},{"do":"zoom","from":2.5,"to":4,"box":[20,30,40,25],"amount":1.5,"ease":"punch","note":2}],"skipped":[{"note":3,"why":"needs new footage"}]}
- do: cut | mute | volume (amount 0-100) | zoom (amount 1.1-4; ease punch, smooth or push; box = target) | text (text; at top, middle or bottom, or box; size small, medium or large; color) | image (image = file name; box) | outline (box; color) | blur (box) | look (look mono, vivid or mirror)
- from/to: original time, as below or in seconds. box: x,y,width,height in % of the canvas. note: the note it answers.
- List what this can't express under skipped. If Draft.error.txt appears, fix Draft.json."""


def _time(value, frames, last=False):
    text = str(value).strip().lower().rstrip("s")
    match = re.fullmatch(r"(?:(\d+):)?(\d+):(\d{1,2})(?:[.:](\d{1,2}))?", text)
    if match:
        hours, minutes, seconds, rest = (int(x or 0) for x in match.groups())
        frame = ((hours * 60 + minutes) * 60 + seconds) * FPS + rest
    elif re.fullmatch(r"\d+(\.\d+)?", text):
        frame = round(float(text) * FPS)
    else:
        raise ValueError(f"write times like 00:12.30 or 12.5, not {value!r}")
    if frame > frames or (frame == frames and not last):
        raise ValueError(f"{value} is past the end of the video ({actions.stamp(frames - 1)})")
    return min(frame, frames - 1)


def _box(value):
    if (not isinstance(value, list) or len(value) != 4
            or not all(type(v) in (int, float) and 0 <= v <= 100 for v in value)):
        raise ValueError("box must be [x, y, width, height] in percent, 0 to 100")
    x, y, w, h = (v / 100 for v in value)
    w, h = min(w, 1 - x), min(h, 1 - y)
    if w < 0.01 or h < 0.01:
        raise ValueError("box is too small or outside the picture")
    return [round(v, 4) for v in (x, y, w, h)]


def _choice(raw, key, options, default=None):
    value = raw.get(key, default)
    if value not in options:
        raise ValueError(f"{key} must be one of: {', '.join(options)}")
    return value


def _number(raw, key, low, high, default):
    value = raw.get(key, default)
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{key} must be a number from {low} to {high}")
    return value


def _color(raw, default):
    value = str(raw.get("color") or default).lower()
    value = actions.COLORS.get(value, value)
    if not re.fullmatch(r"#[0-9a-f]{6}", value):
        raise ValueError(f"color must be #rrggbb or one of: {', '.join(actions.COLORS)}")
    return value


def _edit(raw, frames, find_image):
    if not isinstance(raw, dict):
        raise ValueError("must be an object")
    kind = _choice(raw, "do", KINDS)
    if "from" not in raw or "to" not in raw:
        raise ValueError("needs from and to")
    a, b = _time(raw["from"], frames), _time(raw["to"], frames, True)
    if b < a:
        raise ValueError("to is before from")
    # "kind", "a" and "b" match timeline edits, so cuts and mutes share their code.
    edit = dict(kind=kind, a=a, b=b)
    if type(raw.get("note")) is int:
        edit["note"] = raw["note"]
    if raw.get("box") is not None:
        edit["box"] = _box(raw["box"])
    elif kind in ("blur", "outline", "image"):
        raise ValueError(f"{kind} needs a box")
    if kind == "volume":
        edit["amount"] = _number(raw, "amount", 0, 100, 40)
    elif kind == "zoom":
        edit.update(amount=_number(raw, "amount", 1.05, 4, 1.4), ease=_choice(raw, "ease", EASE, "punch"))
    elif kind == "look":
        edit["look"] = _choice(raw, "look", LOOKS)
    elif kind == "outline":
        edit["color"] = _color(raw, "yellow")
    elif kind == "image":
        name = str(raw.get("image") or "").replace("\\", "/").split("/")[-1]
        find_image(name)
        edit["image"] = name
    elif kind == "text":
        text = str(raw.get("text") or "").strip()
        if not text or len(text) > 200:
            raise ValueError("text needs 1 to 200 characters")
        edit.update(text=text, at=_choice(raw, "at", PLACES, "bottom"),
                    size=_choice(raw, "size", SIZES, "medium"), color=_color(raw, "white"))
    return edit


def left(edits, frames):
    """Frames that remain after cuts."""
    total, end = frames, 0
    for e in sorted((e for e in edits if e["kind"] == "cut"), key=lambda e: e["a"]):
        total -= max(0, e["b"] + 1 - max(end, e["a"]))
        end = max(end, e["b"] + 1)
    return total


def read(text, frames, find_image):
    """Check a Draft.json. Every problem is listed at once, so one more try is enough."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"Draft.json is not valid JSON: {exc}") from exc
    if isinstance(data, list):
        data = {"edits": data}
    raw = data.get("edits") if isinstance(data, dict) else None
    if not isinstance(raw, list) or len(raw) > LIMIT:
        raise ValueError(f'Draft.json needs an "edits" list with at most {LIMIT} entries')
    edits, problems = [], []
    for i, item in enumerate(raw, 1):
        try:
            edits.append(_edit(item, frames, find_image))
        except ValueError as exc:
            problems.append(f"edit {i}: {exc}")
    for kind in ("zoom", "look"):
        found = sorted((e for e in edits if e["kind"] == kind), key=lambda e: e["a"])
        for one, two in zip(found, found[1:]):
            if two["a"] <= one["b"]:
                problems.append(f"two {kind} edits overlap at {actions.stamp(two['a'])}")
    if not problems and left(edits, frames) < 1:
        problems.append("the cuts remove the whole video")
    edits.sort(key=lambda e: e["a"])
    if problems:
        raise ValueError("\n".join(problems[:20]))
    skipped = data.get("skipped")
    skipped = [
        dict(note=s.get("note") if type(s.get("note")) is int else None, why=str(s.get("why") or "")[:200])
        for s in (skipped if isinstance(skipped, list) else [])[:50] if isinstance(s, dict)
    ]
    return edits, skipped


def compact(edits):
    """Kept edits in the Draft.json form, for the next round."""
    out = []
    for e in edits:
        item = {"do": e["kind"], "from": actions.stamp(e["a"]), "to": actions.stamp(e["b"])}
        if "box" in e:
            item["box"] = [round(v * 100, 1) for v in e["box"]]
        item.update({k: e[k] for k in ("amount", "ease", "look", "image", "text", "at", "size", "color") if k in e})
        out.append(item)
    return json.dumps({"edits": out}, ensure_ascii=False, separators=(",", ":"))


def key(folder, text):
    return hashlib.sha256((folder + "\n" + text).encode()).hexdigest()[:16]


# Pictures used by both the preview and the export.

def _wrap(text, font, width):
    lines = []
    for part in text.splitlines():
        line = ""
        for word in part.split():
            trial = f"{line} {word}".strip()
            if line and font.getlength(trial) > width:
                lines.append(line)
                line = word
            else:
                line = trial
        lines.append(line)
    return "\n".join(lines)


def layer(edit, size, font_file, find_image):
    """One text, image or outline as (picture, x, y) in canvas pixels."""
    width, height = size
    short = min(size)
    box = edit.get("box")
    if box:
        x, y = round(box[0] * width), round(box[1] * height)
        w, h = max(2, round(box[2] * width)), max(2, round(box[3] * height))
    if edit["kind"] == "outline":
        line = max(4, short // 150)
        picture = Image.new("RGBA", (w, h))
        ImageDraw.Draw(picture).rounded_rectangle(
            (0, 0, w - 1, h - 1), radius=line * 3, outline=edit["color"], width=line)
        return picture, x, y
    if edit["kind"] == "image":
        with Image.open(find_image(edit["image"])) as source:
            picture = ImageOps.contain(ImageOps.exif_transpose(source).convert("RGBA"), (w, h), Image.LANCZOS)
        return picture, x + (w - picture.width) // 2, y + (h - picture.height) // 2
    points = round(short * SIZES[edit["size"]])
    font = ImageFont.truetype(str(font_file), points)
    try:
        font.set_variation_by_axes([800])
    except OSError:
        pass  # A static font or a FreeType build without variations still draws the words.
    text = _wrap(edit["text"], font, w if box else width * 0.84)
    stroke = max(2, points // 11)
    style = dict(font=font, stroke_width=stroke, align="center", spacing=points // 6)
    x0, y0, x1, y1 = ImageDraw.Draw(Image.new("RGBA", (1, 1))).multiline_textbbox((0, 0), text, **style)
    picture = Image.new("RGBA", (int(x1 - x0) + 2, int(y1 - y0) + 2))
    dark = sum(int(edit["color"][i:i + 2], 16) for i in (1, 3, 5)) < 200
    ImageDraw.Draw(picture).multiline_text(
        (1 - x0, 1 - y0), text, fill=edit["color"], stroke_fill="white" if dark else "black", **style)
    cx, cy = (x + w / 2, y + h / 2) if box else (width / 2, height * PLACES[edit["at"]])
    x = min(max(0, round(cx - picture.width / 2)), max(0, width - picture.width))
    y = min(max(0, round(cy - picture.height / 2)), max(0, height - picture.height))
    return picture, x, y


# Export.

def ramps(e):
    """Frames used to ease a zoom in and out. ui/draft.js uses the same numbers."""
    length = e["b"] - e["a"]
    if e["ease"] == "push":
        return max(1, length), 0
    ease = max(1, min(EASE[e["ease"]], length // 2))
    return ease, ease


def _zoom(e):
    def smooth(value):
        t = f"clip({value},0,1)"
        return f"({t}*{t}*(3-2*{t}))"

    into, out = ramps(e)
    rise = smooth(f"(n-{e['a']})/{into}")
    fall = f"*{smooth(f'({e['b']}-n)/{out}')}" if out else ""
    return f"between(n,{e['a']},{e['b']})*{e['amount'] - 1:.4f}*{rise}{fall}"


def visual(edits):
    return any(e["kind"] not in ("cut", "mute", "volume") for e in edits)


def video(edits, size, start, first_input):
    """Filters that draw kept edits on original frame numbers, before cuts are removed.

    start is the label to read. Returns (filters, last label, edits that need a picture input).
    """
    width, height = size
    filters, layers, label, count = [], [], start, 0

    def step(text, more=""):
        nonlocal label, count
        count += 1
        filters.append(f"[{label}]{more}{text}[fx{count}]")
        label = f"fx{count}"

    def during(e):
        return f"enable='between(n,{e['a']},{e['b']})'"

    def place(kinds):
        for e in edits:
            if e["kind"] in kinds:
                layers.append(e)
                step(f"overlay=@X{len(layers) - 1}@:eof_action=repeat:{during(e)}",
                     f"[{first_input + len(layers) - 1}:v]")

    for e in edits:
        if e["kind"] == "look":
            look = LOOKS[e["look"]]
            step(f"{look}{':' if '=' in look else '='}{during(e)}")
    for e in edits:
        if e["kind"] == "blur":
            x, y, w, h = (int(v * s) // 2 * 2 for v, s in zip(e["box"], (width, height, width, height)))
            count += 1
            filters.append(f"[{label}]split[ba{count}][bb{count}]")
            filters.append(f"[bb{count}]crop={max(8, w)}:{max(8, h)}:{x}:{y},"
                           f"gblur=sigma={min(size) * 0.022:.1f}[bc{count}]")
            label = f"ba{count}"
            step(f"overlay={x}:{y}:{during(e)}", f"[bc{count}]")
    place(("outline",))
    zooms = [e for e in edits if e["kind"] == "zoom"]
    if zooms:
        extra = "+".join(_zoom(e) for e in zooms)
        cx, cy = ("+".join(f"between(n,{e['a']},{e['b']})*{c:.4f}" for e, c in
                           ((e, _center(e)[axis]) for e in zooms)) for axis in (0, 1))
        step(f"format=yuv444p,scale=w='2*trunc({width}*(1+{extra})/2)':h='2*trunc({height}*(1+{extra})/2)'"
             f":eval=frame:flags=bilinear,crop={width}:{height}:x='{width}*({extra})*({cx})'"
             f":y='{height}*({extra})*({cy})',format=yuv420p")
    place(("text", "image"))
    return filters, label, layers


def _center(e):
    x, y, w, h = e.get("box") or [0, 0, 1, 1]
    return x + w / 2, y + h / 2
