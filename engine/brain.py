"""Turn typed requests and creator styles into proposed notes to accept or deny.

Cutnote is the note taker for the editor. Plain wording is read by rules. Anything
else goes to the chosen model in one short message, or becomes a prompt to paste into
any AI app when no model is set up. Models only pick fixed options; every note is
written from a template. Nothing changes a clip until apply() runs on accepted steps.
"""

import uuid

from . import actions, models, styles

MAX_ITEMS = 24
MAX_NOTES = 500


def _view(item, frames):
    sel = item.get("range")
    sel = (max(0, int(sel[0])), min(frames - 1, int(sel[1]))) if sel and sel[1] > sel[0] else None
    frame = int(min(frames - 1, max(0, item.get("frame") or (sel[0] if sel else 0))))
    return dict(frames=frames, frame=frame, range=sel, rect=item.get("rect"), anchor=frame)


def _empty(style, pace):
    return dict(steps=[], questions=[], tips=[], handoff=None, waiting=[], style=style, name=None,
                pace=pace, missing=[], skills=[])


def _add_steps(result, numbered, found, frames, from_model=()):
    """Write notes for every step found, one plan step per request."""
    look = None
    for number, item in numbered:
        view, notes = _view(item, frames), []
        for step in found.get(number, []):
            if step["do"] == "style":
                key = styles.find(step["style"]) or (step["style"] if step["style"] in styles.STYLES else None)
                if key and not result["style"]:
                    result["style"] = key
                    result["pace"] = step.get("amount") or result["pace"]
                elif not key:
                    result["questions"].append(f"I don’t know the “{step['style']}” style.")
                continue
            if number in from_model:
                step = dict(step, note_from_model=True)
            note, tip = actions.to_note(step, view, item["text"])
            notes.append(note)
            if tip and tip not in result["tips"]:
                result["tips"].append(tip)
            look = look or (step["style"] if step["do"] == "look" else None)
        if notes:
            asked = " ".join(item["text"].split())
            result["steps"].append(dict(
                id=f"request-{number}", title=f"“{asked[:150]}”" if len(asked) <= 150 else f"“{asked[:149]}…”",
                why="", notes=notes, settings={}))
    return look


def understand(clip, items, model=None, style=None, pace="normal", skip=()):
    """Propose notes for typed requests, a creator style, or both.

    items: dicts with text, range (a, b) or None, frame and rect.
    model: saved model settings, or None to read by rules and hand off the rest.
    """
    frames = clip["frames"]
    numbered = list(enumerate(items[:MAX_ITEMS], 1))
    result = _empty(style, pace)
    found, unread = {}, []
    for number, item in numbered:
        view = _view(item, frames)
        steps, rest = actions.read_rules(item["text"], bool(view["range"]), bool(view["rect"]), styles.find)
        found[number] = [actions.tidy(s) for s in steps]
        if rest:
            unread.append((number, dict(item, text=". ".join(rest))))

    asked = set()
    if unread:
        text = actions.facts(clip, unread)
        if model and model.get("model"):
            try:
                for step in models.ask(model, text, list(styles.STYLES)):
                    number = step.get("note") or unread[0][0]
                    if number in found:
                        found[number].append(step)
                        asked.add(number)
            except actions.Question as question:
                result["questions"].append(str(question))
            except (actions.Unclear, ValueError) as problem:
                result["questions"].append(str(problem))
                result["handoff"] = models.handoff(text, list(styles.STYLES))
        else:
            result["handoff"] = models.handoff(text, list(styles.STYLES))
        if result["handoff"]:
            result["waiting"] = [n for n, _ in unread]

    # Notes keep the person's own words when part of the request needed more than the rules.
    _add_steps(result, numbered, found, frames, asked | {n for n, _ in unread})
    if result["style"]:
        _add_style(result, clip, skip)
    return result


def _add_style(result, clip, skip):
    pace = result["pace"] if result["pace"] in styles.PACE else "normal"
    drafted = styles.plan(result["style"], clip, pace, skip)
    has_look = any(n["tag"] == "Color" for s in result["steps"] for n in s["notes"])
    result["steps"] += [s for s in drafted["steps"] if not (s["id"] == "color" and has_look)]
    result.update(name=drafted["name"], missing=drafted["missing"], skills=drafted["skills"], pace=pace)


def answer(clip, items, reply):
    """Read an answer pasted back from any AI app, for the same requests."""
    steps = actions.read_answer(reply)
    result = understand(clip, items)
    frames = clip["frames"]
    numbered = list(enumerate(items[:MAX_ITEMS], 1))
    found = {}
    for step in steps:
        number = step.get("note") or 1
        if number in result["waiting"] or not result["waiting"]:
            found.setdefault(number, []).append(step)
    extra = _empty(result["style"], result["pace"])
    _add_steps(extra, numbered, found, frames, set(found))
    for step in extra["steps"]:
        step["id"] += "-ai"
    result["steps"] += extra["steps"]
    result["tips"] += [t for t in extra["tips"] if t not in result["tips"]]
    result["questions"] += extra["questions"]
    if extra["style"] and not result["style"]:
        result["style"] = extra["style"]
        _add_style(result, clip, ())
    result.update(handoff=None, waiting=[])
    return result


def _clean_note(note, frames):
    a, b = note.get("a"), note.get("b")
    if type(a) is not int or type(b) is not int or not 0 <= a <= b < frames:
        raise ValueError("Invalid time range.")
    frame = note.get("frame", a)
    if type(frame) is not int or not a <= frame <= b:
        frame = a
    text = note.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 12000:
        raise ValueError("Check note length.")
    tag = note.get("tag") if note.get("tag") in set(actions.TAGS.values()) else "General"
    return dict(id=str(uuid.uuid4()), a=a, b=b, frame=frame, images=[], text=text.strip(),
                rect=actions._rect(note["rect"]) if note.get("rect") else None,
                done=False, tag=tag, remember=False)


def apply(doc, steps):
    """Add the notes of accepted steps to a clip. Returns what was added."""
    added, settings = [], {}
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError("Choose the steps to add.")
        added += [_clean_note(n, doc["frames"]) for n in step.get("notes", [])]
        for key, value in (step.get("settings") or {}).items():
            if key == "aspect" and value in ("9:16", "16:9"):
                settings["aspect"] = value
    if len(doc["notes"]) + len(added) > MAX_NOTES:
        raise ValueError(f"A clip can hold {MAX_NOTES} notes.")
    doc["notes"] = doc["notes"] + added
    doc.update(settings)
    return dict(added=len(added), ids=[n["id"] for n in added], settings=settings)
