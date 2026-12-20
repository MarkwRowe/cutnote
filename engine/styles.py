"""Creator styles as editing formulas, and the notes each one proposes for a clip.

The numbers are editorial starting points, not measurements of any creator's videos.
The planner is plain code, so every model (or no model) gets the same notes. It only
writes notes for the editor: it never edits the video or writes captions or titles.
"""

import re

FPS = 60

# pause:  trim silences longer than this many seconds
# breath: silence left on each side of a trim, in seconds
# hook:   length of the opening beat, in seconds
# zoom:   (strength, shortest gap between zooms in seconds, "punch" or "smooth")
# skills: the short brief a model sees when it has to write or choose something
STYLES = {
    "challenge": dict(
        name="Big challenge", group="Short form", aspect="9:16",
        about="Stakes first, constant escalation and very little dead air.",
        pause=0.30, breath=0.05, hook=2.0, zoom=(1.14, 2.5, "punch"),
        caption=("pop", "middle"), highlight="outline", look="vivid",
        skills=["Say the goal and what is at stake in the first two seconds.",
                "Show a number, a timer or a score whenever it changes.",
                "Cut the moment a point lands. Finish on the result."],
        also=["mrbeast", "mr beast", "beast", "stunt", "giveaway", "competition"],
    ),
    "playthrough": dict(
        name="Playthrough", group="Short form", aspect="9:16",
        about="Follows the action on screen and points at what matters.",
        pause=0.55, breath=0.10, hook=2.0, zoom=(1.18, 4.0, "punch"),
        caption=("pixel", "middle"), highlight="glow", look="none",
        skills=["Open on the goal or the funniest failure.",
                "Highlight the item, enemy or menu the player is talking about.",
                "Skip walking and menus unless something happens."],
        also=["gaming", "gameplay", "lets play", "let's play", "minecraft", "roblox", "gamer"],
    ),
    "vlog": dict(
        name="Vlog", group="Short form", aspect="9:16",
        about="Personal and warm, with room for small natural pauses.",
        pause=0.75, breath=0.16, hook=2.5, zoom=(1.07, 6.0, "smooth"),
        caption=("clean", "bottom"), highlight="spotlight", look="none",
        skills=["Open with where you are and why today is different.",
                "Keep laughs and reactions. Trim travel and repeated lines.",
                "Use text for places and times, not for every sentence."],
        also=["day in my life", "travel", "daily", "lifestyle"],
    ),
    "gym": dict(
        name="Gym", group="Short form", aspect="9:16",
        about="Hard cuts on effort, with clear form and rep callouts.",
        pause=0.35, breath=0.05, hook=1.5, zoom=(1.12, 2.5, "punch"),
        caption=("block", "bottom"), highlight="spotlight", look="vivid",
        skills=["Open on the heaviest or hardest rep.",
                "Put the exercise, weight and reps on screen as short text.",
                "Never cut during a rep. Cut between reps."],
        also=["fitness", "workout", "lifting", "bodybuilding", "training"],
    ),
    "podcast": dict(
        name="Podcast clip", group="Short form", aspect="9:16",
        about="One complete idea with word-by-word captions.",
        pause=0.60, breath=0.14, hook=3.0, zoom=(1.08, 7.0, "smooth"),
        caption=("karaoke", "middle"), highlight="spotlight", look="none",
        skills=["Start on the strongest claim or question, not the greeting.",
                "Keep the whole thought. Never cut a sentence in half.",
                "End on the answer or the punchline."],
        also=["interview", "talking head", "conversation", "podcasts"],
    ),
    "documentary": dict(
        name="Documentary", group="Long form", aspect="16:9",
        about="Measured pacing, slow pushes and restrained text.",
        pause=1.40, breath=0.35, hook=5.0, zoom=(1.06, 9.0, "smooth"),
        caption=("minimal", "bottom"), highlight="spotlight", look="none",
        skills=["Open with an unanswered question or a striking image.",
                "Let important shots breathe. Keep room tone.",
                "Label people, places and dates once, in small text."],
        also=["doc", "documentaries", "history", "essay", "video essay", "cinematic"],
    ),
    "tutorial": dict(
        name="Tutorial", group="Short form", aspect="9:16",
        about="Shows the result first, then one clear step at a time.",
        pause=0.50, breath=0.10, hook=2.0, zoom=(1.22, 4.0, "smooth"),
        caption=("boxed", "bottom"), highlight="box", look="none",
        skills=["Show the finished result before the first step.",
                "Number the steps. Highlight the exact button or part.",
                "Hold each result long enough to copy it."],
        also=["how to", "howto", "guide", "explainer", "educational", "tips"],
    ),
    "story": dict(
        name="Story time", group="Short form", aspect="9:16",
        about="Builds tension with captions and holds back the ending.",
        pause=0.40, breath=0.08, hook=2.0, zoom=(1.10, 3.5, "smooth"),
        caption=("karaoke", "middle"), highlight="spotlight", look="none",
        skills=["Open on the strangest fact in the story.",
                "Raise a new question before answering the last one.",
                "Keep the reveal for the final seconds."],
        also=["storytime", "narration", "reddit", "scary story"],
    ),
    "comedy": dict(
        name="Comedy", group="Short form", aspect="9:16",
        about="Fast setup, then space around the punchline.",
        pause=0.45, breath=0.12, hook=1.5, zoom=(1.25, 3.0, "punch"),
        caption=("pop", "middle"), highlight="outline", look="none",
        skills=["Get to the setup right away.",
                "Punch in on the reaction, not on the joke.",
                "Cut straight after the laugh."],
        also=["funny", "meme", "skit", "sketch"],
    ),
    "review": dict(
        name="Product review", group="Short form", aspect="9:16",
        about="Verdict first, with close views of each detail.",
        pause=0.50, breath=0.10, hook=2.0, zoom=(1.18, 4.0, "smooth"),
        caption=("clean", "bottom"), highlight="box", look="none",
        skills=["Open with the verdict or the biggest surprise.",
                "Zoom in on the part being described.",
                "Put price and key facts on screen once."],
        also=["unboxing", "tech", "haul", "product"],
    ),
}

PACE = {"calm": 1.5, "normal": 1.0, "fast": 0.75}
STEPS = ("brief", "framing", "opening", "pauses", "captions", "zooms", "highlights", "color")
MAX_ZOOMS = 12
MAX_CUTS = 40
MAX_REMOVED = 0.35


def find(text):
    """Match a style by its name or everyday words, preferring the longest match."""
    text = " " + re.sub(r"[^a-z0-9']+", " ", text.lower()) + " "
    best = ("", None)
    for key, style in STYLES.items():
        for word in [key, style["name"].lower(), *style["also"]]:
            if f" {word} " in text and len(word) > len(best[0]):
                best = (word, key)
    return best[1]


def quiet(peaks, frames, least):
    """List silent ranges as inclusive 60 fps frames."""
    found, start = [], None
    for i, level in enumerate([*peaks, 1]):
        if level < 0.14:
            start = i if start is None else start
        elif start is not None:
            a, b = round(start * frames / len(peaks)), round(i * frames / len(peaks)) - 1
            if b - a + 1 >= least * FPS:
                found.append((a, b))
            start = None
    return found


def loud(peaks, frames, gap, blocked):
    """Pick the strongest moments, spaced out and clear of removed footage."""
    chosen = []
    for i in sorted(range(len(peaks)), key=lambda i: (-peaks[i], i)):
        if peaks[i] < 0.8 or len(chosen) >= 30:
            break
        at = min(frames - 1, round(i * frames / len(peaks)))
        if all(abs(at - x) >= gap * FPS for x in chosen) and not any(a <= at <= b for a, b in blocked):
            chosen.append(at)
    return sorted(chosen)


def _seconds(count):
    return f"{count / FPS:.1f}".removesuffix(".0") + " s"


def _stamp(frame):
    return f"{frame // 3600:02}:{frame // 60 % 60:02}.{frame % 60:02}"


def plan(key, clip, pace="normal", skip=()):
    """Propose notes for an editor. Nothing here changes the clip."""
    style, factor = STYLES[key], PACE[pace]
    frames, peaks = clip["frames"], clip["peaks"]
    end = frames - 1
    sound = bool(clip["audio"] and peaks and max(peaks) > 0)
    cuts = [(e["a"], e["b"]) for e in clip["edits"] if e["kind"] == "cut"]
    steps, missing = [], []

    def add(id, title, why, notes=(), **settings):
        if id not in skip:
            steps.append(dict(id=id, title=title, why=why, notes=list(notes), settings=settings))

    def note(a, b, tag, text, frame=None, rect=None):
        return dict(a=a, b=b, frame=a if frame is None else frame, rect=rect, tag=tag, text=text)

    add("brief", f"{style['name']} brief", style["about"],
        [note(0, end, "General", f"Edit in the {style['name']} style: {style['about']}\n- "
              + "\n- ".join(style["skills"]))])

    if clip.get("aspect", "9:16") != style["aspect"]:
        add("framing", f"Frame for {style['aspect']}",
            "Vertical video fills a phone screen." if style["aspect"] == "9:16"
            else "Wide framing suits longer viewing.", aspect=style["aspect"])

    gaps = quiet(peaks, frames, style["pause"] * factor) if sound else []
    breath = round(style["breath"] * factor * FPS)
    trims = []
    if gaps and gaps[0][0] <= 6 and gaps[0][1] < end:
        lead = (0, gaps[0][1] - breath)
        if lead[1] >= 6:
            trims.append(lead)
            add("opening", "Start on the first sound",
                f"Nothing happens for the first {_seconds(lead[1] + 1)}.",
                [note(0, lead[1], "Timing", "Cut this silent opening so the video starts on the first sound.")])
        gaps = gaps[1:]

    room = frames * MAX_REMOVED - sum(b - a + 1 for a, b in trims)
    pauses = []
    for a, b in sorted(gaps, key=lambda g: g[0] - g[1]):
        a, b = a + breath, b - breath
        size = b - a + 1
        taken = any(a <= y and x <= b for x, y in cuts)
        if size >= 4 and size <= room and not taken and len(pauses) < MAX_CUTS:
            pauses.append((a, b))
            room -= size
    if pauses:
        pauses.sort()
        total = sum(b - a + 1 for a, b in pauses)
        listed = ", ".join(f"{_stamp(a)}–{_stamp(b)}" for a, b in pauses)
        add("pauses", f"Trim {len(pauses)} pause{'s' * (len(pauses) != 1)}",
            f"Saves about {_seconds(total)}.",
            [note(pauses[0][0], pauses[-1][1], "Timing",
                  f"Trim these pauses and keep about {style['breath'] * factor:.2f} s of breath "
                  f"around speech: {listed}.")])
    if not sound:
        missing.append("This clip has no sound, so pauses and loud moments could not be found.")

    look, place = style["caption"]
    from .actions import CAPTION_LOOKS
    where = {"top": "at the top", "middle": "in the middle", "bottom": "at the bottom"}[place]
    if sound:
        add("captions", f"{look.title()} captions", f"Placed {where} of the frame.",
            [note(0, end, "Captions", f"Whole video: {CAPTION_LOOKS[look]}, {where} of the frame.")])

    amount, gap, ease = style["zoom"]
    hold = round((0.7 if ease == "punch" else 2.0) * FPS)
    beats = loud(peaks, frames, gap * factor, cuts + trims) if sound else []
    beats = beats[:MAX_ZOOMS]
    if beats:
        verb = "Punch in" if ease == "punch" else "Ease into a zoom of"
        add("zooms", f"Zoom on {len(beats)} strong moment{'s' * (len(beats) != 1)}",
            "The loudest moments, spaced out.",
            [note(at, min(end, at + hold), "Zoom", f"{verb} {round((amount - 1) * 100)}% on this moment.")
             for at in beats])

    marked = [n for n in clip["notes"] if n["rect"] and not n["done"]]
    if marked:
        add("highlights", f"Style your {len(marked)} boxed note{'s' * (len(marked) != 1)}",
            f"Asks for a tracked {style['highlight']} on each box.",
            [note(0, end, "Graphics", f"Whole video: Where a note has a box, use a {style['highlight']} "
                                      "that follows the subject as it moves.")])

    if style["look"] != "none":
        add("color", f"{style['look'].title()} look", "Asks for a little more colour and contrast.",
            [note(0, end, "Color", "Whole video: Boost colour and contrast a little.")])

    return dict(style=key, name=style["name"], pace=pace, steps=steps, missing=missing, skills=style["skills"])
