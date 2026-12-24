"use strict";
// Plays an editing AI's Draft.json over the original video. Nothing is rendered until export.
// Uses the editor's shared globals from app.js: c, f, v, api, seek, jump, flush, renderNotes…
// Zoom, blur and look match engine/draft.py. Text, images and outlines are the export's own pictures.
const draftEdits = (() => {
  let fresh = null, // A new draft waiting for a decision.
    kept = [],
    chosen = new Set(),
    original = false,
    asking = false,
    layers = new Map();

  const list = () => (fresh?.edits ? fresh.edits : kept);
  const active = () =>
    original ? [] : fresh?.edits ? fresh.edits.filter((_, i) => chosen.has(i)) : kept;
  const at = (e) => e.a <= f && f <= e.b;
  const plural = (n, word) => n + " " + word + (n === 1 ? "" : "s");

  function name(e) {
    if (e.kind === "text") return "Text “" + e.text + "”";
    if (e.kind === "zoom") return "Zoom " + e.amount + "×";
    if (e.kind === "volume") return "Volume " + e.amount + "%";
    if (e.kind === "look") return { mono: "Black and white", vivid: "Vivid color", mirror: "Mirror" }[e.look];
    return { cut: "Cut", mute: "Mute", image: "Image", outline: "Outline", blur: "Blur" }[e.kind];
  }

  const smooth = (t) => ((t = clamp(t)), t * t * (3 - 2 * t));
  function zoomAt(e) {
    const length = e.b - e.a;
    if (e.ease === "push") return 1 + (e.amount - 1) * smooth((f - e.a) / Math.max(1, length));
    const ease = Math.max(1, Math.min({ punch: 8, smooth: 40 }[e.ease], Math.floor(length / 2)));
    return 1 + (e.amount - 1) * smooth((f - e.a) / ease) * smooth((e.b - f) / ease);
  }

  // Layers stay in the page and only change visibility, so playback stays smooth.
  function build() {
    layers.clear();
    $("under").replaceChildren();
    $("over").replaceChildren();
    list().forEach((e, i) => {
      let el;
      if (e.kind === "blur") {
        el = document.createElement("div");
        showRect(el, e.box);
      } else if (e.place) {
        el = document.createElement("img");
        el.alt = "";
        el.src = "/api/layer/" + c.id + "/" + (fresh ? fresh.key : "kept") + "/" + i + ".png?v=" + c.version;
        showRect(el, e.place);
      } else return;
      el.hidden = true;
      $(["blur", "outline"].includes(e.kind) ? "under" : "over").append(el);
      layers.set(e, el);
    });
  }

  function display() {
    if (!c) return;
    const on = active(),
      now = new Set(on.filter(at)),
      radius = ($("screen").clientWidth / output()[0]) * 1080 * 0.022;
    for (const [e, el] of layers) {
      el.hidden = !now.has(e);
      if (e.kind === "blur") el.style.backdropFilter = "blur(" + radius + "px)";
    }
    let zoom = null,
      look = null,
      level = 1;
    for (const e of now) {
      if (e.kind === "zoom") zoom = e;
      if (e.kind === "look") look = e.look;
      if (e.kind === "volume") level *= e.amount / 100;
    }
    v.volume = level;
    const [x, y, w, h] = zoom?.box || [0, 0, 1, 1];
    $("pic").style.transformOrigin = pct(x + w / 2) + " " + pct(y + h / 2);
    $("pic").style.transform = zoom ? "scale(" + zoomAt(zoom) + ")" : "";
    const base = c.look || "none",
      css = { mono: "grayscale(1)", vivid: "saturate(1.35) contrast(1.08)" };
    v.style.filter = [css[base], css[look]].filter(Boolean).join(" ") || "none";
    v.style.transform = (base === "mirror") !== (look === "mirror") ? "scaleX(-1)" : "none";
  }

  function marks() {
    $("draftMarks").innerHTML = active()
      .map((e) => '<div class="draftMark ' + e.kind + '" title="' + esc(name(e) + " " + span(e)) +
        '" style="left:' + pos(e.a) + ";width:" + pos(e.b - e.a + 1) + '"></div>')
      .join("");
  }

  function update() {
    marks();
    window.display();
  }

  function panel() {
    const box = $("draft"),
      items = list();
    $("export").hidden = !!fresh || !kept.length;
    box.hidden = !fresh && !kept.length;
    box.classList.toggle("fresh", !!fresh);
    if (box.hidden) return;
    if (fresh?.error) {
      box.innerHTML =
        '<div class="row"><strong>The AI’s draft has a mistake</strong><span class="grow"></span></div><p>' +
        esc(fresh.error).replace(/\n/g, "<br>") +
        "</p><p>Ask your AI to fix Draft.json. The details are in Draft.error.txt beside it. This updates by itself.</p>";
      return;
    }
    box.innerHTML =
      '<div class="row"><strong>' + (fresh ? "New draft to review" : "Draft kept") +
      '</strong><span class="grow"></span><div class="seg"><button data-view="original">Original</button>' +
      '<button data-view="draft">Draft</button></div></div><p>' +
      plural(items.length, "change") + " · " + tc(lengthOf(c.edits.concat(active()))) + " long · not rendered yet</p>" +
      (fresh ? "<div>" : "<details><summary>Show changes</summary>") + '<div class="draftList">' +
      items
        .map((e, i) =>
          '<div class="draftItem">' +
          (fresh ? '<input type="checkbox" data-i="' + i + '" aria-label="Keep ' + esc(name(e)) + '"' + (chosen.has(i) ? " checked" : "") + ">" : "") +
          '<button data-go="' + i + '"><span class="code">' + tc(e.a) + "</span><span class=\"draftName\">" + esc(name(e)) +
          (e.missing ? " (image missing)" : "") + "</span>" + (e.number ? "<small>Note " + e.number + "</small>" : "") + "</button></div>")
        .join("") +
      (fresh?.skipped || [])
        .map((s) => '<p class="skipped">' + (s.number ? "Note " + s.number + " not done" : "Not done") + (s.why ? ": " + esc(s.why) : "") + "</p>")
        .join("") +
      "</div>" +
      (fresh
        ? '</div><div class="row"><button id="draftSkip">Skip draft</button><span class="grow"></span><button id="draftKeep" class="primary">' +
          icon("check") + "<span></span></button></div>"
        : '<button id="draftClear">Remove draft</button></details>');
    const refresh = () => {
      box.querySelectorAll("[data-view]").forEach((b) => {
        const on = (b.dataset.view === "original") === original;
        b.classList.toggle("on", on);
        b.setAttribute("aria-pressed", on);
      });
      if (fresh) {
        $("draftKeep").lastChild.textContent = "Keep " + plural(chosen.size, "change");
        $("draftKeep").disabled = !chosen.size || !lengthOf(c.edits.concat(fresh.edits.filter((_, i) => chosen.has(i))));
      }
      update();
    };
    box.querySelectorAll("[data-view]").forEach((b) => (b.onclick = () => {
      original = b.dataset.view === "original";
      refresh();
    }));
    box.querySelectorAll("[data-i]").forEach((b) => (b.onchange = () => {
      chosen[b.checked ? "add" : "delete"](+b.dataset.i);
      refresh();
    }));
    box.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => {
      const e = items[b.dataset.go];
      // Land where the change is fully visible. A cut starts just before it.
      jump(e.kind === "cut" ? e.a - 60 : Math.min(e.b, e.a + (e.ease === "push" ? e.b - e.a : 10)));
    }));
    if (fresh) {
      on("draftSkip", () => settle({ keep: [] }, "Draft skipped"));
      on("draftKeep", () => settle({ keep: [...chosen] }, "Draft kept. Export when you’re ready."));
    } else
      on("draftClear", () => {
        if (confirm("Remove the kept draft? Your notes stay.")) settle({ clear: true }, "Draft removed");
      });
    refresh();
  }

  async function settle(body, done) {
    const clip = c;
    try {
      await flush();
      const { clip: next } = await api("draft/" + clip.id, { key: fresh?.key, ...body });
      Object.assign(clip, { notes: next.notes, version: next.version, draft: next.draft });
      remember(clip);
      if (clip !== c) return;
      fresh = null;
      await loadKept();
      renderNotes();
      toast(done);
    } catch (e) {
      error(e);
      check();
    }
  }

  async function loadKept() {
    const clip = c;
    const { edits } = clip.draft?.length ? await api("kept/" + clip.id) : { edits: [] };
    if (clip !== c) return;
    kept = edits;
    original = false;
    build();
    panel();
    update();
  }

  async function check() {
    if (!c || asking || document.hidden || saving || $("modal").open) return;
    asking = true;
    const clip = c;
    try {
      const next = await api("draft/" + clip.id + "?have=" + (fresh?.key || ""));
      if (clip !== c || next.same) return;
      if (!next.key) {
        if (fresh) {
          fresh = null;
          await loadKept();
        }
        return;
      }
      fresh = next;
      original = false;
      chosen = new Set((next.edits || []).keys());
      v.pause();
      build();
      panel();
      update();
      toast(next.error ? "Your AI’s draft needs a fix" : "Your AI’s draft is ready to watch");
    } catch {
      // The app may be closing or busy. The next check tries again.
    } finally {
      asking = false;
    }
  }
  setInterval(check, 4000);
  window.addEventListener("focus", check);

  return {
    active,
    display,
    async open() {
      fresh = null;
      kept = [];
      original = false;
      build();
      panel();
      marks();
      if (!c) return;
      await loadKept().catch(() => {});
      check();
    },
  };
})();
