"""Pages any AI can use in a browser to look at a video and leave notes for the editor.

Cutnote does not call a model here. An AI that can use a web browser (Claude in Chrome,
ChatGPT Atlas and others) opens these pages with its own model. The pages are plain HTML
with short, numbered instructions, still frames at exact times with a labelled grid, and a
form of fixed choices. The AI only picks options; Cutnote writes every note from the same
templates, so a small model and a large one leave the same note for the same choice.
Nothing here edits or renders video.
"""

import html
import io
import re
from urllib.parse import quote

from flask import Response, abort, redirect, request
from PIL import Image, ImageDraw, ImageFont

from . import actions, brain, styles

FPS = actions.FPS
SHEET_TILES = 16
FRAME_WIDTH = 540  # Long side of a still frame. Small enough to keep image tokens low.

COLUMNS, ROWS = "ABC", "123"
REGIONS = {
    f"{c}{r}": [i / 3, j / 3, 1 / 3, 1 / 3] for j, r in enumerate(ROWS) for i, c in enumerate(COLUMNS)
}
REGIONS.update({
    "top": [0, 0, 1, 1 / 3], "middle": [0, 1 / 3, 1, 1 / 3], "bottom": [0, 2 / 3, 1, 1 / 3],
    "left": [0, 0, 1 / 3, 1], "center": [1 / 3, 0, 1 / 3, 1], "right": [2 / 3, 0, 1 / 3, 1],
})
REGION_NAMES = {"top": "Top third", "middle": "Middle band", "bottom": "Bottom third",
                "left": "Left third", "center": "Center column", "right": "Right third"}

CHANGES = [
    ("Note", [("note", "A note in your own words")]),
    ("Timing and sound", [("cut", "Cut this part"), ("mute", "Mute the sound"),
                          ("louder", "Make it louder"), ("quieter", "Make it quieter")]),
    ("Zoom", [("zoom:punch", "Punch in (fast zoom)"), ("zoom:smooth", "Slow push in")]),
    ("Highlight (needs Where)", [(f"highlight:{s}", s.capitalize()) for s in actions.HIGHLIGHTS]),
    ("Hide or blur (needs Where)", [(f"mask:{s}", s.replace("_", " ").capitalize()) for s in actions.MASKS]),
    ("Captions", [(f"caption:{s}", f"{s.capitalize()} captions") for s in actions.CAPTIONS]),
    ("On-screen text (needs Words)", [(f"text:{s}", f"{s.capitalize()} text") for s in actions.CAPTIONS]),
    ("Look", [("look:mono", "Black and white"), ("look:vivid", "More vivid colour"),
              ("look:mirror", "Mirror the picture")]),
]
CHANGE_VALUES = {value for _, options in CHANGES for value, _ in options}

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
<title>{title} · Cutnote</title><style>
body{{font:16px/1.5 system-ui,sans-serif;max-width:860px;margin:0 auto;padding:18px;color:#222;background:#fffaf6}}
h1{{font-size:26px;margin:.2em 0}}h2{{font-size:19px;margin:1.6em 0 .4em}}a{{color:#973e23}}
img{{max-width:100%;height:auto;border-radius:8px;background:#000}}code,.t{{font-family:Consolas,monospace}}
.box{{border:1px solid #e3dcd9;border-radius:12px;padding:12px 14px;background:#fff;margin:10px 0}}
.ok{{background:#e8f6ee;border-color:#9bd3b0}}.err{{background:#fde8e4;border-color:#f0a390}}
label{{display:block;margin:10px 0 4px;font-weight:600}}input,select,textarea{{font:inherit;padding:6px 8px;max-width:100%}}
small{{color:#675b60}}li{{margin:6px 0}}button{{font:inherit;font-weight:700;padding:9px 18px;margin-top:12px}}
.row{{display:flex;flex-wrap:wrap;gap:6px 14px}}
</style></head><body>{body}</body></html>"""


def esc(value):
    return html.escape(str(value), quote=True)


def tc(frame):
    return actions.stamp(int(frame))


def parse_time(value, frames):
    """00:12.30 (minutes, seconds, frames at 60 per second), 1:00:12.30, 12.5 or 12.5s."""
    text = str(value or "").strip().lower().rstrip("s").strip()
    if not text:
        return None
    match = re.fullmatch(r"(?:(\d+):)?(\d{1,2}):(\d{1,2})(?:[.:](\d{1,2}))?", text)
    if match:
        hours, minutes, seconds, rest = match.groups()
        frame = ((int(hours or 0) * 60 + int(minutes)) * 60 + int(seconds)) * FPS + int(rest or 0)
    elif re.fullmatch(r"\d+(\.\d+)?", text):
        frame = round(float(text) * FPS)
    else:
        raise ValueError(f"Write the time like 00:12.30 or 12.5, not “{value}”.")
    if frame >= frames:
        raise ValueError(f"That time is past the end of the video ({tc(frames - 1)}).")
    return frame


def region_name(rect):
    if not rect:
        return ""
    for key, box in REGIONS.items():
        if all(abs(a - b) < 0.01 for a, b in zip(rect, box)):
            return f"where {key}" if len(key) == 2 else f"where {REGION_NAMES[key].lower()}"
    return "custom box"


def _rect_from(form):
    where = form.get("where", "")
    if where in REGIONS:
        return [round(v, 5) for v in REGIONS[where]]
    if where == "custom":
        try:
            x, y, w, h = (float(form.get(k, "")) / 100 for k in ("x", "y", "w", "h"))
        except ValueError:
            raise ValueError("For a custom box, give x, y, width and height as percentages.")
        return actions._rect([x, y, w, h])
    return None


def note_from_form(doc, form):
    """Turn the form's fixed choices into a note. The AI never writes the note itself."""
    frames = doc["frames"]
    change = form.get("change", "")
    if change not in CHANGE_VALUES:
        raise ValueError("Choose what should change.")
    whole = form.get("whole") == "yes"
    a = parse_time(form.get("start"), frames)
    b = parse_time(form.get("end"), frames)
    if whole:
        a, b = 0, frames - 1
    if a is None:
        raise ValueError("Give a start time, like 00:12.30.")
    if b is not None and b < a:
        a, b = b, a
    rect = _rect_from(form)
    own = " ".join(str(form.get("text") or "").split())[:600]
    if change == "note":
        if not own:
            raise ValueError("Write the note in the Your words box.")
        return dict(a=a, b=a if b is None else b, frame=a, rect=rect, tag="General", text=own)
    kind, _, option = change.partition(":")
    step = dict(do=kind, style=option or None, when="clip" if whole else ("selection" if b is not None else "now"),
                where="box" if rect else "frame", position=form.get("position") or None,
                color=form.get("color") or None, text=form.get("words") or None)
    if kind in ("louder", "quieter"):
        amount = abs(float(form.get("amount") or 6))
        step.update(do="volume", amount=amount if kind == "louder" else -amount)
    if kind == "zoom" and form.get("amount"):
        step["amount"] = f"{float(form['amount']):g}%"
    if kind in ("highlight", "mask") and not rect:
        raise ValueError("Choose Where: a grid cell like B2, or a custom box, so the editor knows what you mean.")
    step = actions.tidy(step)
    view = dict(frames=frames, frame=a, range=(a, b) if b is not None and b > a else None, rect=rect, anchor=a)
    note, _ = actions.to_note(step, view)
    if own:
        note["text"] += f"\nWhy: {own}"
    return note


# Pictures.

def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def still(studio, doc, frame, width=FRAME_WIDTH):
    """The frame as it sits in the review canvas, so grid cells match note boxes."""
    source = studio.locate(doc["id"]) / doc["playback"]
    raw = studio.run([studio.FF, "-nostdin", "-v", "error", "-ss", f"{frame / FPS:.4f}", "-i", str(source),
                      "-frames:v", "1", "-vf", "scale=trunc(iw*sar/2)*2:ih,setsar=1",
                      "-f", "image2pipe", "-vcodec", "png", "-"])
    picture = Image.open(io.BytesIO(raw)).convert("RGB")
    wide = doc.get("aspect") == "16:9"
    size = (width, round(width * 9 / 16)) if wide else (round(width * 9 / 16), width)
    scale = (min if doc.get("layout") == "fit" else max)(size[0] / picture.width, size[1] / picture.height)
    picture = picture.resize((max(1, round(picture.width * scale)), max(1, round(picture.height * scale))))
    pan = 50 if doc.get("layout") == "fit" else float(doc.get("pan", 50))
    canvas = Image.new("RGB", size)
    canvas.paste(picture, (round((size[0] - picture.width) * pan / 100), round((size[1] - picture.height) * pan / 100)))
    return canvas


def grid(picture, notes=()):
    draw = ImageDraw.Draw(picture)
    w, h = picture.size
    font = _font(max(12, w // 30))
    for i in (1, 2):
        for line in (((w * i / 3, 0), (w * i / 3, h)), ((0, h * i / 3), (w, h * i / 3))):
            draw.line(line, fill="black", width=3)
            draw.line(line, fill="white", width=1)
    for j, r in enumerate(ROWS):
        for i, c in enumerate(COLUMNS):
            x, y = w * i / 3 + 5, h * j / 3 + 4
            box = draw.textbbox((x, y), c + r, font=font)
            draw.rectangle((box[0] - 3, box[1] - 2, box[2] + 3, box[3] + 2), fill="black")
            draw.text((x, y), c + r, fill="white", font=font)
    for number, rect in notes:
        x0, y0 = rect[0] * w + 3, rect[1] * h + 3
        x1, y1 = x0 + rect[2] * w - 6, y0 + rect[3] * h - 6
        draw.rectangle((x0, y0, x1, y1), outline="black", width=7)
        draw.rectangle((x0, y0, x1, y1), outline="#ff8a50", width=4)
        label = f"note {number}"
        box = draw.textbbox((x0 + 8, y1 - font.size - 10), label, font=font)
        draw.rectangle((box[0] - 4, box[1] - 3, box[2] + 4, box[3] + 3), fill="#ff8a50")
        draw.text((x0 + 8, y1 - font.size - 10), label, fill="black", font=font)
    return picture


def jpeg(picture):
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=78)
    return Response(out.getvalue(), mimetype="image/jpeg")


def sheet_times(doc):
    frames = doc["frames"]
    count = min(SHEET_TILES, max(1, frames // FPS))
    return [min(frames - 1, round((k + 0.5) * frames / count)) for k in range(count)]


def sheet(studio, doc):
    """Frames from start to end in one small picture, each labelled with its time."""
    folder = studio.locate(doc["id"])
    key = f"{doc.get('aspect', '9:16')}-{doc.get('layout', 'fill')}-{doc.get('pan', 50)}"
    cached = folder / f"agent-sheet-{re.sub(r'[^0-9a-z.-]', '_', key)}.jpg"
    if cached.is_file():
        return Response(cached.read_bytes(), mimetype="image/jpeg")
    times = sheet_times(doc)
    wide = doc.get("aspect") == "16:9"
    tiles = [still(studio, doc, f, 240 if wide else 220) for f in times]
    cols = min(4, len(tiles))
    tw, th = tiles[0].size
    board = Image.new("RGB", (cols * tw + (cols + 1) * 4, -(-len(tiles) // cols) * (th + 4) + 4), "#222")
    draw, font = ImageDraw.Draw(board), _font(15)
    for k, (tile, f) in enumerate(zip(tiles, times)):
        x, y = 4 + (k % cols) * (tw + 4), 4 + (k // cols) * (th + 4)
        board.paste(tile, (x, y))
        label = f"{k + 1}  {tc(f)}"
        box = draw.textbbox((x + 6, y + 5), label, font=font)
        draw.rectangle((box[0] - 4, box[1] - 3, box[2] + 4, box[3] + 3), fill="black")
        draw.text((x + 6, y + 5), label, fill="white", font=font)
    for old in folder.glob("agent-sheet-*.jpg"):
        old.unlink(missing_ok=True)
    out = io.BytesIO()
    board.save(out, "JPEG", quality=75)
    cached.write_bytes(out.getvalue())
    return Response(out.getvalue(), mimetype="image/jpeg")


# Pages.

def preferences(studio):
    manual = studio.get(studio.DATA / "style.json", {"text": ""})["text"].strip()
    remembered = list(dict.fromkeys(
        n["text"].strip() for c in studio.docs() for n in c["notes"] if n.get("remember") and n["text"].strip()))
    return manual, remembered


def note_line(number, note, link):
    where = region_name(note.get("rect"))
    span = tc(note["a"]) + ("" if note["a"] == note["b"] else "–" + tc(note["b"]))
    text = esc(note["text"]).replace("\n", "<br>")
    done = " · done" if note.get("done") else ""
    return (f'<li><b class="t">{span}</b> · {esc(note["tag"])}{" · " + where if where else ""}{done}<br>'
            f'{text}<br><small><a href="{link}">See this moment</a></small></li>')


def form(doc, token, start="", message=""):
    options = "".join(
        f'<optgroup label="{esc(group)}">' + "".join(f'<option value="{v}">{esc(t)}</option>' for v, t in opts) + "</optgroup>"
        for group, opts in CHANGES)
    cells = "".join(f'<option value="{k}">{k}</option>' for k in REGIONS if len(k) == 2)
    bands = "".join(f'<option value="{k}">{REGION_NAMES[k]}</option>' for k in REGION_NAMES)
    colors = "".join(f"<option>{c}</option>" for c in actions.COLORS)
    return f"""<form class="box" method="post" action="/agent/{doc['id']}/note" id="add">
{message}<input type="hidden" name="token" value="{token}">
<div class="row"><div><label for="start">Start time</label><input id="start" name="start" value="{esc(start)}" placeholder="00:12.30" size="10"></div>
<div><label for="end">End time (for a part)</label><input id="end" name="end" placeholder="optional" size="10"></div>
<div><label><input type="checkbox" name="whole" value="yes"> Whole video</label></div></div>
<label for="change">What should change</label><select id="change" name="change">{options}</select>
<label for="where">Where in the picture (grid on the frames)</label><select id="where" name="where">
<option value="">Nowhere in particular</option><optgroup label="Grid cells">{cells}</optgroup>
<optgroup label="Bands">{bands}</optgroup><option value="custom">Custom box (percent below)</option></select>
<div class="row"><small>Custom box, percent of the frame:</small>
<input name="x" size="3" placeholder="x"><input name="y" size="3" placeholder="y"><input name="w" size="3" placeholder="width"><input name="h" size="3" placeholder="height"></div>
<div class="row"><div><label for="position">Caption or text position</label><select id="position" name="position">
<option value="">Default</option><option>top</option><option>middle</option><option>bottom</option></select></div>
<div><label for="color">Colour</label><select id="color" name="color"><option value="">Default</option>{colors}</select></div>
<div><label for="amount">Amount</label><input id="amount" name="amount" size="4" placeholder="optional"> <small>zoom % or volume dB</small></div></div>
<label for="words">Words to show (on-screen text only, copied exactly)</label><input id="words" name="words" size="40">
<label for="text">Your words (required for a note in your own words, otherwise a short reason)</label>
<textarea id="text" name="text" rows="2" cols="60"></textarea><br><button type="submit">Add note</button></form>"""


def style_form(doc, token):
    options = "".join(f'<option value="{k}">{esc(s["name"])} ({esc(s["group"])})</option>' for k, s in styles.STYLES.items())
    return f"""<form class="box" method="post" action="/agent/{doc['id']}/style">
<input type="hidden" name="token" value="{token}"><label for="style">Creator style</label>
<select id="style" name="style">{options}</select> <label for="pace">Pace</label>
<select id="pace" name="pace"><option>calm</option><option selected>normal</option><option>fast</option></select>
<br><button type="submit">Show the style notes</button></form>"""


def register(app, access):
    """Add the AI pages to a Cutnote access server (see phone.py)."""
    studio = access.studio

    def clip(id):
        with studio.lock:
            return studio.get(studio.locate(id) / "clip.json")

    def page(title, body, status=200):
        return Response(PAGE.format(title=esc(title), body=body), status=status, mimetype="text/html")

    def ordered(doc):
        return sorted(doc["notes"], key=lambda n: (n["a"], n["b"]))

    @app.get("/start")
    def agent_start():
        token = access.join(str(request.args.get("code") or ""))
        if not token:
            return page("Link expired", "<h1>This link has expired</h1><p>Ask the person to copy a new link "
                        "from Cutnote: AI help, then Turn on the AI page.</p>", 403)
        response = redirect("/agent", 303)
        access.cookie(response, token)
        return response

    @app.get("/agent")
    def agent_home():
        manual, remembered = preferences(studio)
        with studio.lock:
            docs = studio.docs()[::-1]
        clips = "".join(
            f'<li><a href="/agent/{d["id"]}">{esc(d["title"])}</a> · {tc(d["frames"])} long · {d.get("aspect", "9:16")}'
            f' · {len(d["notes"])} notes</li>' for d in docs) or "<li>No videos yet.</li>"
        examples = [n for d in docs for n in d["notes"]][-10:]
        prefs = ("".join(f"<li>{esc(x)}</li>" for x in ([manual] if manual else []) + remembered)
                 or "<li>None saved yet.</li>")
        sample = "".join(f"<li>{esc(n['tag'])}: {esc(n['text'].splitlines()[0])}</li>" for n in examples) or "<li>None yet.</li>"
        return page("AI notes", f"""<h1>Cutnote notes for AI helpers</h1>
<p>You are helping a video creator. Cutnote keeps their notes for the person or AI who edits the video.
You only add notes. You cannot edit the video, and you don’t need to.</p>
<h2>How to help</h2><ol>
<li>Open the video the person named below.</li>
<li>Read their editing preferences and earlier notes. Follow them.</li>
<li>Look at the frame sheet to see the whole video, then open single moments to look closer.</li>
<li>Add one note for each change with the form. Pick the closest choices; Cutnote writes the note.</li>
<li>Stop when you have added what the person asked for, then tell them how many notes you added.</li></ol>
<p><small>Times look like <span class="t">00:12.30</span>: minutes, seconds, then frames at 60 per second.
Plain seconds like 12.5 also work. To save effort, look at the frame sheet first and open only the moments you need.</small></p>
<h2>Videos</h2><ul>{clips}</ul>
<h2>This creator’s editing preferences</h2><ul>{prefs}</ul>
<h2>How this creator usually asks for changes</h2><ul>{sample}</ul>""")

    @app.get("/agent/<id>")
    def agent_video(id):
        doc = clip(id)
        token = access.form_token()
        notes = ordered(doc)
        listed = "".join(note_line(k, n, f"/agent/{id}/at/{n['a']}") for k, n in enumerate(notes, 1)) or "<li>No notes yet.</li>"
        moments = ", ".join(f'<a href="/agent/{id}/at/{f}">{k}: {tc(f)}</a>' for k, f in enumerate(sheet_times(doc), 1))
        added = request.args.get("added")
        message = f'<p class="box ok">Added: {esc(added)}</p>' if added else ""
        return page(doc["title"], f"""<p><a href="/agent">All videos</a> · <a href="/agent/{id}.txt">Plain text version</a></p>
<h1>{esc(doc['title'])}</h1>{message}
<p>{tc(doc['frames'])} long · {doc.get('aspect', '9:16')} · sound: {'yes' if doc.get('audio') else 'no'} · {len(notes)} notes</p>
<h2>1. See the whole video</h2>
<img src="/agent/{id}/sheet.jpg" alt="Frame sheet: {len(sheet_times(doc))} frames from start to end, numbered and labelled with their times">
<p>Open a frame up close: {moments}</p>
<h2>2. Notes so far</h2><ol>{listed}</ol>
<h2>3. Add a note</h2><p><small>Open a moment first to see the grid (cells A1 to C3: columns A, B, C from the left, rows 1, 2, 3 from the top).</small></p>
{form(doc, token)}
<h2>Or plan a creator style</h2><p><small>Cutnote proposes notes for a style like Big challenge or Vlog. You choose which to add.</small></p>
{style_form(doc, token)}""")

    @app.get("/agent/<id>.txt")
    def agent_text(id):
        doc = clip(id)
        manual, remembered = preferences(studio)
        lines = [f"Cutnote notes for “{doc['title']}”", f"Length {tc(doc['frames'])}, {doc.get('aspect', '9:16')}, "
                 f"sound: {'yes' if doc.get('audio') else 'no'}. Times are MM:SS.FF at 60 frames per second.",
                 "", "Editing preferences:"] + [f"- {x}" for x in ([manual] if manual else []) + remembered or ["- none"]]
        lines += ["", "Notes:"] + [f"{k}. [{tc(n['a'])}{'' if n['a'] == n['b'] else '–' + tc(n['b'])}] {n['tag']}"
                                   f"{', ' + region_name(n.get('rect')) if n.get('rect') else ''}: {' / '.join(n['text'].splitlines())}"
                                   for k, n in enumerate(ordered(doc), 1)]
        lines += ["", f"See a moment: /agent/{id}/at/<frame number>. Add notes with the form on /agent/{id}."]
        return Response("\n".join(lines), mimetype="text/plain")

    @app.get("/agent/<id>/at/<int:frame>")
    def agent_moment(id, frame):
        doc = clip(id)
        frame = max(0, min(doc["frames"] - 1, frame))
        here = [(k, n) for k, n in enumerate(ordered(doc), 1) if n["a"] <= frame <= n["b"]]
        steps = [("−5 s", -5 * FPS), ("−1 s", -FPS), ("−1 frame", -1), ("+1 frame", 1), ("+1 s", FPS), ("+5 s", 5 * FPS)]
        nav = " · ".join(f'<a href="/agent/{id}/at/{max(0, min(doc["frames"] - 1, frame + d))}">{t}</a>' for t, d in steps)
        listed = "".join(note_line(k, n, f"/agent/{id}/at/{n['a']}") for k, n in here) or "<li>None at this moment.</li>"
        return page(f"{doc['title']} at {tc(frame)}", f"""<p><a href="/agent/{id}">Back to the video</a></p>
<h1>{esc(doc['title'])} at <span class="t">{tc(frame)}</span></h1>
<img src="/agent/{id}/frame/{frame}.jpg" alt="Frame at {tc(frame)} with a 3 by 3 grid: columns A, B, C from the left, rows 1, 2, 3 from the top. Existing note boxes are outlined in orange.">
<p>Move: {nav}</p><h2>Notes at this moment</h2><ol>{listed}</ol>
<h2>Add a note here</h2>{form(doc, access.form_token(), tc(frame))}""")

    @app.get("/agent/<id>/frame/<int:frame>.jpg")
    def agent_frame_image(id, frame):
        doc = clip(id)
        frame = max(0, min(doc["frames"] - 1, frame))
        boxes = [(k, n["rect"]) for k, n in enumerate(ordered(doc), 1) if n.get("rect") and n["a"] <= frame <= n["b"]]
        return jpeg(grid(still(studio, doc, frame), boxes))

    @app.get("/agent/<id>/sheet.jpg")
    def agent_sheet_image(id):
        return sheet(studio, clip(id))

    @app.post("/agent/<id>/note")
    def agent_add(id):
        doc = clip(id)
        try:
            note = note_from_form(doc, request.form)
        except ValueError as problem:
            message = f'<p class="box err">{esc(problem)} Nothing was added. Fix it and press Add note again.</p>'
            return page("Check the note", f'<p><a href="/agent/{id}">Back to the video</a></p><h1>Check the note</h1>'
                        + form(doc, access.form_token(), request.form.get("start", ""), message), 400)
        access.add_notes(id, [dict(notes=[note])])
        first = note["text"].splitlines()[0]
        summary = tc(note["a"]) + " " + (first if len(first) <= 90 else first[:90].rsplit(" ", 1)[0] + "…")
        return redirect(f"/agent/{id}?added={quote(summary)}#add", 303)

    @app.post("/agent/<id>/style")
    def agent_style(id):
        doc = clip(id)
        key = request.form.get("style")
        if key not in styles.STYLES:
            abort(400)
        pace = request.form.get("pace") if request.form.get("pace") in styles.PACE else "normal"
        plan = brain.understand(doc, [], None, key, pace)
        rows = "".join(
            f'<div class="box"><label><input type="checkbox" name="step" value="{esc(s["id"])}" checked> {esc(s["title"])}</label>'
            f'<small>{esc(s.get("why") or "")}</small><ul>'
            + "".join(f'<li><span class="t">{tc(n["a"])}{"" if n["a"] == n["b"] else "–" + tc(n["b"])}</span> '
                      f'{esc(n["text"]).replace(chr(10), "<br>")}</li>' for n in s["notes"]) + "</ul></div>"
            for s in plan["steps"])
        missing = "".join(f"<p><small>{esc(m)}</small></p>" for m in plan.get("missing", []))
        return page(f"{plan['name']} notes", f"""<p><a href="/agent/{id}">Back to the video</a></p>
<h1>{esc(plan['name'])} notes for {esc(doc['title'])}</h1>
<p>Untick anything the person would not want, then add the rest.</p>{missing}
<form method="post" action="/agent/{id}/accept"><input type="hidden" name="token" value="{access.form_token()}">
<input type="hidden" name="style" value="{esc(key)}"><input type="hidden" name="pace" value="{esc(pace)}">
{rows}<button type="submit">Add these notes</button></form>""")

    @app.post("/agent/<id>/accept")
    def agent_accept(id):
        doc = clip(id)
        key = request.form.get("style")
        if key not in styles.STYLES:
            abort(400)
        pace = request.form.get("pace") if request.form.get("pace") in styles.PACE else "normal"
        chosen = set(request.form.getlist("step"))
        steps = [s for s in brain.understand(doc, [], None, key, pace)["steps"] if s["id"] in chosen]
        if not steps:
            return redirect(f"/agent/{id}", 303)
        result = access.add_notes(id, steps)
        return redirect(f"/agent/{id}?added={quote(str(result['added']) + ' style notes')}#add", 303)

