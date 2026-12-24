"use strict";
// Cutnote on a phone: watch a video, say what to change, and leave notes for the editor.
// Nothing here edits the video.
const $ = (id) => document.getElementById(id);
const FPS = 60;
const esc = (x) =>
  String(x ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);
const icon = (name) => '<svg class="i" aria-hidden="true"><use href="/ui/icons.svg#i-' + name + '"/></svg>';
const tc = (frame) => {
  const s = Math.floor(frame / FPS),
    m = Math.floor(s / 60),
    h = Math.floor(m / 60),
    base = String(m % 60).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0") + "." + String(frame % FPS).padStart(2, "0");
  return h ? h + ":" + base : base;
};
const when = (n) => (n.a === n.b ? tc(n.a) : tc(n.a) + " – " + tc(n.b));
const v = $("v");

let clips = [],
  clip = null,
  start = null,
  end = null,
  rect = null,
  timer = null;

function toast(text) {
  clearTimeout(timer);
  $("toast").textContent = text;
  $("toast").hidden = false;
  timer = setTimeout(() => ($("toast").hidden = true), 3500);
}

async function api(path, data) {
  const opts = { headers: { "X-Cutnote": "phone" }, credentials: "same-origin" };
  if (data !== undefined) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(data);
  }
  const res = await fetch(path, opts);
  let json = {};
  try {
    json = await res.json();
  } catch {}
  if (res.status === 401) join(json.error);
  if (!res.ok) throw Object.assign(Error(json.error || "Something went wrong. Try again."), { status: res.status });
  return json;
}

function show(id) {
  for (const s of ["join", "home", "clip"]) $(s).hidden = s !== id;
  $("back").hidden = id !== "clip";
  $("send").hidden = id !== "clip";
  if (id !== "clip") {
    v.pause();
    $("heading").textContent = "Cutnote";
  }
  window.scrollTo(0, 0);
}

function join(why) {
  if (why) $("joinWhy").textContent = why;
  show("join");
}

// Videos.

async function home() {
  try {
    clips = (await api("/api/library")).clips;
  } catch (e) {
    if (e.status !== 401) toast(e.message);
    return;
  }
  show("home");
  $("clips").innerHTML = clips.length
    ? clips
        .map(
          (c) =>
            '<li><button data-id="' + esc(c.id) + '"><img loading="lazy" alt="" src="/media/' + esc(c.id) +
            '/poster"><span><b>' + esc(c.title) + "</b><small>" + tc(c.frames).replace(/\.\d+$/, "") + " · " +
            c.aspect + '</small></span><span class="count">' + c.notes.length + "</span></button></li>",
        )
        .join("")
    : '<li class="nothing">No videos yet. Add one from this phone, or import one on your computer.</li>';
  $("clips").querySelectorAll("[data-id]").forEach((b) => (b.onclick = () => open(clips.find((c) => c.id === b.dataset.id))));
}

$("file").onchange = () => {
  const file = $("file").files[0];
  $("file").value = "";
  if (!file) return;
  const xhr = new XMLHttpRequest();
  $("upload").hidden = false;
  $("addLabel").hidden = true;
  $("uploadText").textContent = "Sending " + file.name + "…";
  xhr.open("POST", "/api/import?name=" + encodeURIComponent(file.name));
  xhr.setRequestHeader("X-Cutnote", "phone");
  xhr.upload.onprogress = (e) => e.lengthComputable && ($("uploadBar").value = (100 * e.loaded) / e.total);
  const done = (text) => {
    $("upload").hidden = true;
    $("addLabel").hidden = false;
    if (text) toast(text);
  };
  xhr.onerror = () => done("The upload stopped. Check the Wi-Fi and try again.");
  xhr.onload = async () => {
    let json = {};
    try {
      json = JSON.parse(xhr.responseText);
    } catch {}
    if (xhr.status !== 200) return done(json.error || "Couldn’t add that video.");
    $("uploadText").textContent = "Preparing the video on your computer…";
    $("uploadBar").value = 0;
    for (;;) {
      await new Promise((r) => setTimeout(r, 1000));
      try {
        const j = await api("/api/job/" + json.job);
        $("uploadBar").value = j.progress;
        if (j.status === "done") break;
        if (j.status === "failed") return done(j.error || "Couldn’t prepare that video.");
      } catch (e) {
        return done(e.message);
      }
    }
    done("Video added");
    home();
  };
  xhr.send(file);
};

// One video.

function open(c) {
  clip = c;
  start = end = rect = null;
  drawing(false);
  show("clip");
  $("heading").textContent = c.title;
  $("frame").classList.toggle("wide", c.aspect === "16:9");
  v.style.objectFit = c.layout === "fit" ? "contain" : "cover";
  v.style.objectPosition = c.layout === "fit" ? "50% 50%" : (c.pan ?? 50) + "% " + (c.pan ?? 50) + "%";
  // The poster is a cropped thumbnail, so show the real first frame instead; boxes are drawn on it.
  v.src = "/media/" + c.id + "/movie#t=0.001";
  $("text").value = "";
  moment();
  notes();
}

const now = () => Math.max(0, Math.min(clip.frames - 1, Math.floor(v.currentTime * FPS + 0.001)));
const range = () => (start === null ? null : [Math.min(start, end ?? start), Math.max(start, end ?? start)]);

function moment() {
  if (!clip) return;
  const r = range();
  $("at").innerHTML = icon("clock-3") + (r ? (r[0] === r[1] ? tc(r[0]) : tc(r[0]) + " – " + tc(r[1])) : tc(now()));
  $("clearRange").hidden = !r;
  $("markStart").classList.toggle("on", start !== null);
  $("markEnd").classList.toggle("on", end !== null);
  marks();
}
for (const e of ["timeupdate", "seeked", "loadedmetadata"]) v.addEventListener(e, moment);
v.addEventListener("play", () => drawing(false));

$("markStart").onclick = () => {
  start = now();
  if (end !== null && end < start) end = null;
  moment();
};
$("markEnd").onclick = () => {
  end = now();
  if (start === null || start > end) start = end;
  moment();
};
$("clearRange").innerHTML = icon("x");
$("clearRange").onclick = () => {
  start = end = null;
  moment();
};
$("at").onclick = () => {
  const r = range();
  if (r) v.currentTime = r[0] / FPS + 0.0001;
};

// Boxes are measured on the review frame, the same canvas the desktop uses.
function place(el, box) {
  Object.assign(el.style, { left: box[0] * 100 + "%", top: box[1] * 100 + "%", width: box[2] * 100 + "%", height: box[3] * 100 + "%" });
}
function marks() {
  $("box").hidden = !rect;
  if (rect) place($("box"), rect);
  const f = now();
  $("marks").innerHTML = "";
  if (!v.paused || rect) return;
  for (const n of clip.notes.filter((n) => n.rect && n.a <= f && f <= n.b && !n.done)) {
    const el = document.createElement("div");
    el.className = "box";
    place(el, n.rect);
    $("marks").append(el);
  }
}
function drawing(on) {
  $("draw").classList.toggle("on", on);
  $("drawBtn").setAttribute("aria-pressed", on);
  $("drawBtn").textContent = on ? "Done" : rect ? "Box ✓" : "Box";
  if (on) {
    v.pause();
    v.controls = false;
    toast("Drag over the area you mean");
  } else v.controls = true;
}
$("drawBtn").onclick = () => {
  const on = $("draw").classList.contains("on");
  if (!on && rect) {
    rect = null;
    marks();
    $("drawBtn").textContent = "Box";
    return;
  }
  drawing(!on);
};
let from = null;
const point = (e) => {
  const b = $("frame").getBoundingClientRect();
  return [Math.min(1, Math.max(0, (e.clientX - b.left) / b.width)), Math.min(1, Math.max(0, (e.clientY - b.top) / b.height))];
};
$("draw").onpointerdown = (e) => {
  from = point(e);
  $("draw").setPointerCapture(e.pointerId);
};
$("draw").onpointermove = (e) => {
  if (!from) return;
  const p = point(e);
  rect = [Math.min(from[0], p[0]), Math.min(from[1], p[1]), Math.abs(p[0] - from[0]), Math.abs(p[1] - from[1])];
  marks();
};
$("draw").onpointerup = () => {
  from = null;
  if (rect && (rect[2] < 0.03 || rect[3] < 0.03)) rect = null;
  marks();
  if (rect) drawing(false);
};

// Notes.

function notes() {
  const list = clip.notes.slice().sort((x, y) => x.a - y.a);
  $("count").textContent = list.length ? String(list.length) : "";
  $("notes").innerHTML = list.length
    ? list
        .map(
          (n) =>
            '<li class="note' + (n.done ? " done" : "") + '"><div class="chips"><button class="when" data-at="' + n.a + '">' + when(n) +
            '</button><span class="chip">' + esc(n.tag) + "</span>" + (n.rect ? '<span class="chip">Box</span>' : "") + "</div>" +
            (n.mine ? '<button class="remove" data-remove="' + esc(n.id) + '">Remove</button>' : "<span></span>") +
            "<p>" + esc(n.text) + "</p></li>",
        )
        .join("")
    : '<li class="nothing">No notes yet. Pause on a moment and say what should change.</li>';
  $("notes").querySelectorAll("[data-at]").forEach((b) => (b.onclick = () => {
    v.pause();
    v.currentTime = +b.dataset.at / FPS + 0.0001;
    window.scrollTo({ top: 0, behavior: "smooth" });
  }));
  $("notes").querySelectorAll("[data-remove]").forEach((b) => (b.onclick = async () => {
    try {
      updated(await api("/api/remove/" + clip.id + "/" + b.dataset.remove, {}));
      toast("Note removed");
    } catch (e) {
      toast(e.message);
    }
  }));
}

function updated(res) {
  Object.assign(clip, res.clip);
  const i = clips.findIndex((c) => c.id === clip.id);
  if (i >= 0) clips[i] = clip;
  notes();
  marks();
}

function view() {
  return { frame: now(), range: range(), rect };
}

function reset() {
  $("text").value = "";
  start = end = rect = null;
  drawing(false);
  moment();
}

async function plain(text) {
  const r = range() || [now(), now()];
  updated(await api("/api/note/" + clip.id, { a: r[0], b: r[1], rect, text, tag: "General" }));
  reset();
  toast("Saved your note");
}

$("quick").querySelectorAll("button").forEach((b) => (b.onclick = () => {
  $("text").value = b.textContent;
  $("composer").requestSubmit();
}));
$("text").onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    $("composer").requestSubmit();
  }
};
$("composer").onsubmit = async (e) => {
  e.preventDefault();
  const text = $("text").value.trim();
  if (!text) return $("text").focus();
  v.pause();
  $("addNote").disabled = true;
  try {
    const plan = await api("/api/plan/" + clip.id, { text, view: view() });
    if (!plan.steps.length && !plan.questions.length && !plan.handoff) return await plain(text);
    review(plan, { text, view: view() }, "Notes for your editor");
  } catch (err) {
    toast(err.message);
  } finally {
    $("addNote").disabled = false;
  }
};

// Proposed notes, to accept or deny.

function sheet(title, html) {
  $("sheetTitle").textContent = title;
  $("sheetContent").innerHTML = html;
  $("sheet").hidden = false;
}
function closeSheet() {
  $("sheet").hidden = true;
}
$("sheet").onclick = (e) => e.target === $("sheet") && closeSheet();

function review(plan, request, title) {
  const steps = plan.steps || [];
  let html = "";
  for (const q of plan.questions || []) html += '<p class="warn">' + esc(q) + "</p>";
  const phoneTip = (t) =>
    t.startsWith("Draw a box")
      ? "Tap Box and drag over the area so the editor knows exactly what you mean."
      : t.startsWith("Select the part")
        ? "Tap Start and End to mark the part so the editor knows where it starts and ends."
        : t;
  for (const t of plan.tips || []) html += '<p class="warn">' + esc(phoneTip(t)) + "</p>";
  html += steps
    .map(
      (s, i) =>
        '<label class="step"><input type="checkbox" checked data-step="' + i + '"><div><b>' + esc(s.title) + "</b><ul>" +
        s.notes.map((n) => '<li><span class="when">' + when(n) + "</span>" + esc(n.text) + "</li>").join("") +
        "</ul></div></label>",
    )
    .join("");
  if (plan.handoff)
    html +=
      "<details" + (steps.length ? "" : " open") + "><summary>Let Claude, ChatGPT or another AI sort it</summary>" +
      '<p class="subtle">Copy this prompt into your AI app, then paste its answer here. Only your words and times are shared, never the video.</p>' +
      '<textarea id="handoff" rows="3" readonly></textarea><div class="actions"><button id="copy" class="ghost">Copy prompt</button></div>' +
      '<textarea id="reply" rows="3" placeholder="Paste the answer here"></textarea><div class="actions"><button id="read" class="ghost">Read answer</button></div></details>';
  html += '<div class="actions">' + (request.text ? '<button id="mine" class="ghost">Keep my words</button>' : '<button id="deny" class="ghost">Deny</button>') +
    (steps.length ? '<button id="accept" class="primary">Add notes</button>' : "") + "</div>";
  sheet(title, html);
  const chosen = () => [...$("sheetContent").querySelectorAll("[data-step]")].filter((b) => b.checked).map((b) => steps[+b.dataset.step]);
  if ($("deny")) $("deny").onclick = closeSheet;
  if ($("mine"))
    $("mine").onclick = async () => {
      closeSheet();
      try {
        await plain(request.text);
      } catch (e) {
        toast(e.message);
      }
    };
  if ($("accept"))
    $("accept").onclick = async () => {
      const picked = chosen();
      if (!picked.length) return closeSheet();
      try {
        const res = await api("/api/accept/" + clip.id, { steps: picked });
        updated(res);
        closeSheet();
        reset();
        toast(res.added === 1 ? "Added 1 note" : "Added " + res.added + " notes");
      } catch (e) {
        toast(e.message);
      }
    };
  if (plan.handoff) {
    $("handoff").value = plan.handoff;
    $("copy").onclick = () => {
      $("handoff").focus();
      $("handoff").select();
      $("handoff").setSelectionRange(0, plan.handoff.length);
      let ok = false;
      try {
        ok = document.execCommand("copy");
      } catch {}
      $("copy").textContent = ok ? "Copied" : "Select the text above and copy it";
    };
    $("read").onclick = async () => {
      const reply = $("reply").value.trim();
      if (!reply) return $("reply").focus();
      try {
        review(await api("/api/answer/" + clip.id, { ...request, reply }), request, title);
      } catch (e) {
        toast(e.message);
      }
    };
  }
}

$("styleBtn").onclick = async () => {
  try {
    const { styles } = await api("/api/styles");
    const groups = [...new Set(styles.map((s) => s.group))];
    sheet(
      "Creator styles",
      '<p class="subtle">Pick a style. Cutnote proposes notes for your editor from this video’s sound and your boxes. You choose which to keep.</p>' +
        groups
          .map(
            (g) =>
              "<h3>" + esc(g) + '</h3><div class="styles">' +
              styles.filter((s) => s.group === g).map((s) => '<button data-style="' + esc(s.key) + '"><b>' + esc(s.name) + "</b><small>" + esc(s.about) + "</small></button>").join("") +
              "</div>",
          )
          .join(""),
    );
    $("sheetContent").querySelectorAll("[data-style]").forEach((b) => (b.onclick = async () => {
      try {
        const plan = await api("/api/plan/" + clip.id, { style: b.dataset.style });
        review(plan, {}, plan.name || "Style notes");
      } catch (e) {
        toast(e.message);
      }
    }));
  } catch (e) {
    toast(e.message);
  }
};

$("send").onclick = () => {
  sheet(
    "Send to your editor?",
    "<p>Cutnote saves this video’s open notes as a round on your computer, ready for your editor or editing AI.</p>" +
      '<div class="actions"><button id="cancelSend" class="ghost">Not yet</button><button id="confirmSend" class="primary">Send</button></div>',
  );
  $("cancelSend").onclick = closeSheet;
  $("confirmSend").onclick = async () => {
    try {
      await api("/api/round", { confirmed: true, clip: clip.id });
      closeSheet();
      toast("Saved for your editor on your computer");
    } catch (e) {
      toast(e.message);
    }
  };
};

$("back").innerHTML = icon("chevron-left");
$("back").onclick = () => {
  clip = null;
  home();
};
document.querySelectorAll("[data-icon]").forEach((el) => el.insertAdjacentHTML("afterbegin", icon(el.dataset.icon)));
for (const img of document.querySelectorAll(".logo")) {
  if (img.complete && !img.naturalWidth) img.hidden = true;
  else img.addEventListener("error", () => (img.hidden = true));
}
document.addEventListener("visibilitychange", async () => {
  if (document.hidden || $("join").hidden === false) return;
  try {
    const fresh = (await api("/api/library")).clips;
    clips = fresh;
    const same = clip && fresh.find((c) => c.id === clip.id);
    if (same) updated({ clip: same });
  } catch {}
});

(async () => {
  const code = location.hash.slice(1);
  if (code) {
    history.replaceState(null, "", "/");
    try {
      await api("/pair", { code });
    } catch (e) {
      return join(e.message);
    }
  }
  home();
})();
