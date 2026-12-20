"""Turn plain requests into precise notes for whoever edits the video.

Cutnote is the note taker, not the editor: it never renders effects or writes content.
Common requests are read by rules, with no model. When a model is used it only sorts
the request into the same small form of fixed choices, so a small model and a large one
give identical notes whenever they pick the same options. Cutnote writes each note
from a template, with the time and box the user marked.
"""

import difflib
import json
import re

FPS = 60
CAPTIONS = ("pop", "karaoke", "clean", "boxed", "minimal", "pixel", "block")
HIGHLIGHTS = ("outline", "glow", "spotlight", "box", "arrow")
MASKS = ("blur", "pixelate", "hide", "dim_background", "blur_background")
POSITIONS = ("top", "middle", "bottom")
EASES = ("punch", "smooth")
LOOKS = ("none", "mono", "vivid", "mirror")
PACES = ("calm", "normal", "fast")
COLORS = {
    "yellow": "#ffd400", "red": "#ff3b30", "white": "#ffffff", "green": "#34c759",
    "blue": "#0a84ff", "orange": "#ff9500", "pink": "#ff2d92", "purple": "#af52de",
    "black": "#000000",
}
WHEN = ("selection", "clip", "now", "start", "end")
WHERE = ("box", "faces", "frame")
KINDS = ("cut", "mute", "volume", "highlight", "mask", "caption", "text", "zoom", "look", "style")
STEP_FIELDS = ("note", "do", "when", "seconds", "where", "style", "color", "position", "text", "amount")
TAGS = dict(cut="Timing", mute="Audio", volume="Audio", highlight="Graphics", mask="Graphics",
            caption="Captions", text="Graphics", zoom="Zoom", look="Color", style="General")
LIMIT = 6  # Edits per request. Keeps answers short and easy to review.

# A flat form with fixed choices. Small models follow these far better than free text.
SCHEMA = {
    "type": "object",
    "properties": {
        "steps": {
            "type": "array",
            "maxItems": LIMIT,
            "items": {
                "type": "object",
                "properties": {
                    "do": {"enum": list(KINDS)},
                    "when": {"enum": list(WHEN)},
                    "seconds": {"type": ["number", "null"]},
                    "where": {"enum": list(WHERE)},
                    "style": {"type": ["string", "null"]},
                    "color": {"type": ["string", "null"]},
                    "position": {"enum": [*POSITIONS, None]},
                    "text": {"type": ["string", "null"]},
                    "amount": {"type": ["number", "null"]},
                    "note": {"type": ["integer", "null"]},
                },
                "required": ["do", "when", "where"],
            },
        },
        "question": {"type": ["string", "null"]},
    },
    "required": ["steps"],
}

# Every model gets this brief. It is deliberately short to save tokens.
BRIEF = """You sort video editing notes into JSON steps for Cutnote. Reply with JSON only.
Cutnote writes each step as a precise note for the video editor. You only pick options.

Each note has a number, a time and sometimes a drawn box.
Each step: {"note", "do", "when", "where", plus optional fields}.
note: the number of the note the step is for.
do: cut | mute | volume | highlight | mask | caption | text | zoom | look | style
when: selection (the note's time) | clip (whole video) | now (the note's moment)
      | start or end (first/last "seconds")
where: box (the note's drawn box) | faces (every face) | frame (whole picture)
highlight style: outline | glow | spotlight | box | arrow
mask style: blur | pixelate | hide | dim_background | blur_background
caption and text style: pop | karaoke | clean | boxed | minimal | pixel | block
position: top | middle | bottom.  color: yellow red white green blue orange pink purple
zoom: amount 1.05 to 2.0, style punch or smooth.  volume: amount in dB, -24 to 12.
look style: none | mono | vivid | mirror.  style: a creator style name, amount unused.
text: words to show on screen, copied exactly from the note. Never write new words.

Rules: use only the options above. Use "box" only when the note has a box.
Add no steps for notes that are not edit requests. If you cannot tell what a note
wants, add no steps for it and write a short "question".

Examples (one note each)
1. [00:04.00 to 00:06.00, box] highlight this in yellow -> {"steps":[{"note":1,"do":"highlight","when":"selection","where":"box","style":"outline","color":"yellow"}]}
1. [00:00.00, no box] blur everyone's face -> {"steps":[{"note":1,"do":"mask","when":"clip","where":"faces","style":"blur"}]}
1. [00:00.00, no box] add big bouncy captions at the top -> {"steps":[{"note":1,"do":"caption","when":"clip","where":"frame","style":"pop","position":"top"}]}
1. [00:12.30, no box] punch in 20% and make it black and white -> {"steps":[{"note":1,"do":"zoom","when":"now","where":"frame","style":"punch","amount":1.2},{"note":1,"do":"look","when":"clip","where":"frame","style":"mono"}]}
1. [00:00.00, no box] write 'NO WAY' over the first two seconds -> {"steps":[{"note":1,"do":"text","when":"start","seconds":2,"where":"frame","text":"NO WAY","style":"pop"}]}
1. [00:00.00, no box] edit it like a podcast clip -> {"steps":[{"note":1,"do":"style","when":"clip","where":"frame","style":"podcast"}]}"""


class Unclear(ValueError):
    """The request needs one more detail from the user."""


class Question(Unclear):
    """The model chose to ask the user something instead of guessing."""


def _closest(value, options, fallback=None):
    """Accept near misses such as "Glow", "glowing" or "pixelated"."""
    if value is None:
        return fallback
    text = re.sub(r"[^a-z_ ]", "", str(value).lower()).strip().replace(" ", "_")
    if text in options:
        return text
    for option in options:
        if option and (text.startswith(option) or option.startswith(text)) and len(text) >= 3:
            return option
    found = difflib.get_close_matches(text, [o for o in options if o], 1, 0.6)
    return found[0] if found else fallback


def _number(value, low, high, fallback):
    try:
        number = float(str(value).strip().rstrip("%x×"))
    except (TypeError, ValueError):
        return fallback
    if number != number:
        return fallback
    return min(high, max(low, number))


def tidy(step):
    """Clean one step from any source. Unknown fields are ignored, near misses are fixed."""
    if not isinstance(step, dict):
        raise Unclear("I could not read that request.")
    do = _closest(step.get("do") or step.get("action") or step.get("kind"), KINDS)
    if not do:
        raise Unclear(f"Cutnote cannot do “{step.get('do')}” yet.")
    when = _closest(step.get("when"), WHEN, "selection")
    where = _closest(step.get("where"), WHERE, "frame")
    out = dict(do=do, when=when, where=where)
    note = _number(step.get("note"), 1, 999, None)
    if note:
        out["note"] = int(note)
    seconds = _number(step.get("seconds"), 0.1, 600, None)
    if seconds:
        out["seconds"] = seconds
    style = step.get("style")
    if do == "highlight":
        out["style"] = _closest(style, HIGHLIGHTS, "outline")
    elif do == "mask":
        out["style"] = _closest(style, MASKS, "blur")
    elif do in ("caption", "text"):
        out["style"] = _closest(style, CAPTIONS, "pop" if do == "text" else "clean")
        out["position"] = _closest(step.get("position"), POSITIONS, "bottom" if do == "caption" else "middle")
    elif do == "zoom":
        out["style"] = _closest(style, EASES, "smooth")
        raw = _number(step.get("amount"), -1e6, 1e6, None)
        # Accept 1.2, "20%", 20 and 0.2 as the same 20% zoom.
        if raw is None or raw <= 0:
            amount = 1.15
        elif str(step.get("amount", "")).strip().endswith("%") or raw >= 3:
            amount = 1 + raw / 100
        elif raw < 1:
            amount = 1 + raw
        else:
            amount = raw
        out["amount"] = round(min(2.0, max(1.05, amount)), 3)
    elif do == "volume":
        out["amount"] = round(_number(step.get("amount"), -24, 12, -6))
    elif do == "look":
        out["style"] = _closest(style, LOOKS, "vivid")
    elif do == "style":
        out["style"] = str(style or "").strip()[:40]
        pace = _closest(step.get("amount"), PACES)
        if pace:
            out["amount"] = pace
    color = step.get("color")
    if do in ("highlight", "caption", "text") and color:
        name = _closest(color, list(COLORS))
        hex_value = str(color) if re.fullmatch(r"#[0-9a-fA-F]{6}", str(color)) else None
        out["color"] = name or next((k for k, v in COLORS.items() if v == (hex_value or "").lower()), hex_value)
    if do == "text":
        out["text"] = " ".join(str(step.get("text") or "").split())[:120]
        if not out["text"]:
            raise Unclear("What should the text say? Put the words in quotes.")
    return out


def read_answer(raw):
    """Read a model reply, even when it adds chatter or code fences around the JSON."""
    if isinstance(raw, dict):
        data = raw
    else:
        text = str(raw).strip()
        opens = [i for i, ch in enumerate(text) if ch in "{["]
        data = None
        for start in opens:
            try:
                data, _ = json.JSONDecoder().raw_decode(text[start:])
                break
            except ValueError:
                continue
        if data is None:
            raise Unclear("The model did not return edits.")
    if isinstance(data, list):
        data = {"steps": data}
    steps = data.get("steps") if isinstance(data, dict) else None
    if isinstance(data, dict) and steps is None and any(data.get(k) for k in ("do", "action", "kind")):
        steps = [data]
    if not steps:
        asked = isinstance(data, dict) and data.get("question")
        raise (Question if asked else Unclear)(str(asked or "Could you say that another way?")[:200])
    return [tidy(s) for s in steps[:LIMIT * 4]]


# Rules for everyday wording. Order matters: more specific words first.
_KIND_WORDS = [
    ("style", r"\b(?:edit|cut|make) (?:it|this|the video)? ?(?:like|as|in the style of|into) |\bstyle\b"),
    ("mask", r"\b(?:blur|pixel+ate|censor|mask|black out|cover up|hide|darken the background|dim the background|remove the background)"),
    ("highlight", r"\b(?:highlight|outline|glow|spotlight|circle|point (?:at|to)|arrow|draw attention|focus on)"),
    ("caption", r"\b(?:caption|subtitle|subs)\b|\bcaptions\b"),
    ("text", r"\b(?:add|put|write|show|type)\b.*\b(?:text|title|label|words?|saying|says)\b|\b(?:title|label)\b|[\"“'‘].+[\"”'’]"),
    ("zoom", r"\b(?:zoom|punch in|push in|push-in|punch-in|closer|crop in)"),
    ("look", r"\b(?:black and white|black & white|grayscale|greyscale|monochrome|vivid|saturat|mirror|flip|normal colou?rs?|remove the effect)"),
    ("mute", r"\b(?:mute|silence)"),
    ("volume", r"\b(?:louder|quieter|volume|boost the (?:audio|sound|voice)|turn (?:it |the sound |the audio )?(?:up|down)|lower the (?:audio|sound|volume))"),
    ("cut", r"\b(?:cut|delete|remove|trim|drop|get rid of)\b"),
]


def _when(text, kind, has_range):
    if re.search(r"\b(?:whole|entire|full) (?:clip|video|thing)|\bthroughout\b|\beverywhere\b|\ball (?:of it|the way)", text):
        return "clip", None
    found = re.search(r"\b(first|last|opening|final)\s+(\d+(?:\.\d+)?|one|two|three|four|five|ten)?\s*(?:sec|second|s\b)", text)
    if found:
        words = dict(one=1, two=2, three=3, four=4, five=5, ten=10)
        amount = found.group(2)
        seconds = float(words.get(amount, amount)) if amount else 3.0
        return ("start" if found.group(1) in ("first", "opening") else "end"), seconds
    if re.search(r"\b(?:here|right now|this moment|this frame|at this point)\b", text) and not has_range:
        return "now", None
    if has_range:
        return "selection", None
    return ("clip" if kind in ("caption", "look", "style", "volume") else "now"), None


def _style_for(kind, text):
    if kind == "mask":
        if "pixel" in text:
            return "pixelate"
        if "background" in text:
            return "dim_background" if re.search(r"dark|dim", text) else "blur_background"
        if re.search(r"hide|black out|cover", text):
            return "hide"
        return "blur"
    if kind == "highlight":
        for word, style in (("glow", "glow"), ("spotlight", "spotlight"), ("focus", "spotlight"),
                            ("arrow", "arrow"), ("point", "arrow"), ("box", "box"), ("square", "box"),
                            ("rectangle", "box")):
            if word in text:
                return style
        return "outline"
    if kind in ("caption", "text"):
        for words, style in ((r"karaoke|word by word|word-by-word|highlight(?:ed)? words", "karaoke"),
                             (r"pixel|minecraft|retro|game", "pixel"), (r"boxed|box behind|background box", "boxed"),
                             (r"minimal|small|subtle", "minimal"), (r"clean|simple|plain", "clean"),
                             (r"all caps|block|heavy|gym", "block"), (r"pop|bouncy|bounce|bold|big|beast|viral", "pop")):
            if re.search(words, text):
                return style
        return None
    if kind == "zoom":
        return "punch" if re.search(r"punch|snap|quick|fast|sudden", text) else "smooth"
    if kind == "look":
        if re.search(r"black and white|black & white|gr[ae]yscale|monochrome", text):
            return "mono"
        if re.search(r"mirror|flip", text):
            return "mirror"
        if re.search(r"normal|remove the effect", text):
            return "none"
        return "vivid"
    return None


def _amount(kind, text):
    if kind == "zoom":
        percent = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
        times = re.search(r"(\d+(?:\.\d+)?)\s*(?:x|×|times)\b", text)
        if percent:
            return 1 + float(percent.group(1)) / 100
        if times:
            return float(times.group(1))
        return 1.25 if re.search(r"punch|a lot|big|really", text) else 1.15
    if kind == "volume":
        db = re.search(r"(-?\d+(?:\.\d+)?)\s*db", text)
        down = re.search(r"quiet|lower|down|reduce|softer", text)
        if db:
            return -abs(float(db.group(1))) if down else float(db.group(1))
        return -6 if down else 4
    return None


def _clauses(text):
    parts = re.split(r"\s*(?:,|;|\bthen\b|\band also\b|\band then\b|\.\s)\s*", text)
    out = []
    for part in parts:
        # Split on "and" only when a new action starts, so "black and white" stays whole.
        pieces = re.split(r"\s+\band\b\s+", part)
        acts = lambda text: any(re.search(p, text.lower()) for _, p in _KIND_WORDS)  # noqa: E731
        merged, i = [], 0
        while i < len(pieces):
            piece = pieces[i]
            joined = i + 1 < len(pieces) and not acts(pieces[i + 1]) and acts(piece + " and " + pieces[i + 1])
            if joined and not acts(piece):
                piece, i = piece + " and " + pieces[i + 1], i + 1
            if merged and not acts(piece):
                merged[-1] += " and " + piece
            else:
                merged.append(piece)
            i += 1
        out += [p for p in merged if p.strip()]
    return out


def read_rules(request, has_range=False, has_box=False, find_style=lambda text: None):
    """Return (steps, unread) for plain wording. Unread clauses go to a model, if any."""
    text = " ".join(str(request).split())
    quoted = re.findall(r"[\"“‘']([^\"”’']{1,120})[\"”’']", text)
    steps, unread = [], []
    for clause in _clauses(text):
        low = clause.lower()
        kind = next((k for k, pattern in _KIND_WORDS if re.search(pattern, low)), None)
        if kind == "style" or (kind is None and find_style(low)):
            name = find_style(low)
            if not name:
                unread.append(clause)
                continue
            pace = next((p for p in PACES if p in low), None)
            steps.append(dict(do="style", when="clip", where="frame", style=name, **({"amount": pace} if pace else {})))
            continue
        if kind in ("cut",) and re.search(r"background", low):
            kind = "mask"
        if kind is None:
            unread.append(clause)
            continue
        when, seconds = _when(low, kind, has_range)
        step = dict(do=kind, when=when, where="frame")
        if seconds:
            step["seconds"] = seconds
        if kind in ("mask", "highlight"):
            step["where"] = "faces" if re.search(r"\bfaces?\b", low) else "box"
            if step["where"] == "faces" and when == "now" and not re.search(r"\bhere\b|right now|this moment", low):
                step["when"] = "clip"  # "Blur the faces" means everywhere unless a moment is named.
        if kind == "zoom" and has_box and re.search(r"\b(?:this|that|it|on|the)\b", low):
            step["where"] = "box"
        style = _style_for(kind, low)
        if style:
            step["style"] = style
        amount = _amount(kind, low)
        if amount is not None:
            step["amount"] = amount
        place = re.search(r"\b(top|middle|center|centre|bottom)\b", low)
        if place:
            step["position"] = {"center": "middle", "centre": "middle"}.get(place.group(1), place.group(1))
        colour = next((c for c in COLORS if re.search(rf"\b{c}\b", low)), None)
        if colour:
            step["color"] = colour
        if kind == "text":
            words = re.findall(r"[\"“‘']([^\"”’']{1,120})[\"”’']", clause) or quoted[:1]
            says = re.search(r"\b(?:saying|that says|says|reads|reading)\s+(.+)$", clause, re.I)
            step["text"] = words[0] if words else (says.group(1) if says else "")
        steps.append(step)
    return steps, unread


def _span(when, seconds, view):
    frames, f, sel = view["frames"], view["frame"], view.get("range")
    if when == "clip":
        return 0, frames - 1
    if when in ("start", "end"):
        length = max(1, round((seconds or 3) * FPS))
        return (0, min(frames, length) - 1) if when == "start" else (max(0, frames - length), frames - 1)
    if when == "selection" and sel:
        return sel
    return f, f


CAPTION_LOOKS = {
    "pop": "Pop captions (big bold words, one or two at a time, the spoken word in a highlight colour)",
    "karaoke": "Karaoke captions (one line at a time, each word lights up as it is spoken)",
    "clean": "Clean captions (simple sentences with a soft shadow)",
    "boxed": "Boxed captions (white text on a dark box)",
    "minimal": "Minimal captions (small and subtle)",
    "pixel": "Pixel captions (game-style lettering with a thick outline)",
    "block": "Block captions (heavy all-caps words with a hard outline)",
}
HIGHLIGHT_WORDS = {
    "outline": "Outline {it} in {colour} and keep the outline on it as it moves.",
    "glow": "Add a {colour} glow around {it} and keep it on as it moves.",
    "spotlight": "Spotlight {it}: darken everything else and keep the light on it as it moves.",
    "box": "Draw a {colour} box around {it} and keep it on as it moves.",
    "arrow": "Point a {colour} arrow at {it} and keep it pointing as it moves.",
}
MASK_WORDS = {
    "blur": "Blur {it} and keep it covered as it moves.",
    "pixelate": "Pixelate {it} and keep it covered as it moves.",
    "hide": "Cover {it} with a solid block and keep it covered as it moves.",
    "dim_background": "Darken everything except {it}.",
    "blur_background": "Blur the background behind {it}.",
}
LOOK_WORDS = {
    "mono": "Make it black and white.", "vivid": "Boost colour and contrast a little.",
    "mirror": "Mirror the picture left to right.", "none": "Remove colour effects.",
}
PLACES = {"top": "at the top", "middle": "in the middle", "bottom": "at the bottom"}


def _during(when, seconds):
    """Notes already carry their time. Only say it when it is wider than the selection."""
    if when == "clip":
        return "Whole video: "
    if when in ("start", "end"):
        return f"{'First' if when == 'start' else 'Last'} {seconds or 3:g} s: "
    return ""


def note_text(step, a, b, has_box):
    """The precise note an editor reads. Templates only: no invented words."""
    kind, style = step["do"], step.get("style")
    it = "every face" if step["where"] == "faces" else ("the boxed area" if has_box else "the subject")
    colour = step.get("color") or "yellow"
    if kind == "cut":
        line = "Cut this section." if a < b else "Cut at this moment."
    elif kind == "mute":
        line = "Mute the sound."
    elif kind == "volume":
        amount = step.get("amount", 0)
        line = f"{'Raise' if amount > 0 else 'Lower'} the volume by {abs(amount):g} dB."
    elif kind == "highlight":
        line = HIGHLIGHT_WORDS[style].format(it=it, colour=colour)
    elif kind == "mask":
        line = MASK_WORDS[style].format(it=it)
    elif kind == "caption":
        tint = f", {step['color']} text" if step.get("color") else ""
        line = f"{CAPTION_LOOKS[style]}{tint}, {PLACES[step['position']]} of the frame."
    elif kind == "text":
        line = f"Show the text “{step['text']}” {PLACES[step['position']]} in {style} style."
    elif kind == "zoom":
        target = " on the boxed area" if step["where"] == "box" and has_box else ""
        verb = "Punch in" if style == "punch" else "Ease into a zoom of"
        line = f"{verb} {round((step['amount'] - 1) * 100)}%{target}."
    elif kind == "look":
        line = LOOK_WORDS[style]
    else:
        return ""
    return _during(step["when"], step.get("seconds")) + line


def to_note(step, view, asked=""):
    """Turn a tidy step into a proposed note. Returns (note, tip or None)."""
    kind = step["do"]
    a, b = _span(step["when"], step.get("seconds"), view)
    rect = view.get("rect") if kind in ("highlight", "mask", "zoom") and step["where"] == "box" else None
    text = note_text(step, a, b, bool(rect))
    tip = None
    if kind in ("cut", "mute", "volume") and a == b:
        tip = "Select the part on the timeline so the editor knows where it starts and ends."
    if kind in ("highlight", "mask") and step["where"] == "box" and not rect:
        tip = "Draw a box on the paused video so the editor knows exactly what you mean."
    words = " ".join(str(asked).split())
    pointed = kind in ("highlight", "mask") and step["where"] == "box" and not rect
    if words and (pointed or step.get("note_from_model")):
        text += f"\nAsked: “{words[:300]}”"
    frame = min(b, max(a, view.get("anchor") or view["frame"]))
    return dict(a=int(a), b=int(b), frame=int(frame), rect=list(rect) if rect else None,
                tag=TAGS[kind], text=text), tip


def _rect(value):
    if not (isinstance(value, list) and len(value) == 4
            and all(isinstance(i, (int, float)) and not isinstance(i, bool) and 0 <= i <= 1 for i in value)):
        raise ValueError("Bad selection.")
    x, y, w, h = value
    w, h = min(w, 1 - x), min(h, 1 - y)
    if w < 0.005 or h < 0.005:
        raise ValueError("The box is too small.")
    return [round(x, 5), round(y, 5), round(w, 5), round(h, 5)]


def stamp(frame):
    return f"{frame // 3600:02}:{frame // 60 % 60:02}.{frame % 60:02}"


def facts(clip, items):
    """Everything a model sees about the video: a few short lines. No pictures or sound."""
    lines = [f"Video: {stamp(clip['frames'])} long, {clip.get('aspect', '9:16')}, "
             f"sound: {'yes' if clip.get('audio') else 'no'}.", "Notes:"]
    for number, item in items:
        a, b = item["range"] if item.get("range") else (item["frame"], item["frame"])
        when = stamp(a) + (f" to {stamp(b)}" if b > a else "")
        lines.append(f"{number}. [{when}, {'box' if item.get('rect') else 'no box'}] "
                     + " ".join(str(item["text"]).split())[:400])
    return "\n".join(lines)
