"use strict";
// Requests and creator styles become precise notes for the editor. Nothing here edits video.
// Uses the editor's shared globals from app.js: c, f, r, rect, anchor, api, modal, flush…
(() => {
  const form = $("ask"),
    input = $("askText");
  let lastRequest = null;

  const when = (n) => (n.a === n.b ? tc(n.a) : tc(n.a) + " – " + tc(n.b));
  const view = () => ({
    frame: rect ? (anchor ?? f) : f,
    range: r ? [r.a, r.b] : null,
    rect: rect || null,
  });

  function wide(on) {
    $("modal").classList.toggle("wide", on);
    if (on)
      $("modal").addEventListener("close", () => $("modal").classList.remove("wide"), { once: true });
  }

  async function propose(body, title) {
    if (!c) return;
    try {
      await flush();
      modal(title, '<p class="subtle">Reading your request…</p>');
      wide(true);
      const plan = await api("plan/" + c.id, body);
      lastRequest = body;
      review(plan, title);
    } catch (e) {
      error(e);
    }
  }

  function review(plan, title) {
    const steps = plan.steps || [];
    const count = (list) => list.reduce((n, s) => n + s.notes.length, 0);
    let html =
      '<p class="subtle">These notes are for your editor. Cutnote never changes the video.</p>';
    for (const q of plan.questions || [])
      html += '<p class="askWarn">' + icon("circle-help") + esc(q) + "</p>";
    for (const t of plan.tips || [])
      html += '<p class="askTip">' + icon("square-dashed") + esc(t) + "</p>";
    if (plan.style)
      html +=
        '<div class="row planHead"><b>' + esc(plan.name) + '</b><span class="grow"></span>' +
        '<label>Pace <select id="planPace">' +
        ["calm", "normal", "fast"]
          .map((p) => '<option' + (p === plan.pace ? " selected" : "") + ">" + p + "</option>")
          .join("") +
        "</select></label></div>";
    html += '<div class="plan">';
    steps.forEach((s, i) => {
      html +=
        '<label class="planStep"><input type="checkbox" checked data-step="' + i + '"><div><b>' +
        esc(s.title) + "</b>" + (s.why ? "<small>" + esc(s.why) + "</small>" : "") +
        (s.settings?.aspect ? "<small>Sets the review frame to " + esc(s.settings.aspect) + ".</small>" : "") +
        "<ul>" +
        s.notes
          .map(
            (n) =>
              '<li><span class="code">' + when(n) + '</span><span class="tagChip">' + esc(n.tag) +
              "</span>" + (n.rect ? '<span class="tagChip">Box</span>' : "") +
              '<span class="noteText">' + esc(n.text) + "</span></li>",
          )
          .join("") +
        "</ul></div></label>";
    });
    html += "</div>";
    if (!steps.length && !plan.handoff)
      html += '<p class="subtle">Nothing to add. Try “blur this”, “cut this part”, “pop captions at the top” or a creator style.</p>';
    for (const m of plan.missing || []) html += '<p class="subtle">' + esc(m) + "</p>";
    if (plan.handoff)
      html +=
        '<details class="handoff"' + (steps.length ? "" : " open") + "><summary>" + icon("sparkles") +
        "Ask Claude, ChatGPT or any AI app</summary><p>Copy this prompt into any AI app, then paste its answer below. " +
        "It contains only your words and their times, never the video. The AI only picks options; Cutnote writes the notes.</p>" +
        '<textarea readonly class="style" rows="4" id="handoffText"></textarea>' +
        '<div class="row"><button id="copyHandoff" class="border">' + icon("copy") + "Copy prompt</button></div>" +
        '<textarea class="style" rows="3" id="replyText" placeholder="Paste the AI’s answer here"></textarea>' +
        '<div class="row"><button id="readReply" class="border">' + icon("check") + "Read answer</button></div></details>";
    html +=
      '<div class="row planButtons"><button id="denyPlan" class="border">Deny</button><span class="grow"></span>' +
      '<button id="acceptPlan" class="primary">' + icon("plus") + "Add notes</button></div>";
    modal(title, html);
    wide(true);
    const boxes = () => [...$("body").querySelectorAll("[data-step]")];
    const chosen = () => boxes().filter((b) => b.checked).map((b) => steps[+b.dataset.step]);
    const refresh = () => {
      const n = count(chosen()), settings = chosen().some((s) => s.settings?.aspect);
      $("acceptPlan").disabled = !n && !settings;
      $("acceptPlan").lastChild.textContent = n === 1 ? "Add 1 note" : "Add " + n + " notes";
    };
    boxes().forEach((b) => (b.onchange = refresh));
    refresh();
    on("denyPlan", () => $("modal").close());
    on("acceptPlan", () => accept(chosen()));
    if ($("planPace"))
      $("planPace").onchange = () =>
        propose({ ...lastRequest, style: plan.style, pace: $("planPace").value }, title);
    if (plan.handoff) {
      $("handoffText").value = plan.handoff;
      on("copyHandoff", async () => {
        try {
          await navigator.clipboard.writeText(plan.handoff);
          label("copyHandoff", "check", "Copied");
        } catch {
          $("handoffText").select();
          $("copyHandoff").textContent = "Press Ctrl+C";
        }
      });
      on("readReply", async () => {
        const reply = $("replyText").value.trim();
        if (!reply) return $("replyText").focus();
        try {
          review(await api("answer/" + c.id, { ...lastRequest, reply }), title);
        } catch (e) {
          error(e);
        }
      });
    }
  }

  async function accept(steps) {
    if (!steps.length) return;
    try {
      $("acceptPlan").disabled = true;
      await flush();
      const res = await api("accept/" + c.id, { steps, version: c.version });
      const aspect = c.aspect;
      Object.assign(c, { notes: res.clip.notes, version: res.version, aspect: res.clip.aspect });
      $("modal").close();
      input.value = "";
      // The marked moment and box now live in the notes; keep any note being written.
      if (!$("text").value.trim() && !images.length && !editing) clear();
      if (aspect !== c.aspect) layout();
      renderNotes();
      display();
      toast(res.added === 1 ? "Added 1 note for your editor" : "Added " + res.added + " notes for your editor");
    } catch (e) {
      error(e);
    }
  }

  form.onsubmit = (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return input.focus();
    v.pause();
    propose({ text, view: view() }, "Notes for your editor");
  };

  on("stylesBtn", async () => {
    if (!c) return;
    try {
      const { styles } = await api("styles");
      const groups = [...new Set(styles.map((s) => s.group))];
      modal(
        "Creator styles",
        '<p class="subtle">Pick a style. Cutnote reads this clip’s sound and your boxed notes, then proposes notes for your editor. You accept or deny each one.</p>' +
          groups
            .map(
              (g) =>
                "<h3>" + esc(g) + '</h3><div class="styleGrid">' +
                styles
                  .filter((s) => s.group === g)
                  .map(
                    (s) =>
                      '<button class="styleCard" data-style="' + esc(s.key) + '"><b>' + esc(s.name) +
                      "</b><small>" + esc(s.about) + "</small><i>" + esc(s.aspect) + "</i></button>",
                  )
                  .join("") +
                "</div>",
            )
            .join("") +
          '<div class="row"><label>Pace <select id="stylePace"><option>calm</option><option selected>normal</option><option>fast</option></select></label></div>',
      );
      wide(true);
      $("body").querySelectorAll("[data-style]").forEach((b) => {
        b.onclick = () =>
          propose({ style: b.dataset.style, pace: $("stylePace").value }, "Style notes");
      });
    } catch (e) {
      error(e);
    }
  });

  // AI help: mainly an AI in the person's own browser; a model server is optional.
  const message = (link) =>
    "Open this page in my browser: " + link + "\n\n" +
    "It’s Cutnote, where I keep notes for my video editor. Follow the steps on the page. " +
    "Open “" + (c ? c.title : "my video") + "”, look at the frames, and add notes for: " +
    "[what you want, for example “make it feel like a Big challenge video” or “mark every slow part”]. " +
    "Only add notes. When you’re done, tell me how many you added.";

  function serverFields(s) {
    return (
      '<p class="subtle">Optional. Cutnote can also ask a model server you run, on this computer or another one on your network. ' +
      "Only your typed request and its times are sent. Never video, audio, images or file paths.</p>" +
      '<label class="field">Server<select id="aiKind"><option value="ollama">Ollama</option><option value="openai">OpenAI-compatible (LM Studio, llama.cpp, vLLM, hosted)</option></select></label>' +
      '<label class="field">Address<input id="aiUrl" spellcheck="false" placeholder="http://192.168.1.20:11434"></label>' +
      '<label class="field">Model<span class="row"><input id="aiModel" list="aiList" spellcheck="false" placeholder="Leave empty to use rules only"><datalist id="aiList"></datalist><button id="aiFind" class="border">Find models</button></span></label>' +
      '<label class="field">Key, if the server needs one<input id="aiKey" type="password" autocomplete="off" placeholder="' + (s.key ? "Saved. Type to replace" : "Optional") + '"></label>' +
      '<p class="subtle" id="aiStatus" aria-live="polite"></p>' +
      '<div class="row">' + (s.key ? '<button id="aiForget" class="border">Forget key</button>' : "") +
      '<span class="grow"></span><button id="aiSave" class="border">Save server</button></div>'
    );
  }

  function bindServer(s) {
    $("aiKind").value = s.kind;
    $("aiUrl").value = s.url;
    $("aiModel").value = s.model;
    $("aiKind").onchange = () => {
      if (!$("aiUrl").value || /:11434|:1234\/v1/.test($("aiUrl").value))
        $("aiUrl").value = $("aiKind").value === "ollama" ? "http://127.0.0.1:11434" : "http://127.0.0.1:1234/v1";
    };
    const settings = (key) => ({
      kind: $("aiKind").value,
      url: $("aiUrl").value.trim(),
      model: $("aiModel").value.trim(),
      key: key !== undefined ? key : $("aiKey").value ? $("aiKey").value : null,
    });
    on("aiFind", async () => {
      $("aiStatus").textContent = "Asking the server…";
      try {
        const { models } = await api("ai/models", settings());
        $("aiList").innerHTML = models.map((m) => '<option value="' + esc(m) + '">').join("");
        $("aiStatus").textContent = models.length
          ? "Found " + models.length + " model" + (models.length === 1 ? "" : "s") + ". Pick one in Model."
          : "Connected, but the server has no models yet.";
        if (models.length && !$("aiModel").value) $("aiModel").value = models[0];
      } catch (e) {
        $("aiStatus").textContent = e.message;
      }
    });
    const save = async (key) => {
      try {
        await api("ai", settings(key));
        $("aiStatus").textContent = "Saved on this computer.";
      } catch (e) {
        $("aiStatus").textContent = e.message;
      }
    };
    on("aiSave", () => save());
    if (s.key) on("aiForget", () => save(""));
  }

  function showAI(page, s, open = false) {
    let html =
      "<p>Let an AI that can use your browser take notes for you, like Claude in Chrome or ChatGPT Atlas. " +
      "It uses its own model, and your video never leaves this computer.</p>" +
      '<p class="subtle">The AI looks at still frames, your earlier notes and your editing style, then picks from fixed choices. ' +
      "Cutnote writes every note, so a small, fast model leaves the same notes as a large one.</p>";
    html += page.on
      ? '<label class="field">Message for your AI<textarea id="agentPrompt" class="style" rows="7"></textarea></label>' +
        '<p class="subtle">Change the part in brackets, then paste it into the AI. The link works in a browser on this computer for 30 minutes.</p>' +
        '<div class="row"><button id="agentOff" class="border">Turn off</button><button id="agentNew" class="border">' + icon("rotate-cw") +
        'New link</button><span class="grow"></span><button id="agentCopy" class="primary">' + icon("copy") + "Copy message</button></div>"
      : '<div class="row"><span class="grow"></span><button id="agentOn" class="primary">' + icon("sparkles") + "Turn on the AI page</button></div>";
    html += '<details class="handoff" id="serverBox"' + (open ? " open" : "") + "><summary>" + icon("settings-2") +
      "Connect a model server instead (advanced)</summary>" + serverFields(s) + "</details>";
    modal("AI help", html);
    bindServer(s);
    const set = async (body) => {
      try {
        const next = await api("agent", body);
        showAI(next, s, $("serverBox").open);
        window.cutnoteWatch?.();
      } catch (e) {
        error(e);
      }
    };
    if (!page.on) return on("agentOn", () => set({ on: true }));
    $("agentPrompt").value = message(page.link);
    on("agentOff", () => set({ on: false }));
    on("agentNew", () => set({ renew: true }));
    on("agentCopy", async () => {
      try {
        await navigator.clipboard.writeText($("agentPrompt").value);
        label("agentCopy", "check", "Copied");
      } catch {
        $("agentPrompt").select();
        $("agentCopy").textContent = "Press Ctrl+C";
      }
    });
  }

  on("aiBtn", async () => {
    try {
      const [page, s] = await Promise.all([api("agent"), api("ai")]);
      showAI(page, s);
    } catch (e) {
      error(e);
    }
  });

  window.addEventListener("keydown", (e) => {
    if (e.key !== "/" || !c || $("modal").open || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) return;
    e.preventDefault();
    input.focus();
  });
})();
