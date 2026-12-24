"use strict";
const $ = (id) => document.getElementById(id),
  v = $("v"),
  page = document.body.classList;
const icon = (id) =>
  '<svg class="icon" aria-hidden="true"><use href="/ui/icons.svg#i-' +
  id +
  '"/></svg>';
const label = (el, id, txt = "") => ($(el).innerHTML = icon(id) + txt);
const esc = (x) =>
  String(x).replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const clamp = (n, a = 0, b = 1) => Math.max(a, Math.min(b, n)),
  pad = (n) => String(n).padStart(2, "0");
const tc = (f) => {
  const hours = Math.floor(f / 216000);
  return (
    (hours ? pad(hours) + ":" : "") +
    pad(Math.floor(f / 3600) % 60) +
    ":" +
    pad(Math.floor(f / 60) % 60) +
    "." +
    pad(f % 60)
  );
};
const output = () => (c?.aspect === "16:9" ? [1920, 1080] : [1080, 1920]);
const span = (n) => tc(n.a) + (n.a !== n.b ? " – " + tc(n.b) : "");
const on = (id, fn) => ($(id).onclick = fn);
document
  .querySelectorAll("[data-icon]")
  .forEach((el) => el.insertAdjacentHTML("afterbegin", icon(el.dataset.icon)));
let lib,
  c,
  f = 0,
  r = null,
  rect = null,
  anchor = null,
  editing = null,
  active = null,
  filter = "all";
let previousRange = null,
  markIn = null;
let muted = false,
  loop = false,
  busy = false,
  voice = false,
  timer,
  queue = Promise.resolve(),
  saving = 0,
  failed = "",
  undo = [],
  redo = [];
const notes = () => c.notes.slice().sort((x, y) => x.a - y.a);
const draftKey = () => "draft:" + c.id;
const pct = (x) => 100 * x + "%",
  pos = (i) => pct(i / c.frames);
function toast(s) {
  clearTimeout(timer);
  $("notice").hidden = false;
  $("notice").textContent = s;
  timer = setTimeout(() => ($("notice").hidden = true), 4000);
}
function modal(title, html, lock = false) {
  v.pause();
  $("modalTitle").textContent = title;
  $("body").innerHTML = html;
  $("close").disabled = busy = lock;
  if (!$("modal").open) $("modal").showModal();
}
on("close", () => $("modal").close());
$("modal").oncancel = (e) => {
  if (busy) e.preventDefault();
};
function error(e) {
  const s = e.message || String(e);
  if ($("modal").open) modal("Couldn’t complete that", "<p>" + esc(s) + "</p>");
  else toast(s);
}
async function api(path, data) {
  const opts = { headers: { "X-Cutnote": "local" } };
  if (data !== undefined) {
    opts.method = "POST";
    if (data instanceof Blob) opts.body = data;
    else {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(data);
    }
  }
  const res = await fetch("/api/" + path, opts);
  const json = await res.json();
  if (!res.ok)
    throw Object.assign(Error(json.error || "Request failed"), { status: res.status });
  return json;
}
function status() {
  $("status").textContent = failed
    ? "Not saved"
    : saving
      ? "Saving…"
      : "Saved locally";
  $("status").classList.toggle("warn", !!(failed || saving));
  $("status").title = failed || lib.root;
  $("retrySave").hidden = !failed || saving > 0;
}
on("retrySave", async () => {
  if (!c || saving || !failed) return;
  await persist();
  if (!failed) toast("Saved locally");
});
// A write may succeed even when its response never reaches the editor.
const unconfirmed = new Map();
// Note ids each clip had on disk at the last sync, to tell added notes from removed ones.
const synced = new Map();
const remember = (clip) => synced.set(clip.id, new Set(clip.notes.map((n) => n.id)));
// Keeps this window's notes, adds notes made elsewhere (phone, another window)
// and drops notes removed elsewhere.
function merge(clip, latest) {
  const base = synced.get(clip.id) || new Set(),
    mine = new Set(clip.notes.map((n) => n.id)),
    there = new Set(latest.notes.map((n) => n.id));
  clip.notes = clip.notes
    .filter((n) => there.has(n.id) || !base.has(n.id))
    .concat(latest.notes.filter((n) => !mine.has(n.id) && !base.has(n.id)));
  clip.version = latest.version;
  remember(latest);
  if (clip === c) {
    renderNotes();
    display();
  }
}
function persist() {
  const clip = c,
    pack = () =>
      structuredClone({
        look: clip.look || "none",
        notes: clip.notes,
        edits: clip.edits,
        aspect: clip.aspect,
        layout: clip.layout,
        pan: clip.pan,
      });
  let data = pack();
  saving++;
  status();
  queue = queue.then(async () => {
    try {
      for (let attempt = 0; ; attempt++) {
        if (unconfirmed.has(clip.id)) {
          const latest = (await api("library")).clips.find(x => x.id === clip.id);
          if (latest && latest.lastWrite === unconfirmed.get(clip.id) &&
              latest.version === clip.version + 1) clip.version = latest.version;
        }
        const writeId = crypto.randomUUID();
        unconfirmed.set(clip.id, writeId);
        try {
          const result = await api("save/" + clip.id, { ...data, version: clip.version, writeId });
          unconfirmed.delete(clip.id);
          clip.version = result.version;
          synced.set(clip.id, new Set(data.notes.map((n) => n.id)));
          failed = result.warning || "";
          if (failed) error(Error(failed));
          break;
        } catch (e) {
          if (e.status !== 409 || attempt) throw e;
          unconfirmed.delete(clip.id);
          const latest = (await api("library")).clips.find((x) => x.id === clip.id);
          if (!latest) throw e;
          merge(clip, latest);
          data = pack();
        }
      }
    } catch (e) {
      failed = e.message;
      error(e);
    } finally {
      saving--;
      status();
    }
  });
  return queue;
}
async function flush() {
  await queue;
  if (failed) throw Error(failed);
}
window.cutnoteCloseWarning = () => {
  if (saving || busy || voice || attaching) return "Work is still in progress. Closing now may interrupt it.";
  if (failed) return "A save failed. Closing now may discard your changes.";
  if (Object.keys(sessionStorage).some(k => k.startsWith("draft:")))
    return "Your unfinished notes will be discarded.";
  return "";
};
window.onbeforeunload = (e) => {
  if (window.cutnoteCloseWarning()) {
    e.preventDefault();
    e.returnValue = "";
  }
};
function rememberPosition() {
  if (c) sessionStorage.setItem("pos:" + c.id, f);
}
window.addEventListener("pagehide", rememberPosition);
function clips() {
  $("clipCount").textContent = lib.clips.length;
  $("clips").innerHTML = lib.clips
    .map(
      (x) =>
        '<button class="clip ' +
        (c === x ? "on" : "") +
        '"><img alt="" src="/media/' +
        x.id +
        '/poster"><div><strong>' +
        esc(x.title) +
        '</strong><span class="code">' +
        tc(x.frames) +
        " · " +
        x.fps +
        " fps</span></div></button>",
    )
    .join("");
  Array.from($("clips").children).forEach(
    (b, i) => (b.onclick = () => select(lib.clips[i])),
  );
  $("exCount").textContent = lib.exports.length;
}
// Store only small descriptors in drafts. The original bytes stay in the clip library.
let images = [],
  attaching = false;
const hasContent = () =>
  !!($("text").value.trim() || images.length || attaching);
const imageURL = (image) =>
  "/images/" + c.id + "/" + encodeURIComponent(image.file);
const purpose = (image) =>
  image.role === "insert" ? "Use in video" : "Reference";
const isImage = (file) =>
  file.type.startsWith("image/") || /\.(png|jpe?g|webp)$/i.test(file.name);
function imageRow(image, i, editable) {
  const name = esc(image.name);
  const thumb =
    '<button class="thumb" data-image="' +
    i +
    '" title="View ' +
    name +
    '"><img loading="lazy" src="' +
    imageURL(image) +
    '?thumb" alt="' +
    name +
    '"></button>';
  const controls = editable
    ? '<select aria-label="Purpose for ' +
      name +
      '" data-purpose="' +
      i +
      '">' +
      '<option value="reference">Reference</option><option value="insert"' +
      (image.role === "insert" ? " selected" : "") +
      ">Use in video</option></select>" +
      '<button title="Remove ' +
      name +
      '" aria-label="Remove ' +
      name +
      '" data-remove="' +
      i +
      '">' +
      icon("x") +
      "</button>"
    : '<span class="purpose">' + purpose(image) + "</span>";
  return (
    '<div class="imageRow">' +
    thumb +
    '<span class="imageName" title="' +
    name +
    '">' +
    name +
    "</span>" +
    controls +
    "</div>"
  );
}
function showImage(image) {
  modal(
    purpose(image),
    '<img id="fullImage" alt="' +
      esc(image.name) +
      '" src="' +
      imageURL(image) +
      '"><p>' +
      esc(image.name) +
      "</p>",
  );
}
function showAttachments() {
  $("attachments").innerHTML = images
    .map((image, i) => imageRow(image, i, true))
    .join("");
  $("attach").disabled = attaching || images.length >= 8;
  $("imageHint").textContent = attaching
    ? "Attaching…"
    : images.length
      ? images.length + " / 8"
      : "or paste / drop";
  $("imageGuide").hidden = !images.some((x) => x.role === "insert");
}
$("attachments").onclick = (e) => {
  const button = e.target.closest("button");
  if (!button || attaching) return;
  const { image, remove } = button.dataset;
  if (image !== undefined) return showImage(images[image]);
  if (remove !== undefined) {
    images.splice(Number(remove), 1);
    if (!hasContent() && !rect && !r && !editing) anchor = null;
    showAttachments();
    draft();
    selection();
  }
};
$("attachments").onchange = (e) => {
  images[e.target.dataset.purpose].role = e.target.value;
  $("imageGuide").hidden = !images.some((x) => x.role === "insert");
  draft();
  display();
};
function previewIn(box, items) {
  const image = items?.find((x) => x.role === "insert");
  const old = box.querySelector("img");
  if (!image || !v.paused) {
    old?.remove();
    return;
  }
  const src = imageURL(image);
  if (old?.getAttribute("src") === src) return;
  const img = document.createElement("img");
  img.alt = image.name;
  img.src = src;
  box.replaceChildren(img);
}
function pauseForImage() {
  if (!v.paused) {
    v.pause();
    seek(Math.floor(v.currentTime * 60 + 0.001));
  }
}
async function attachImages(files) {
  if (!files.length || $("modal").open) return;
  if (!c) return toast("Choose a video before adding images.");
  if (busy || attaching) return toast("Finish the current action first.");
  if (files.length + images.length > 8)
    return toast("Attach up to eight images per note.");
  if (files.some((file) => file.size > 12 * 1024 * 1024))
    return toast("Choose images up to 12 MB each.");
  pauseForImage();
  if (!rect && !editing && !hasContent()) anchor = r ? clamp(f, r.a, r.b) : f;
  anchor ??= r?.a ?? f;
  attaching = true;
  showAttachments();
  compose();
  try {
    for (const file of files) {
      const image = await api(
        "images/" +
          c.id +
          "?name=" +
          encodeURIComponent(file.name || "Pasted image"),
        file,
      );
      images.push(image);
      draft();
    }
  } catch (e) {
    error(e);
  } finally {
    attaching = false;
    if (!hasContent() && !r && !rect && !editing) anchor = null;
    showAttachments();
    selection();
    draft();
    $("saveNote").scrollIntoView({ block: "nearest" });
  }
}
on("attach", () => {
  pauseForImage();
  $("imageFile").click();
});
$("imageFile").onchange = () => {
  const files = Array.from($("imageFile").files);
  $("imageFile").value = "";
  attachImages(files);
};
window.addEventListener("paste", (event) => {
  if (
    $("modal").open ||
    !c ||
    (event.target !== $("text") &&
      event.target.matches?.("input, textarea, [contenteditable=true]"))
  )
    return;
  const files = Array.from(event.clipboardData?.files || []).filter(isImage);
  if (files.length) {
    event.preventDefault();
    attachImages(files);
  }
});

function draft() {
  if (!c) return;
  if (hasContent() || editing || rect) {
    sessionStorage.setItem(
      draftKey(),
      JSON.stringify({
        images,
        text: $("text").value,
        tag: $("tag").value,
        remember: $("remember").checked,
        anchor,
        r,
        rect,
        editing,
        previousRange,
      }),
    );
  } else sessionStorage.removeItem(draftKey());
}
function clear() {
  images = [];
  showAttachments();
  $("text").value = "";
  $("tag").selectedIndex = 0;
  $("remember").checked = false;
  previousRange = markIn = anchor = rect = r = editing = active = null;
  label("saveNote", "plus", "Add note");
  draft();
  selection();
}
function restore() {
  const d = JSON.parse(sessionStorage.getItem(draftKey()) || "{}");
  images = d.images ?? [];
  showAttachments();
  if (d.text || d.rect || d.editing || images.length) {
    $("text").value = d.text;
    $("tag").value = d.tag;
    $("remember").checked = d.remember;
    anchor = d.anchor;
    r = d.r;
    rect = d.rect;
    editing = d.editing;
    previousRange = d.previousRange ?? null;
    // An uncaptioned box from the old editor could have been clamped to an unrelated range.
    if (!("previousRange" in d) && rect && r && !editing && !d.text.trim()) {
      const last = sessionStorage.getItem("pos:" + c.id);
      if (last !== null) anchor = clamp(Number(last), 0, c.frames - 1);
      previousRange = r.a <= anchor && anchor <= r.b && r.a < r.b ? r : null;
      r = null;
      draft();
    }
    if (editing && !c.notes.some((n) => n.id === editing)) editing = null;
    if (editing) label("saveNote", "check", "Update");
  }
}
async function select(x) {
  if (!lib) return;
  if (voice || busy || attaching)
    return toast("Finish the current action first.");
  if (c) {
    v.pause();
    draft();
    rememberPosition();
    try {
      await flush();
    } catch (e) {
      return error(e);
    }
  }
  page.remove("drawer", "mobileNotes");
  for (const selector of [
    "#right",
    ".viewerbar",
    ".transport",
    "footer",
    "#batch",
    "#export",
    ".block",
  ])
    document.querySelector(selector).inert = !x;
  if (!x) {
    $("title").textContent = "New review";
    $("blank").hidden = false;
    $("screen").hidden = true;
    $("notes").innerHTML =
      '<div class="intro"><strong>Mark a moment</strong>Pause and draw a box, or drag across the timeline.<strong>Leave a note</strong>Type a change and press Ctrl + Enter to save it.<strong>Save a round</strong>Get a short prompt for your editor. Its draft plays here before anything is rendered.</div>';
    clips();
    status();
    $("draft").hidden = true;
    return;
  }
  c = x;
  c.aspect ??= "9:16";
  remember(c);
  $("cursor").classList.toggle("long", c.frames >= 216000);
  undo = [];
  redo = [];
  filter = "all";
  previousRange = markIn = r = rect = editing = anchor = active = null;
  $("blank").hidden = true;
  $("screen").hidden = false;
  sessionStorage.setItem("clip", c.id);
  $("title").textContent = c.title;
  $("duration").textContent = tc(c.frames);
  $("text").value = "";
  $("tag").selectedIndex = 0;
  $("remember").checked = false;
  label("saveNote", "plus", "Add note");
  restore();
  $("zoom").value = 1;
  $("timeline").style.width = "100%";
  $("scroll").scrollLeft = 0;
  f = clamp(
    anchor ?? Number(sessionStorage.getItem("pos:" + c.id) || 0),
    0,
    c.frames - 1,
  );
  const base = "/media/" + c.id + "/";
  v.poster = base + "poster";
  v.onloadedmetadata = () => {
    v.playbackRate = +$("speed").value;
    seek(f);
  };
  v.src = base + "movie";
  $("strip").style.backgroundImage = "url(" + base + "strip)";
  clips();
  layout();
  renderNotes();
  edits();
  selection();
  timeline();
  display();
  status();
  draftEdits.open();
}
function fit() {
  const [width, height] = output();
  const scale = Math.min(
    $("stage").clientWidth / width,
    $("stage").clientHeight / height,
  );
  Object.assign($("screen").style, {
    width: scale * width + "px",
    height: scale * height + "px",
  });
}
new ResizeObserver(fit).observe($("stage"));
$("look").onchange = () => {
  if (!c) return;
  c.look = $("look").value;
  $("look").blur();
  layout();
  persist();
};
function layout() {
  $("look").disabled=false;
  $("look").value=c.look||"none";
  v.style.filter=({mono:"grayscale(1)",vivid:"saturate(1.35) contrast(1.08)"})[c.look]||"none";
  v.style.transform=c.look==="mirror"?"scaleX(-1)":"none";
  v.style.objectFit = c.layout === "fit" ? "contain" : "cover";
  v.style.objectPosition =
    c.layout === "fit" ? "50% 50%" : pct(c.pan / 100) + " " + pct(c.pan / 100);
  fit();
  refreshIdeas();
  $("spec").textContent = c.aspect + "  ·  1080p  ·  60 fps";
  $("safebox").classList.toggle("wide", c.aspect === "16:9");
  label(
    "layout",
    "crop",
    c.aspect + " · " + (c.layout === "fit" ? "Fit" : "Fill"),
  );
}
function showNotes() {
  page.remove("focus", "hideRight", "drawer");
  if (innerWidth <= 650) page.add("mobileNotes");
}
on("libraryBtn", () => {
  page.remove("mobileNotes", "focus");
  page.toggle("drawer");
});
on("notesBtn", () => {
  page.remove("focus");
  page.toggle(innerWidth <= 650 ? "mobileNotes" : "hideRight");
});
on("bigger", () => {
  page.remove("mobileNotes", "drawer");
  page.toggle("focus");
});
on("guides", () => {
  $("safebox").hidden = !$("safebox").hidden;
  $("guides").classList.toggle("on", !$("safebox").hidden);
});
on("draw", () => {
  $("draw").classList.toggle("on", $("screen").classList.toggle("mark"));
  page.remove("mobileNotes");
});
function showRect(el, box) {
  el.hidden = !box;
  if (!box) return;
  const [x, y, w, h] = box;
  Object.assign(el.style, {
    left: pct(x),
    top: pct(y),
    width: pct(w),
    height: pct(h),
  });
}
function selection() {
  $("span").hidden = !r;
  $("range").hidden = !r;
  $("start").classList.toggle("on", markIn !== null);
  $("start").textContent = markIn === null ? "[ In" : "[ " + tc(markIn);
  $("end").title =
    markIn === null ? "Mark out (O)" : "Mark out from " + tc(markIn) + " (O)";
  if (r) {
    Object.assign($("span").style, {
      left: pos(r.a),
      width: pos(r.b - r.a + 1),
    });
    $("range").textContent = tc(r.b - r.a + 1) + " ×";
    $("range").title = span(r) + " · Clear range";
  }
  for (const id of ["cut", "mute"]) $(id).disabled = !r;
  $("area").hidden = !rect;
  showRect($("selection"), rect);
  $("reuseRange").hidden = !(rect && !r && previousRange);
  if (previousRange)
    $("reuseRange").title = "Apply this area to " + span(previousRange);
  $("saveNote").disabled = voice || attaching || !hasContent();
  display();
}
let lastMark = "",
  lastAt = "";
setInterval(() => fetch("/api/alive").catch(() => {}), 60000);
const suggest = noteIdeas.create($("prompts"), ({ text, tag }) => {
  if (!c || !v.paused || voice || attaching) return;
  const field = $("text");
  const value = field.value;
  if (!value.split("\n").includes(text)) {
    const next = value.trim()
      ? value + (value.endsWith("\n") ? "" : "\n") + text
      : text;
    if (next.length > field.maxLength) return toast("This note is full.");
    if (!value.trim() && $("tag").value === "General") $("tag").value = tag;
    field.value = next;
  }
  compose();
  field.setSelectionRange(field.value.length, field.value.length);
  field.scrollTop = field.scrollHeight;
  draft();
});
function refreshIdeas() {
  if (!c || !v.paused || attaching || voice) return suggest(null);
  const a = r?.a ?? anchor ?? f;
  const b = r?.b ?? a;
  // A draft can remain pinned to a different moment while the viewer scrubs.
  const frame = rect || images.length ? clamp(anchor ?? f, a, b) : a;
  suggest({
    id: c.id,
    frames: c.frames,
    aspect: c.aspect,
    layout: c.layout,
    pan: c.pan,
    look: c.look,
    audio: c.audio,
    peaks: c.peaks,
    edits: c.edits,
    a,
    b,
    frame,
    rect,
    image: images.find((x) => x.role === "insert")?.role ?? images[0]?.role,
  });
}
// Earlier timeline edits plus the draft being previewed.
const timelineEdits = () => c.edits.concat(draftEdits.active());
function display() {
  if (!c) return;
  draftEdits.display();
  refreshIdeas();
  if (document.activeElement !== $("cursor")) $("cursor").value = tc(f);
  $("head").style.left = pos(f);
  const at = r ? span(r) : tc(anchor ?? f);
  $("selection").hidden = !rect || (r ? f < r.a || f > r.b : anchor !== f);
  previewIn($("selection"), rect ? images : []);
  if (at !== lastAt) {
    lastAt = at;
    label("at", "clock-3", at);
  }
  const effective = timelineEdits().filter((e) => e.a <= f && f <= e.b);
  const cut = effective.some((e) => e.kind === "cut"),
    silent = effective.some((e) => e.kind === "mute");
  v.muted = muted || silent || cut;
  $("cutlabel").hidden = !cut && !silent;
  if (cut || silent)
    $("cutlabel").textContent = cut ? "Cut from export" : "Muted";
  const marks =
    !rect && v.paused
      ? c.notes.filter(
          (n) => n.rect && n.a <= f && f <= n.b && (!n.done || n.id === active),
        )
      : [];
  const key = JSON.stringify([active, marks]);
  if (key !== lastMark) {
    lastMark = key;
    $("marks").replaceChildren();
    marks.forEach((n) => {
      const el = document.createElement("div");
      el.className = "box";
      showRect(el, n.rect);
      if (active === n.id) previewIn(el, n.images);
      $("marks").append(el);
    });
  }
}
function follow() {
  const sc = $("scroll"),
    x = (f / c.frames) * $("timeline").clientWidth;
  if (x < sc.scrollLeft || x >= sc.scrollLeft + sc.clientWidth)
    sc.scrollLeft = Math.max(0, x - sc.clientWidth * 0.23);
}
function seek(frame, scroll = true) {
  if (!c) return;
  f = clamp(Math.round(frame), 0, c.frames - 1);
  if (v.readyState) v.currentTime = (f + 0.08) / 60;
  display();
  if (scroll) follow();
}
function jump(i) {
  v.pause();
  seek(i);
}
function play() {
  if (!c || voice) return;
  if (!v.paused) return v.pause();
  if (loop && r && (f < r.a || f >= r.b)) seek(r.a);
  else if (f >= c.frames - 1) seek(loop && r ? r.a : 0);
  v.play().catch((e) => {
    if (e.name !== "AbortError") error(e);
  });
}
function tick() {
  if (v.paused || !c) return;
  let next = Math.floor(v.currentTime * 60 + 0.001),
    initial = next;
  const a = loop && r ? r.a : 0,
    b = loop && r ? r.b : c.frames - 1;
  if (loop && (next > b || next < a)) next = a;
  function skip(x) {
    for (const e of timelineEdits()
      .filter((x) => x.kind === "cut")
      .sort((x, y) => x.a - y.a))
      if (e.a <= x && x <= e.b) x = e.b + 1;
    return x;
  }
  next = skip(next);
  if (next > b && loop) next = skip(a);
  if (next > b) {
    v.pause();
    seek(b);
    return;
  }
  if (next !== initial) seek(next);
  else if (f !== next) {
    f = next;
    display();
    follow();
  }
  requestAnimationFrame(tick);
}
v.onplay = () => {
  suggest(null);
  label("play", "pause");
  tick();
};
v.onpause = () => {
  label("play", "play");
  display();
  rememberPosition();
};
v.onended = () => {
  if (loop && (!r || r.b > r.a)) {
    seek(r ? r.a : 0);
    play();
  }
};
v.onerror = () =>
  toast("Could not play this clip. Try importing an H.264 MP4 copy.");
on("play", play);
for (const [id, n] of Object.entries({ back: -60, prev: -1, next: 1, fwd: 60 }))
  on(id, () => jump(f + n));
on("sound", () => {
  muted = !muted;
  label("sound", muted ? "volume-x" : "volume-2");
  display();
});
on("loop", () => {
  loop = !loop;
  $("loop").classList.toggle("on", loop);
});
$("speed").onchange = () => {
  v.playbackRate = +$("speed").value;
  $("speed").blur();
};
$("cursor").onfocus = () => {
  v.pause();
  $("cursor").select();
};
$("cursor").onkeydown = (e) => {
  if (e.key === "Enter") $("cursor").blur();
  if (e.key === "Escape") {
    $("cursor").value = tc(f);
    $("cursor").blur();
  }
};
$("cursor").onblur = () => {
  const s = $("cursor").value.trim(),
    hour = s.match(/^(\d+):([0-5]\d):([0-5]\d)(?:\.([0-5]\d))?$/),
    m = s.match(/^(\d+):([0-5]?\d)(?:[.:]([0-5]?\d))?$/);
  if (hour)
    jump(
      +hour[1] * 216000 +
        +hour[2] * 3600 +
        +hour[3] * 60 +
        Number(hour[4] || 0),
    );
  else if (m) jump(+m[1] * 3600 + +m[2] * 60 + Number(m[3] || 0));
  else if (/^\d+(\.\d+)?$/.test(s)) jump(Number(s) * 60);
  else {
    toast("Enter seconds, MM:SS.FF or HH:MM:SS.FF at 60 fps.");
    display();
  }
};

function timeline() {
  if (!c) return;
  const w = $("timeline").clientWidth;
  const step =
    [
      1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200, 18000,
      36000, 108000, 216000,
    ].find((x) => (x * w) / c.frames >= (c.frames >= 216000 ? 90 : 67)) ||
    216000;
  let html = "";
  for (let i = 0; i < c.frames; i += step) {
    html +=
      '<span style="left:' +
      pos(i) +
      '">' +
      (step < 60 ? tc(i) : tc(i).slice(0, -3)) +
      "</span>";
    for (let k = 0; k < 4; k++)
      html += '<i style="left:' + pos(i + (step * k) / 4) + '"></i>';
  }
  $("ruler").innerHTML = html;
  const canvas = $("wave"),
    ctx = canvas.getContext("2d");
  canvas.width = Math.min(16000, w);
  canvas.height = canvas.clientHeight * 2;
  ctx.fillStyle =
    getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#ffae89";
  for (let x = 0; x < canvas.width; x += 3) {
    const h = Math.max(
      2,
      c.peaks[Math.floor((x / canvas.width) * c.peaks.length)] *
        canvas.height *
        0.9,
    );
    ctx.fillRect(x, (canvas.height - h) / 2, 2, h);
  }
}
new ResizeObserver(timeline).observe($("timeline"));
$("zoom").oninput = () => {
  if (c) {
    const level = Number($("zoom").value);
    const maxZoom = clamp(c.frames / 1800, 12, 240);
    const factor = level * Math.pow(maxZoom / 12, (level - 1) / 11);
    $("timeline").style.width = factor * 100 + "%";
    $("zoom").title = "Timeline zoom · " + factor.toFixed(1) + "×";
    $("scroll").scrollLeft =
      ($("timeline").clientWidth * f) / c.frames - $("scroll").clientWidth / 2;
  }
};
on("plus", () => {
  $("zoom").stepUp();
  $("zoom").oninput();
});
on("minus", () => {
  $("zoom").stepDown();
  $("zoom").oninput();
});
const frameAt = (e) => {
  const t = $("timeline").getBoundingClientRect();
  return clamp(
    Math.floor(((e.clientX - t.left) * c.frames) / t.width),
    0,
    c.frames - 1,
  );
};
function range(a, b) {
  previousRange = markIn = null;
  r = a == null ? null : { a: Math.min(a, b), b: Math.max(a, b) };
  if (r) anchor = rect ? clamp(anchor ?? f, r.a, r.b) : r.a;
  else if (!rect && !editing && !voice && !hasContent()) anchor = null;
  else anchor = rect ? (anchor ?? f) : f;
  selection();
  draft();
}
function deselect() {
  if (!r && markIn === null) return;
  if (r && rect && anchor >= r.a && anchor <= r.b && r.a !== r.b)
    previousRange = r;
  r = markIn = null;
  if (!rect) anchor = editing || voice || hasContent() ? f : null;
  selection();
  draft();
}
on("start", () => {
  v.pause();
  range(f, r && r.b >= f ? r.b : f);
  markIn = f;
  selection();
});
on("end", () => {
  v.pause();
  range(markIn ?? r?.a ?? 0, f);
});
on("range", () => range(null));
on("reuseRange", () => {
  if (previousRange) range(previousRange.a, previousRange.b);
});
let drag, area;
const track = $("timeline"),
  screenEl = $("screen");
track.onpointerdown = (e) => {
  if (!c || e.button !== 0 || e.target.closest(".flag")) return;
  v.pause();
  track.setPointerCapture(e.pointerId);
  drag = {
    x: e.clientX,
    a: e.shiftKey ? (r?.a ?? f) : frameAt(e),
    moved: e.shiftKey,
  };
  track.onpointermove(e);
};
track.onpointermove = (e) => {
  if (!c) return;
  const b = frameAt(e),
    h = $("hovertime");
  h.hidden = !!e.target.closest(".flag");
  h.style.left = "clamp(0px, " + pos(b) + ", 100% - 68px)";
  h.textContent = tc(b);
  if (!drag) return;
  if (Math.abs(e.clientX - drag.x) > 4) drag.moved = true;
  seek(b, false);
  if (drag.moved) range(drag.a, b);
};
track.onpointerleave = () => {
  $("hovertime").hidden = true;
};
track.onpointerup = (e) => {
  if (!drag) return;
  track.onpointermove(e);
  if (!drag.moved) {
    const start = markIn;
    deselect();
    // An explicit In point can still be paired with Out after a seek.
    if (start !== null) {
      markIn = start;
      selection();
    }
  }
  drag = null;
};
track.addEventListener(
  "wheel",
  (e) => {
    if (
      !c ||
      drag ||
      e.ctrlKey ||
      e.metaKey ||
      e.shiftKey ||
      Math.abs(e.deltaX) >= Math.abs(e.deltaY)
    )
      return;
    e.preventDefault();
    jump(f + Math.sign(e.deltaY) * (e.altKey ? 1 : 6));
    deselect();
  },
  { passive: false },
);
track.onlostpointercapture = () => {
  drag = null;
  $("hovertime").hidden = true;
};
function xy(e) {
  const b = screenEl.getBoundingClientRect();
  return [
    clamp((e.clientX - b.left) / b.width),
    clamp((e.clientY - b.top) / b.height),
  ];
}
screenEl.onpointerdown = (e) => {
  if (!c || e.button !== 0) return;
  const [x, y] = xy(e),
    playing = !v.paused;
  v.pause();
  if (playing) seek(Math.floor(v.currentTime * 60 + 0.001));
  area = {
    x,
    y,
    play: playing,
    frame: f,
    prior: r ?? previousRange,
    oldRect: rect,
    oldAnchor: anchor,
    oldRange: r,
    oldPrevious: previousRange,
    oldIn: markIn,
  };
  screenEl.setPointerCapture(e.pointerId);
};
function markFrame(box) {
  const t = area.frame,
    prior = area.prior;
  previousRange =
    prior && prior.a !== prior.b && prior.a <= t && t <= prior.b ? prior : null;
  r = markIn = null;
  anchor = t;
  rect = box;
  selection();
}
screenEl.onpointermove = (e) => {
  if (!area) return;
  const [x, y] = xy(e),
    w = Math.abs(area.x - x),
    h = Math.abs(area.y - y);
  if (w < 0.012 || h < 0.008) return;
  area.moved = true;
  markFrame([Math.min(x, area.x), Math.min(y, area.y), w, h]);
};
screenEl.onpointerup = (e) => {
  if (!area) return;
  if (area.moved || screenEl.classList.contains("mark")) {
    if (!area.moved)
      markFrame([
        clamp(area.x - 0.07, 0, 0.86),
        clamp(area.y - 0.04, 0, 0.92),
        0.14,
        0.08,
      ]);
    screenEl.classList.remove("mark");
    $("draw").classList.remove("on");
    draft();
    compose();
  } else if (!area.play) play();
  area = null;
};
screenEl.onpointercancel = () => {
  if (!area) return;
  rect = area.oldRect;
  anchor = area.oldAnchor;
  r = area.oldRange;
  previousRange = area.oldPrevious;
  markIn = area.oldIn;
  area = null;
  selection();
};
on("area", () => {
  rect = previousRange = null;
  if (!r && !hasContent()) anchor = null;
  selection();
  draft();
});
on("at", () => jump(anchor ?? r?.a ?? f));
function compose() {
  if (!c) return;
  v.pause();
  showNotes();
  anchor ??= r?.a ?? f;
  $("text").focus();
  selection();
}
on("newNote", compose);
$("text").onfocus = () => {
  v.pause();
  anchor ??= r?.a ?? f;
  display();
};
$("text").oninput = () => {
  anchor ??= r?.a ?? f;
  draft();
  selection();
};
$("text").onblur = () => {
  if (!r && !rect && !editing && !hasContent() && !voice) {
    anchor = null;
    display();
  }
};
$("tag").onchange = $("remember").onchange = draft;
on("clear", () => {
  if (
    !voice &&
    !attaching &&
    (!hasContent() || confirm("Discard this draft?"))
  ) {
    clear();
    renderNotes();
  }
});
function prefs() {
  return [
    ...new Set(
      lib.clips.flatMap((x) =>
        x.notes.filter((n) => n.remember && n.text.trim()).map((n) => n.text),
      ),
    ),
  ];
}
function renderNotes() {
  const list = notes();
  $("noteCount").textContent = list.length;
  $("prefCount").textContent = prefs().length + (lib.style.trim() ? 1 : 0);
  document
    .querySelectorAll("[data-filter]")
    .forEach((el) => el.classList.toggle("on", filter === el.dataset.filter));
  $("flags").innerHTML = list
    .map(
      (n, i) =>
        '<button class="flag ' +
        (n.done ? "done" : "") +
        '" style="left:clamp(10px,' +
        pos(n.a) +
        ',100% - 10px)" title="' +
        esc(span(n) + " " + n.text) +
        '">' +
        (i + 1) +
        "</button>",
    )
    .join("");
  Array.from($("flags").children).forEach(
    (b, i) => (b.onclick = () => visit(list[i])),
  );
  const shown = list.filter(
    (n) => filter === "all" || n.done === (filter === "done"),
  );
  const btn = (act, name, t) =>
    '<button title="' +
    t +
    '" data-act="' +
    act +
    '">' +
    icon(name) +
    "</button>";
  $("notes").innerHTML =
    shown
      .map(
        (n) =>
          '<article tabindex="0" class="note ' +
          (n.done ? "done " : "") +
          (active === n.id ? "active" : "") +
          '"><div class="row"><span class="code">' +
          span(n) +
          '</span><span class="grow"></span>' +
          btn(
            "done",
            n.done ? "rotate-ccw" : "circle-check",
            n.done ? "Reopen" : "Resolve",
          ) +
          btn("edit", "pencil", "Edit") +
          btn("delete", "trash-2", "Delete") +
          "</div>" +
          (n.text ? "<p>" + esc(n.text) + "</p>" : "") +
          (n.images ?? [])
            .map((image, i) => imageRow(image, i, false))
            .join("") +
          '<div class="meta">#' +
          (list.indexOf(n) + 1) +
          " · " +
          esc(n.tag) +
          (n.rect ? icon("square-dashed") + "Area" : "") +
          (n.remember ? icon("bookmark") + "Style" : "") +
          "</div></article>",
      )
      .join("") ||
    '<div class="empty">' +
      icon("message-square-text") +
      "<strong>" +
      (list.length ? "No " + filter + " notes" : "Add your first note") +
      "</strong>" +
      (list.length
        ? "Try another filter."
        : "Pause at a frame or drag on the video to mark an area. Type your note below.") +
      "</div>";
  Array.from($("notes").querySelectorAll("article")).forEach((el, i) => {
    const n = shown[i];
    el.onkeydown = (e) => {
      if (e.key === "Enter" && e.target === el) visit(n);
    };
    el.onclick = (e) => {
      const image = e.target.closest("[data-image]")?.dataset.image;
      if (image !== undefined) return showImage(n.images[image]);
      if (attaching) return;
      const act = e.target.closest("button")?.dataset.act;
      if (!act || act === "edit") return visit(n, act === "edit");
      if (voice) return;
      if (act === "delete") {
        if (
          !confirm(
            "Delete this note" +
              (n.remember ? " and its style preference" : "") +
              "?",
          )
        )
          return;
        c.notes.splice(c.notes.indexOf(n), 1);
        if (editing === n.id) clear();
      } else n.done = !n.done;
      renderNotes();
      display();
      persist();
    };
  });
  display();
}
function visit(n, edit = false) {
  if (voice || attaching) return;
  if (
    edit &&
    hasContent() &&
    editing !== n.id &&
    !confirm("Replace your draft?")
  )
    return;
  if (edit && editing === n.id) return compose();
  if (edit || (!hasContent() && !editing)) {
    clear();
    r = n.b > n.a ? { a: n.a, b: n.b } : null;
    if (edit) {
      anchor = n.frame ?? n.a;
      rect = n.rect;
      editing = n.id;
      images = structuredClone(n.images ?? []);
      showAttachments();
      $("text").value = n.text;
      $("tag").value = n.tag;
      $("remember").checked = n.remember;
      label("saveNote", "check", "Update");
      draft();
    }
  }
  active = n.id;
  if (filter !== "all" && n.done !== (filter === "done")) filter = "all";
  jump(n.frame ?? n.a);
  selection();
  renderNotes();
  showNotes();
  $("notes").querySelector(".active")?.scrollIntoView({ block: "nearest" });
  if (edit) compose();
  else page.remove("mobileNotes");
}
document.querySelectorAll("[data-filter]").forEach(
  (btn) =>
    (btn.onclick = () => {
      filter = btn.dataset.filter;
      renderNotes();
    }),
);
on("saveNote", async () => {
  const text = $("text").value.trim();
  if (!c || !hasContent() || voice || attaching) return;
  const a = r?.a ?? anchor ?? f,
    id = editing || crypto.randomUUID(),
    old = c.notes.find((n) => n.id === id);
  const n = {
    id,
    a,
    b: r?.b ?? a,
    frame: rect || images.length ? clamp(anchor ?? f, a, r?.b ?? a) : a,
    images,
    text,
    rect,
    done: old?.done || false,
    tag: $("tag").value,
    remember: $("remember").checked,
  };
  if (old) Object.assign(old, n);
  else c.notes.push(n);
  clear();
  active = id;
  filter = "all";
  renderNotes();
  $("notes").querySelector(".active")?.scrollIntoView({ block: "nearest" });
  await persist();
  if (!failed)
    toast(
      n.remember ? "Note and style preference saved" : "Note saved at " + tc(a),
    );
});
function edits() {
  $("undo").disabled = !undo.length;
  $("redo").disabled = !redo.length;
  $("changes").innerHTML =
    c.edits
      .map(
        (e) =>
          '<div class="row"><button class="editTime">' +
          (e.kind === "cut" ? "Cut " : "Mute ") +
          span(e) +
          '</button><span class="grow"></span><button title="Remove edit">' +
          icon("x") +
          "</button></div>",
      )
      .join("");
  $("changes").closest(".block").hidden = !c.edits.length;
  Array.from($("changes").children).forEach((row, i) => {
    const e = c.edits[i];
    row.firstChild.onclick = () => {
      jump(e.a);
      range(e.a, e.b);
    };
    row.lastChild.onclick = () => change(c.edits.filter((x) => x !== e));
  });
  $("edits").innerHTML = c.edits
    .map(
      (e) =>
        '<div class="editmark ' +
        e.kind +
        '" style="left:' +
        pos(e.a) +
        ";width:" +
        pos(e.b - e.a + 1) +
        '"></div>',
    )
    .join("");
  display();
}
function lengthOf(items, frames = c.frames) {
  let end = 0,
    total = frames;
  for (const e of items
    .filter((e) => e.kind === "cut")
    .sort((a, b) => a.a - b.a)) {
    total -= Math.max(0, e.b + 1 - Math.max(end, e.a));
    end = Math.max(end, e.b + 1);
  }
  return total;
}
function change(next, stack = undo) {
  if (!next) return;
  if (!lengthOf(next)) return toast("Leave at least one frame in the clip.");
  if (next.length > 80) return toast("This clip already has 80 edits.");
  stack.push(c.edits);
  if (arguments.length === 1) redo = [];
  c.edits = next;
  range(null);
  edits();
  persist();
}
// These buttons leave notes. Edits arrive as drafts from an editing AI (see draft.js).
const quick = {
  cut: ["Timing", "Cut this section."],
  mute: ["Audio", "Mute this section."],
};
for (const kind of ["cut", "mute"])
  on(kind, async () => {
    if (!r || !c) return;
    v.pause();
    const [tag, text] = quick[kind],
      id = crypto.randomUUID();
    c.notes.push({ id, a: r.a, b: r.b, frame: r.a, images: [], text, rect: null,
      done: false, tag, remember: false });
    active = id;
    filter = "all";
    range(null);
    renderNotes();
    await persist();
    if (!failed) toast("Note added: " + text);
  });
on("undo", () => change(undo.pop(), redo));
on("redo", () => change(redo.pop(), undo));

function folder(key) {
  api("folder/" + key, {}).catch(error);
}
on("layout", () => {
  if (!c) return;
  const old = { aspect: c.aspect, layout: c.layout, pan: c.pan };
  modal(
    "Video framing",
    '<p>Output format</p><div class="row"><button class="border" id="wide">16:9 · Landscape</button><button class="border" id="tall">9:16 · Portrait</button></div>' +
      '<p>Picture</p><div class="row"><button id="fill" class="border">Fill · crop edges</button><button id="fit" class="border">Fit · black bars</button></div><div id="panBox"><p>Crop position</p><input aria-label="Crop position" type="range" id="pan" value="' +
      c.pan +
      '"></div>' +
      '<p class="subtle" id="outputSize"></p><p id="boxWarning" hidden>Saved boxes keep their position on the canvas. Check them after reframing.</p><button class="primary" id="apply">Apply framing</button>',
  );
  const preview = () => {
    for (const id of ["fit", "fill"])
      $(id).classList.toggle("on", c.layout === id);
    for (const id of ["wide", "tall"])
      $(id).classList.toggle("on", (id === "wide") === (c.aspect === "16:9"));
    const [width, height] = output();
    $("panBox").hidden =
      c.layout === "fit" || c.width * height === c.height * width;
    $("outputSize").textContent =
      c.width +
      " × " +
      c.height +
      " source → " +
      width +
      " × " +
      height +
      " output";
    $("boxWarning").hidden = !(rect || c.notes.some((n) => n.rect));
    layout();
  };
  on("wide", () => {
    c.aspect = "16:9";
    preview();
  });
  on("tall", () => {
    c.aspect = "9:16";
    preview();
  });
  for (const id of ["fit", "fill"])
    on(id, () => {
      c.layout = id;
      preview();
    });
  $("pan").oninput = () => {
    c.pan = +$("pan").value;
    preview();
  };
  preview();
  $("modal").onclose = () => {
    Object.assign(c, old);
    layout();
    $("modal").onclose = null;
  };
  on("apply", () => {
    $("modal").onclose = null;
    $("modal").close();
    persist();
  });
});
on("style", () => {
  modal(
    "Editing style",
    '<p>Write directions to include in every round. Check “Remember style” on individual notes to keep them here, too.</p><textarea class="style" rows="6" maxlength="32000" id="rules" placeholder="For example, ease into zooms and keep captions clear of the subject."></textarea><h3>Remembered notes</h3>' +
      (prefs()
        .map((t) => '<div class="entry">' + esc(t) + "</div>")
        .join("") || '<p class="subtle">No reusable notes yet.</p>') +
      '<div class="row"><button id="openRoot">' +
      icon("folder-open") +
      'Open workspace</button><span class="grow"></span><button class="primary" id="styleSave">Save style</button></div>',
  );
  $("rules").value = lib.style;
  on("openRoot", () => folder("root"));
  on("styleSave", async () => {
    try {
      const text = $("rules").value;
      await api("style", { text });
      lib.style = text;
      $("modal").close();
      if (c) renderNotes();
      toast("Style saved locally");
    } catch (e) {
      error(e);
    }
  });
});
on("batch", async () => {
  try {
    if (!c) return;
    if (attaching) return toast("Wait for the images to finish attaching.");
    if (voice) return toast("Finish dictation first.");
    await flush();
    const d = JSON.parse(sessionStorage.getItem(draftKey()) || "{}");
    if (d.text?.trim() || d.images?.length) return toast("Save or clear your draft note first.");
    const count = c.notes.filter((n) => !n.done).length;
    if (!confirm("Save an unencrypted copy of this video’s notes, path and images to the Rounds folder?")) return;
    label("batch", "files", "Saving…");
    const { path } = await api("round", { clip: c.id, confirmed: true });
    const prompt = "Edit my video from this Cutnote round. Read the file and follow it:\n" + path;
    modal(
      "Review round saved",
      "<p><strong>" + esc(c.title) + "</strong> · " + count + (count === 1 ? " open note" : " open notes") +
        '. Only this video is included.</p><p>Paste this into an editing AI that can read files on this computer. It sends back a draft that plays here, so you can check it before anything is rendered.</p><textarea readonly class="style" rows="4" id="prompt"></textarea><div class="row"><button id="openRound">' +
        icon("folder-open") +
        'Open rounds</button><span class="grow"></span><button class="primary" id="copy">' +
        icon("copy") +
        "Copy prompt</button></div>",
    );
    $("prompt").value = prompt;
    on("openRound", () => folder("rounds"));
    on("copy", async () => {
      try {
        await navigator.clipboard.writeText(prompt);
        label("copy", "check", "Copied");
      } catch {
        $("prompt").select();
        $("copy").textContent = "Press Ctrl+C";
      }
    });
  } catch (e) {
    error(e);
  } finally {
    label("batch", "files", "Save round");
  }
});
async function job(title, route, data = {}) {
  modal(
    title,
    '<progress id="progress" max="100"></progress><p id="msg">Preparing media locally…</p>',
    true,
  );
  const { job } = await api(route, data);
  while (true) {
    await new Promise((r) => setTimeout(r, 450));
    const j = await api("job/" + job);
    if (j.status === "failed") throw Error(j.error);
    if (j.status === "done") {
      busy = false;
      return j.result;
    }
    if (j.progress) {
      $("progress").value = j.progress;
      $("msg").textContent = j.progress + "% complete";
    }
  }
}
function historyList(list, title) {
  modal(
    title,
    (list
      .map(
        (x) =>
          '<div class="entry"><a href="/output/' +
          encodeURIComponent(x) +
          '" download>' +
          esc(x) +
          "</a></div>",
      )
      .join("") || "<p>Finished videos will appear here.</p>") +
      '<div class="row"><button id="openExports" class="border">' +
      icon("folder-open") +
      "Open exports folder</button></div>",
  );
  on("openExports", () => folder("exports"));
}
on("history", () => historyList(lib.exports, "Exports"));
on("export", () => {
  if (!c || voice) return;
  const options=lib.clips.filter(x=>x.id!==c.id && (x.aspect||'9:16')===c.aspect).map(x=>'<option value="'+esc(x.id)+'">'+esc(x.title)+'</option>').join('');
  modal(
    c.aspect === "16:9" ? "Export landscape video" : "Export portrait video",
    "<h3>" +
      esc(c.title) +
      '</h3><p class="green">' +
      output().join(" × ") +
      " · " +
      c.aspect +
      " · 60 fps · H.264 MP4</p><p>" +
      '<span id="exportSummary" aria-live="polite"></span>' +
      ' Framing, effects, cuts and muted ranges will be applied. Notes and guides stay out of the video.</p><p class="subtle">Append a second clip with matching framing to export both in sequence. Your originals stay intact.</p><label>Append clip <select id="append"><option value="">None</option>' + options + '</select></label><br><br><button id="render" class="primary">' +
      icon("download") +
      "Export MP4</button>",
  );
  function updateSummary() {
    const other = lib.clips.find(x => x.id === $("append").value);
    const frames = lengthOf(timelineEdits()) + (other ? lengthOf(other.edits.concat(other.draft || []), other.frames) : 0);
    const edits = timelineEdits().length + (other ? other.edits.length + (other.draft?.length || 0) : 0);
    $("exportSummary").textContent = tc(frames) + (other ? " · 2 clips" : " · 1 clip") +
      " · " + edits + (edits === 1 ? " change." : " changes.");
  }
  $("append").onchange = updateSummary;
  updateSummary();
  on("render", async () => {
    try {
      $("render").disabled = true;
      await flush();
      const name = await job("Exporting at 60 fps", "export/" + c.id, {append:$("append").value});
      lib.exports.unshift(name);
      clips();
      historyList([name], "Export complete");
    } catch (e) {
      error(e);
    }
  });
});
async function ingest(files) {
  if (voice || busy || attaching || !files.length) return;
  try {
    await flush();
    for (const file of files) {
      const x = await job(
        "Importing " + file.name,
        "import?name=" + encodeURIComponent(file.name),
        file,
      );
      lib.clips.push(x);
      await select(x);
    }
    $("modal").close();
    toast("Added to your local library");
  } catch (e) {
    error(e);
  }
}
on("pick", () => $("file").click());
on("add", () => $("file").click());
on("import", () => $("file").click());
$("file").onchange = () => {
  ingest(Array.from($("file").files));
  $("file").value = "";
};
window.ondragover = (e) => {
  if (e.dataTransfer.types.includes("Files")) {
    e.preventDefault();
    if (!$("modal").open) {
      $("drop").textContent = Array.from(e.dataTransfer.items).some((item) =>
        item.type.startsWith("image/"),
      )
        ? "Drop images to attach to this note"
        : "Drop footage to import";
      $("drop").hidden = false;
    }
  }
};
window.ondragleave = (e) => {
  if (!e.relatedTarget) $("drop").hidden = true;
};
window.ondrop = (e) => {
  e.preventDefault();
  $("drop").hidden = true;
  if ($("modal").open) return;
  const files = Array.from(e.dataTransfer.files);
  if (files.some(isImage)) {
    if (!files.every(isImage))
      return toast("Drop images and videos separately.");
    attachImages(files);
  } else ingest(files);
};
let rec;
function voiceUI(state, text) {
  voice = state;
  $("voice").disabled = state && !rec;
  $("voice").classList.toggle("active", state);
  label("voice", state ? "square" : "mic", text);
  $("clear").disabled = state;
  selection();
}
on("voice", async () => {
  if (!c) return;
  if (!lib.voice)
    return modal(
      "Enable local dictation",
      "<p>Stop Cutnote with Ctrl+C in its terminal. In the Cutnote folder run the command for your system, then reopen the page.</p><p>Windows</p><code>py -3 run.py --voice</code><p>macOS or Linux</p><code>python3 run.py --voice</code><p>This installs the speech engine and downloads a 60 MB English model. Your recordings stay on this computer.</p>",
    );
  if (rec?.state === "recording") {
    rec.stop();
    return;
  }
  if (voice) return;
  v.pause();
  anchor ??= r?.a ?? f;
  voiceUI(true, "Allow mic…");
  let stream, clock;
  const stop = () => {
    clearInterval(clock);
    stream?.getTracks().forEach((t) => t.stop());
    rec = null;
  };
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    rec = new MediaRecorder(stream);
    const chunks = [];
    rec.ondataavailable = (e) => {
      if (e.data.size) chunks.push(e.data);
    };
    rec.onstop = async () => {
      const mime = rec.mimeType;
      stop();
      voiceUI(true, "Transcribing…");
      try {
        const { text } = await api("voice", new Blob(chunks, { type: mime }));
        if (text) {
          $("text").value = [$("text").value.trim(), text]
            .filter(Boolean)
            .join(" ");
          draft();
        } else toast("No speech detected. Try again or type your note.");
      } catch (e) {
        error(e);
      } finally {
        voiceUI(false, "Dictate");
        compose();
      }
    };
    rec.start();
    let sec = 0;
    voiceUI(true, "Stop 0:00");
    clock = setInterval(() => {
      sec++;
      if (sec >= 120 && rec.state === "recording") rec.stop();
      else
        label(
          "voice",
          "square",
          "Stop " + Math.floor(sec / 60) + ":" + pad(sec % 60),
        );
    }, 1000);
  } catch (e) {
    stop();
    voiceUI(false, "Dictate");
    toast(
      "Microphone unavailable. Allow microphone access in Chrome or Edge, or type in the note box.",
    );
    compose();
  }
});
on("keys", () =>
  modal(
    "Keyboard shortcuts",
    [
      ["Space", "Play / pause"],
      ["←  →", "Step one frame"],
      ["Shift + ←  →", "Jump one second"],
      ["I / O", "Set range start / end"],
      ["Wheel / Alt + wheel", "Scrub / step by frame"],
      ["L", "Loop range or clip"],
      ["N", "Write a note"],
      ["Ctrl / ⌘ + V", "Paste an image into a note"],
      ["Ctrl + Enter", "Save note"],
      ["M / F", "Toggle sound / focus view"],
      ["Ctrl + Z / Y", "Undo / redo timeline edit"],
      ["Esc", "Deselect range or leave input"],
    ]
      .map(
        ([k, t]) =>
          '<div class="entry row"><span>' +
          t +
          '</span><span class="grow"></span><span class="code green">' +
          k +
          "</span></div>",
      )
      .join("") +
      "<p>Click the timecode to jump. Enter seconds, MM:SS.FF or HH:MM:SS.FF, where FF is a frame from 00 to 59.</p>",
  ),
);
window.addEventListener("keydown", (e) => {
  if (!c || $("modal").open || e.isComposing) return;
  const key = e.key.toLowerCase(),
    ctrl = e.ctrlKey || e.metaKey;
  if ($("composer").contains(e.target) && ctrl && key === "enter") {
    e.preventDefault();
    $("saveNote").click();
    return;
  }
  if (key === "escape" && (r || markIn !== null) && e.target !== $("cursor")) {
    e.preventDefault();
    deselect();
    return;
  }
  if (/INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) {
    if (key === "escape") e.target.blur();
    return;
  }
  if (key === " " && e.target.closest?.("button, a, summary, [role=button]")) return;
  if (ctrl) {
    if (["z", "y"].includes(key)) {
      e.preventDefault();
      $(key === "y" || e.shiftKey ? "redo" : "undo").click();
    }
    return;
  }
  if (e.altKey) return;
  if (key === "escape") {
    page.remove("focus", "drawer", "mobileNotes");
    if (!voice && !hasContent()) clear();
    else toast("Use × in the note panel to discard your draft.");
    return;
  }
  const id = {
    " ": "play",
    arrowleft: e.shiftKey ? "back" : "prev",
    arrowright: e.shiftKey ? "fwd" : "next",
    n: "newNote",
    m: "sound",
    i: "start",
    o: "end",
    l: "loop",
    f: "bigger",
    "?": "keys",
  }[key];
  if (id) {
    e.preventDefault();
    $(id).click();
  }
});
$("newNote").insertAdjacentHTML(
  "afterend",
  '<button id="hideNotes" title="Close notes">' + icon("x") + "</button>",
);
on("hideNotes", () => page.remove("mobileNotes"));
api("library")
  .then((data) => {
    lib = data;
    if (!lib.voice) $("voice").hidden=true;
    if (lib.prefs?.theme) theme(lib.prefs.theme === "dark");
    return select(
      lib.clips.find((x) => x.id === sessionStorage.getItem("clip")) ||
        lib.clips[0],
    );
  })
  .catch(error);

function theme(dark) {
  document.documentElement.classList.toggle("dark", dark);
  $("theme").textContent = dark ? "Light mode" : "Dark mode";
  timeline();
}
$("theme").onclick = () => {
  const dark = !document.documentElement.classList.contains("dark");
  theme(dark);
  api("prefs", { theme: dark ? "dark" : "light" }).catch(error);
};
