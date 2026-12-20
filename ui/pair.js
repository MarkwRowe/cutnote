"use strict";
// Phone notes: pair a phone by QR code and show its notes here as they arrive.
// Uses the editor's shared globals from app.js: lib, c, api, modal, merge, clips…
(() => {
  let state = { on: false },
    seen = null,
    poll = null,
    shown = "";

  const open = () => $("modal").open && $("pairBox");

  function html() {
    if (!state.on)
      return (
        '<div id="pairBox"><p>Take notes from your phone while you watch. Scan a code, pick a video and say what to change. ' +
        "Your notes appear here and go into the next review round for your editor.</p>" +
        '<ul class="pairOff"><li>Your phone and this computer need to be on the same Wi-Fi.</li>' +
        "<li>It stays on only while Cutnote is open. Turn it off anytime.</li>" +
        "<li>The connection on your Wi-Fi isn’t encrypted, so use it on networks you trust, like home or office.</li>" +
        "<li>If Windows asks, allow Cutnote on private networks.</li></ul>" +
        '<div class="row"><span class="grow"></span><button id="phoneOn" class="primary">' + icon("smartphone") +
        "Turn on phone access</button></div></div>"
      );
    const phones = state.phones === 1 ? "1 phone connected" : state.phones + " phones connected";
    return (
      '<div id="pairBox"><div class="pair"><div class="qr">' + state.qr + "</div><div><ol>" +
      "<li>Connect your phone to the same Wi-Fi as this computer.</li>" +
      "<li>Open the camera and scan the code.</li>" +
      "<li>Pick a video and say what should change.</li></ol>" +
      '<p class="subtle">Each code joins one phone and expires in 10 minutes. Phone page: <span class="code">' + esc(state.url) + "</span></p>" +
      "<p><b>" + phones + "</b></p></div></div>" +
      '<div class="row"><button id="phoneOff" class="border">Turn off and disconnect</button><span class="grow"></span>' +
      '<button id="phoneNew" class="border">' + icon("rotate-cw") + "New code</button></div></div>"
    );
  }

  function render() {
    const key = [state.on, state.qr, state.phones].join("|");
    if (key === shown && open()) return;
    shown = key;
    modal("Phone notes", html());
    if (state.on) {
      on("phoneOff", () => set({ on: false }));
      on("phoneNew", () => set({ renew: true }));
    } else on("phoneOn", () => set({ on: true }));
  }

  function badge() {
    label("phoneBtn", "smartphone", state.on ? "Phone · " + state.phones : "Phone");
    $("phoneBtn").classList.toggle("on", state.on);
  }

  async function set(body) {
    try {
      state = await api("phone", body);
      shown = "";
      render();
      badge();
      watch();
    } catch (e) {
      error(e);
    }
  }

  // Notes from a phone arrive here without a reload.
  async function refresh() {
    if (!lib || saving || failed || busy) return false;
    const data = await api("library");
    for (const x of data.clips) {
      const old = lib.clips.find((y) => y.id === x.id);
      if (!old) lib.clips.push(x);
      else if (old !== c) Object.assign(old, x);
    }
    if (c) {
      const x = data.clips.find((y) => y.id === c.id);
      if (x && x.version !== c.version && !saving) {
        merge(c, x);
        if (x.aspect !== c.aspect) {
          c.aspect = x.aspect;
          layout();
        }
      }
    } else if (data.clips.length) return select(data.clips.at(-1)).then(() => true);
    clips();
    return true;
  }

  // Polls while phone notes or the AI page is on, so their notes show up here.
  function watch() {
    clearInterval(poll);
    if (!state.on && !state.agent) return;
    poll = setInterval(async () => {
      try {
        const next = await api("phone");
        const was = state;
        state = next;
        badge();
        if (!state.on && !state.agent) return watch();
        if (seen !== state.revision && (await refresh())) seen = state.revision;
        if (open() && (was.qr !== state.qr || was.phones !== state.phones)) render();
      } catch {}
    }, 3000);
  }

  window.cutnoteWatch = async () => {
    try {
      state = await api("phone");
      seen ??= state.revision;
      badge();
      watch();
    } catch {}
  };

  window.cutnoteWatch(); // Picks up phone notes or the AI page if they are already on.

  on("phoneBtn", async () => {
    try {
      state = await api("phone");
      seen ??= state.revision;
      shown = "";
      render();
      badge();
      watch();
    } catch (e) {
      error(e);
    }
  });
})();
