"""Review rounds: one video, its open notes and nothing else.

An editing AI reads one short file. Its reply is a Draft.json in the same folder, which
Cutnote plays without rendering (see draft.py). The studio module owns files and locking.
"""

import io
import json
import logging
import re
from pathlib import Path

from . import agent, draft

SHEET_NOTES = 20
PREVIEW, ERROR = "Draft.json", "Draft.error.txt"


def preferences(studio, clips):
    """Saved style plus notes the person ticked as Remember style. These apply to every video."""
    manual = studio.get(studio.DATA / "style.json", {"text": ""})["text"].strip()
    remembered = list(dict.fromkeys(
        n["text"].strip() for c in clips for n in c["notes"] if n.get("remember") and n["text"].strip()))
    return manual, remembered


def index(studio, clips):
    """What the workspace folder shows: a list of videos, never their notes."""
    lines = ["# Cutnote videos", "", "Notes stay with their own video. Open a video in Cutnote and choose Save round.", ""]
    lines += [f"- {c['title']}: {sum(not n['done'] for n in c['notes'])} open notes" for c in clips]
    return "\n".join(lines) + "\n"


def folder_name(doc, stamp):
    title = re.sub(r"[^\w .-]", "", doc["title"])[:40].strip(" .") or "Video"
    return f"{title} {stamp} {doc['id'][:8]}"


def open_notes(doc):
    """(number, note) pairs. Numbers match the ones on screen, so resolved notes leave gaps."""
    ordered = sorted(doc["notes"], key=lambda n: n["a"])
    return [(i, n) for i, n in enumerate(ordered, 1) if not n["done"]]


def review(studio, doc, manual, remembered, sheet):
    """The whole handoff. Kept short: the AI pays for every line on every turn."""
    width, height = studio.canvas(doc)
    notes = open_notes(doc)
    fps = f"{doc['fps']:g}"
    lines = [
        f"# {doc['title']}: {len(notes)} open notes",
        f"Video: {studio.LIB / doc['id'] / doc['original']}",
        f"{doc['width']}x{doc['height']}, {fps} fps, {studio.tc(doc['frames'])} long, "
        f"{'has sound' if doc['audio'] else 'no sound'}. Canvas {width}x{height}, "
        + ("fit with black bars." if doc["layout"] == "fit" else f"filled, crop position {doc['pan']:g}%."),
        "Times are [HH:]MM:SS.FF at 60 fps on the original, ends included. Boxes are x,y,width,height in % of the canvas from the top left.",
    ]
    if sheet:
        lines.append(f"{sheet} shows the frame for each note, numbered, with its box. Look at it before opening the video.")
    if manual or remembered:
        lines += ["", "## Style", *([manual] if manual else []), *("- " + x.replace("\n", " ") for x in remembered)]
    lines += ["", "## Notes"]
    for number, n in notes:
        span = studio.tc(n["a"]) + ("-" + studio.tc(n["b"]) if n["b"] > n["a"] else "")
        marked = n.get("frame", n["a"])
        where = " box " + ",".join(f"{v * 100:.4g}" for v in n["rect"]) if n["rect"] else ""
        at = f" marked at {studio.tc(marked)}" if marked != n["a"] else ""
        text = n["text"].strip().replace("\n", "\n   ")
        lines.append(f"{number}. {span} [{n['tag']}]{where}{at}{': ' + text if text else ''}")
        for image in n.get("images", []):
            use = "place this image in the video" if image["role"] == "insert" else "reference only"
            lines.append(f"   {use}: " + ("the image file is missing" if image.get("missing") else image["relativePath"]))
    if not notes:
        lines.append("None yet. Use what I ask for in chat.")
    if doc["edits"]:
        lines += ["", "Already applied, don't repeat: "
                  + ", ".join(f"{e['kind']} {studio.tc(e['a'])}-{studio.tc(e['b'])}" for e in doc["edits"])]
    lines += ["", draft.GUIDE]
    if doc.get("draft"):
        lines += ["", "Your new draft replaces the one I kept, so repeat what should stay:", draft.compact(doc["draft"])]
    return "\n".join(lines) + "\n"


def picture(studio, doc, folder):
    """One small picture for all notes, so an AI does not have to extract frames one by one."""
    notes = open_notes(doc)[:SHEET_NOTES]
    try:
        if notes:
            name, data = "Notes.jpg", agent.note_sheet(studio, doc, notes)
        else:
            name, data = "Frames.jpg", agent.sheet(studio, doc).get_data()
        (folder / name).write_bytes(data)
        return name
    except Exception:
        logging.exception("Could not draw the note pictures")
        return None


def write(studio, doc, clips, folder):
    """Save one video's round. Review.json holds the same round for scripts."""
    folder = Path(folder)
    studio.review_images([doc], folder)
    manual, remembered = preferences(studio, clips)
    sheet = picture(studio, doc, folder)
    studio.put(folder / "Review.md", review(studio, doc, manual, remembered, sheet))
    width, height = studio.canvas(doc)
    hidden = ("peaks", "draftSeen", "lastWrite")
    studio.put(folder / "Review.json", dict(
        fps=60, style=manual, preferences=remembered,
        clips=[{**{k: v for k, v in doc.items() if k not in hidden},
                "aspect": doc.get("aspect", "9:16"),
                "output": dict(width=width, height=height, fps=60),
                "path": str(studio.LIB / doc["id"] / doc["original"]),
                "open": {number: n["id"] for number, n in open_notes(doc)}}],
    ))
    return folder / "Review.md"


# Drafts written by an editing AI into a round folder.

def find(studio, doc):
    """The newest Draft.json for this video as (folder, text, key), or None."""
    found = []
    for path in studio.ROUNDS.glob(f"*{doc['id'][:8]}/{PREVIEW}"):
        if path.is_symlink() or not path.is_file():
            continue
        found.append((path.stat().st_mtime, path))
    if not found:
        return None
    path = max(found)[1]
    if path.stat().st_size > 512 * 1024:
        return path.parent, "", draft.key(path.parent.name, "too large")
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    return path.parent, text, draft.key(path.parent.name, text)


def image_finder(studio, doc):
    return lambda name: studio.reference_path(studio.LIB / doc["id"], name)


def load(studio, doc, found):
    """Check a found draft. Problems go beside it, so the AI can fix them without the person."""
    folder, text, key = found
    report = folder / ERROR
    try:
        edits, skipped = draft.read(text, doc["frames"], image_finder(studio, doc))
    except ValueError as exc:
        if not report.is_file() or report.read_text(encoding="utf-8") != str(exc):
            report.write_text(str(exc), encoding="utf-8")
        return dict(key=key, error=str(exc))
    report.unlink(missing_ok=True)
    try:
        ids = json.loads((folder / "Review.json").read_text(encoding="utf-8"))["clips"][0]["open"]
    except (OSError, ValueError, KeyError, IndexError):
        ids = {}
    for item in edits + skipped:
        number = item.pop("note", None)
        if str(number) in ids:
            item.update(note=ids[str(number)], number=number)
    return dict(key=key, edits=edits, skipped=skipped)


def settle(studio, doc, data):
    """Keep the chosen changes of a new draft, or clear the kept ones. Changes doc."""
    if data.get("clear") is True:
        doc["draft"] = []
        return
    found = find(studio, doc)
    if not found or found[2] != data.get("key"):
        raise ValueError("The draft changed. Look at the new version first.")
    result = load(studio, doc, found)
    chosen = data.get("keep")
    if "error" in result or not isinstance(chosen, list):
        raise ValueError(result.get("error") or "Choose which changes to keep.")
    doc["draftSeen"] = found[2]
    if not chosen:
        return
    picked = {i for i in chosen if type(i) is int}
    kept = [e for i, e in enumerate(result["edits"]) if i in picked]
    if draft.left(doc["edits"] + kept, doc["frames"]) < 1:
        raise ValueError("Leave at least one frame.")
    dropped = {e.get("note") for i, e in enumerate(result["edits"]) if i not in picked}
    solved = {e.get("note") for e in kept} - dropped - {s.get("note") for s in result["skipped"]}
    for n in doc["notes"]:
        if n["id"] in solved:
            n["done"] = True
    doc["draft"] = kept


def layer_png(studio, doc, edit):
    picture, x, y = draft.layer(edit, studio.canvas(doc), studio.APP / "ui" / "Manrope.ttf", image_finder(studio, doc))
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue(), (x, y, *picture.size)


def placed(studio, doc, edits):
    """Edits with the exact place of each picture, for the live preview."""
    width, height = studio.canvas(doc)
    out = []
    for e in edits:
        e = dict(e)
        if e["kind"] in draft.LAYERS:
            try:
                x, y, w, h = layer_png(studio, doc, e)[1]
                e["place"] = [x / width, y / height, w / width, h / height]
            except (OSError, ValueError):
                e["missing"] = True
        out.append(e)
    return out


