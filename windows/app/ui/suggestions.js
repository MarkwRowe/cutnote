// Sample the local playback file without moving the user's playhead.
const noteIdeas = (() => {
  function sampleTimes({ a, b, frame, frames }) {
    const points =
      a === b
        ? [Math.max(0, a - 15), a, Math.min(frames - 1, a + 15)]
        : [a, Math.floor((a + b) / 2), frame, b];
    return [...new Set(points)].sort((x, y) => x - y);
  }

  // Invert the preview's object-fit and object-position. Ignore letterboxing.
  function crop({ rect, aspect, layout, pan, look }, width, height) {
    const [leftEdge, y, w, h] = rect ?? [0, 0, 1, 1];
    const x = look === "mirror" ? 1 - leftEdge - w : leftEdge;
    const ratio = aspect === "16:9" ? 16 / 9 : 9 / 16;
    const fit = layout === "fit";
    const scale = (fit ? Math.min : Math.max)(ratio / width, 1 / height);
    const offset = fit ? 0.5 : pan / 100;
    const left = (ratio - width * scale) * offset;
    const top = (1 - height * scale) * offset;
    const sx = Math.max(0, (x * ratio - left) / scale);
    const sy = Math.max(0, (y - top) / scale);
    const sw = Math.min(width, ((x + w) * ratio - left) / scale) - sx;
    const sh = Math.min(height, (y + h - top) / scale) - sy;
    return sw > 0 && sh > 0 ? [sx, sy, sw, sh] : null;
  }

  function sound({ a, b, audio, peaks, frames, edits }) {
    if (edits.some((e) => e.kind === "mute" && e.a <= a && e.b >= b))
      return "muted";
    if (!audio || !peaks?.length) return "";
    const pad = a === b ? 12 : 0;
    const lo = Math.max(0, Math.floor(((a - pad) * peaks.length) / frames));
    const hi = Math.min(
      peaks.length,
      Math.ceil(((b + 1 + pad) * peaks.length) / frames),
    );
    let max = 0,
      total = 0;
    for (let i = lo; i < hi; i++) {
      max = Math.max(max, peaks[i]);
      total += peaks[i];
    }
    if (max < 0.12) return "quiet";
    if (max > 0.87 && total / (hi - lo) < max * 0.55) return "peak";
    return "";
  }

  function measure(samples, index) {
    const pixels = samples[index];
    let light = 0,
      change = 0;
    const n = pixels.length / 4;
    for (let i = 0; i < pixels.length; i += 4)
      light += pixels[i] * 0.21 + pixels[i + 1] * 0.72 + pixels[i + 2] * 0.07;
    for (let k = 1; k < samples.length; k++) {
      let sum = 0;
      for (let i = 0; i < pixels.length; i += 4)
        for (let channel = i; channel < i + 3; channel++)
          sum += Math.abs(samples[k][channel] - samples[k - 1][channel]);
      change = Math.max(change, sum / (3 * n));
    }
    return {
      light: light / n,
      change: samples.length > 1 ? change : undefined,
    };
  }

  function propose(s, { light, change, margin } = {}) {
    const { a, b, frames, rect, image, edits } = s;
    const list = [],
      cues = [];
    const add = (label, tag, text) => list.push({ label, tag, text });
    const duration = (b - a + 1) / 60;
    const range = a !== b;
    const tiny = rect && rect[2] * rect[3] < 0.06;
    const target = rect ? "the marked area" : "the frame";
    const audio = sound(s);
    const opening = a < Math.min(150, frames * 0.18);
    const ending = frames - b <= Math.min(150, frames * 0.18);
    const cut = edits.some((e) => e.kind === "cut" && e.a <= a && e.b >= b);
    const beat = range
      ? duration.toFixed(2) + "s"
      : opening
        ? "Opening"
        : ending
          ? "Ending"
          : "Frame";
    cues.push(beat);
    if (rect) cues.push(margin ? "margin" : tiny ? "detail" : "area");
    if (light < 67) cues.push("dark");
    if (light > 192) cues.push("bright");
    if (change < 4) cues.push(range ? "steady" : "still");
    if (change > 30) cues.push("visual change");
    if (audio) cues.push(audio);
    if (cut) cues.push("cut");

    if (cut)
      add(
        "Keep beat",
        "Timing",
        "Restore this moment from the cut and trim the surrounding footage to keep the pace.",
      );
    if (image === "insert")
      add(
        "Pop in",
        "Graphics",
        "Pop the attached image into " +
          (rect ? "the marked box" : "an open part of the frame") +
          (range
            ? " and ease it out by the end of the selection."
            : " with a quick scale-up and a soft settle."),
      );
    if (image === "reference")
      add(
        "Match look",
        "Graphics",
        "Match the reference image’s colors and highlight style in " +
          target +
          ". Keep the underlying footage visible.",
      );
    if (margin)
      add(
        "Add label",
        "Captions",
        "Place a short label in this empty margin, aligned with the edge of the footage.",
      );
    if (rect && !margin) {
      if (change > 30)
        add(
          "Track detail",
          "Graphics",
          "Track the detail in the marked area with a thin outline. Smooth the movement so the outline stays steady.",
        );
      else {
        const zoom = tiny ? 25 : rect[2] * rect[3] > 0.5 ? 6 : 14;
        add(
          "Zoom " + zoom + "%",
          "Zoom",
          "Ease " +
            zoom +
            "% closer to the marked area" +
            (range
              ? " over this selection."
              : ", hold briefly, then ease back out."),
        );
      }
    }
    if (light < 67)
      add(
        "Lift shadows",
        "Color",
        "Gently lift the shadows in " +
          target +
          " so the darker details read without washing out the blacks.",
      );
    if (light > 192)
      add(
        "Soften light",
        "Color",
        "Pull back the brightest highlights in " +
          target +
          " and keep the midtones natural.",
      );
    if (range && duration < 0.35)
      add(
        "Hold longer",
        "Timing",
        "Give this short beat another six frames so the viewer can register it.",
      );
    if (rect && !margin && range && duration >= 1 && change < 4)
      add(
        "Trace box",
        "Graphics",
        "Draw a thin outline around the marked area over the first " +
          Math.min(0.5, duration / 4).toFixed(2) +
          " seconds. Fade it out before the selection ends.",
      );
    if (rect && !margin)
      add(
        light < 100 ? "Add glow" : "Spotlight",
        "Graphics",
        light < 100
          ? "Trace the marked detail with a soft pale glow. Fade it out smoothly."
          : "Dim the area outside this box slightly and feather the edges to guide the eye.",
      );
    if (audio === "peak")
      add(
        "Tame peak",
        "Audio",
        "Ease down the loud transient here by about 3 dB, then return smoothly to the surrounding level.",
      );
    if (audio === "quiet" && range && duration > 0.5)
      add(
        "Trim pause",
        "Timing",
        "Shorten the quiet gap in this selection. Keep a natural breath on either side.",
      );
    if (change > 30)
      add(
        "Smooth cut",
        "Timing",
        "Match the movement across the visual change here. Cut on the action and keep the subject aligned.",
      );
    if (range && duration > 2 && change < 4)
      add(
        "Tighten",
        "Timing",
        "Trim the still part of this selection by about " +
          Math.min(1, duration * 0.2).toFixed(1) +
          " seconds. Preserve the start and end of the action.",
      );
    if (ending)
      add(
        "End hold",
        "Timing",
        "Hold the final image for a short beat before cutting away so the ending lands cleanly.",
      );
    if (opening)
      add(
        "Hook",
        "Captions",
        "Bring up a short opening question here. Emphasize one key word and leave the subject clear.",
      );
    if (audio === "quiet" && !range)
      add(
        "Soft cue",
        "Audio",
        "Add a soft, short sound cue in this quiet beat. Fade it out before the next sound.",
      );
    if (!rect && change >= 4 && change <= 30 && !range)
      add(
        "Follow",
        "Zoom",
        "Follow the movement here with a gentle pan. Ease to a stop as the action settles.",
      );
    if (range && duration >= 1 && change >= 4)
      add(
        "Speed ramp",
        "Timing",
        "Gently speed up the middle of this selection and ease back to normal speed before it ends. Keep speech at its original pace.",
      );
    if (!rect)
      add(
        change > 30 ? "Widen" : "Push in",
        "Zoom",
        change > 30
          ? "Ease back to a wider crop through the visual change so the action stays in view."
          : "Ease into a subtle 6% push-in " +
              (range
                ? "across this selection."
                : "on this beat, then ease back to the original framing."),
      );
    add(
      "Callout",
      "Captions",
      "Bring in a short callout " +
        (rect ? "beside the marked area" : "in a clear part of the frame") +
        ". Keep it readable with a contrasting edge.",
    );
    add(
      "Pause",
      "Timing",
      "Hold this frame for a quarter second before resuming the action.",
    );
    // Prefer three different kinds of edit before offering a second of one kind.
    const tags = new Set();
    const first = [],
      rest = [];
    for (const item of list) {
      (tags.has(item.tag) ? rest : first).push(item);
      tags.add(item.tag);
    }
    return { cues: cues.join(" · "), items: [...first, ...rest].slice(0, 3) };
  }

  function create(panel, apply) {
    const probe = document.createElement("video");
    probe.muted = true;
    probe.preload = "metadata";
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 48;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    const caption = panel.querySelector("small");
    const buttons = panel.querySelector("div");
    let key, timer, controller;

    function waitFor(event, signal) {
      return new Promise((resolve, reject) => {
        const timeout = setTimeout(fail, 2500);
        function cleanup() {
          clearTimeout(timeout);
          probe.removeEventListener(event, done);
          probe.removeEventListener("error", fail);
          signal.removeEventListener("abort", fail);
        }
        function done() {
          cleanup();
          resolve();
        }
        function fail() {
          cleanup();
          reject(new Error("No frame available"));
        }
        probe.addEventListener(event, done);
        probe.addEventListener("error", fail);
        signal.addEventListener("abort", fail);
      });
    }

    async function examine(s, signal) {
      const src = "/media/" + s.id + "/movie";
      if (probe.getAttribute("src") !== src || probe.error) probe.src = src;
      if (probe.readyState < 1) await waitFor("loadedmetadata", signal);
      const box = crop(s, probe.videoWidth, probe.videoHeight);
      if (!box) return { margin: true };
      const times = sampleTimes(s);
      const samples = [];
      for (const t of times) {
        signal.throwIfAborted();
        probe.currentTime = (t + 0.08) / 60;
        await waitFor("seeked", signal);
        if (probe.readyState < 2) await waitFor("loadeddata", signal);
        ctx.drawImage(probe, ...box, 0, 0, 48, 48);
        samples.push(ctx.getImageData(0, 0, 48, 48).data);
      }
      return measure(samples, times.indexOf(s.frame));
    }

    function render(s, stats) {
      const { cues, items } = propose(s, stats);
      caption.textContent = cues.split(" · ").slice(0, 3).join(" · ");
      caption.title = cues;
      buttons.replaceChildren(
        ...items.map((item) => {
          const button = document.createElement("button");
          button.type = "button";
          button.textContent = item.label;
          button.title = item.text;
          button.setAttribute("aria-label", item.label + ". " + item.text);
          button.onclick = () => apply(item);
          return button;
        }),
      );
      panel.removeAttribute("aria-busy");
    }

    return (s) => {
      const next =
        s &&
        JSON.stringify([
          s.id,
          s.a,
          s.b,
          s.frame,
          s.rect,
          s.layout,
          s.pan,
          s.look,
          s.aspect,
          s.image,
          s.edits,
        ]);
      if (key === next) return;
      key = next;
      clearTimeout(timer);
      controller?.abort();
      panel.hidden = !s;
      if (!s) return;
      buttons.replaceChildren();
      caption.textContent = "Checking selection…";
      caption.title = "";
      panel.setAttribute("aria-busy", "true");
      controller = new AbortController();
      const { signal } = controller;
      timer = setTimeout(async () => {
        let stats;
        try {
          stats = await examine(s, signal);
        } catch {
          // A missing decoder still leaves timing, edits and waveform cues.
        }
        if (!signal.aborted) render(s, stats);
      }, 180);
    };
  }
  return { create, sampleTimes, crop, propose, measure };
})();
