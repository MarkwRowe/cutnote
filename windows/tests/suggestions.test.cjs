// Optional UI logic checks. Run with node --test tests/suggestions.test.cjs.
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const { runInNewContext } = require("node:vm");
const source = readFileSync(require.resolve("../app/ui/suggestions.js"), "utf8");
const { sampleTimes, crop, measure, propose } = runInNewContext(
  source + "\nnoteIdeas;",
);
const clip = { a: 300, b: 300, frame: 300, frames: 600, edits: [] };
const labels = (overrides, stats) =>
  Array.from(
    propose({ ...clip, ...overrides }, stats).items,
    (item) => item.label,
  );

test("sample a pinned frame, clamp at the edges and stay inside selected ranges", () => {
  assert.deepEqual([...sampleTimes(clip)], [285, 300, 315]);
  assert.deepEqual(
    [...sampleTimes({ ...clip, a: 0, b: 0, frame: 0 })],
    [0, 15],
  );
  assert.deepEqual(
    [...sampleTimes({ ...clip, a: 240, b: 480 })],
    [240, 300, 360, 480],
  );
});

test("respect fill, pan, normalized boxes and empty margins", () => {
  const fill = {
    aspect: "9:16",
    layout: "fill",
    pan: 100,
    rect: [0, 0, 0.5, 1],
  };
  assert.deepEqual([...crop(fill, 1600, 900)], [1093.75, 0, 253.125, 900]);
  assert.equal(
    crop({ ...fill, layout: "fit", rect: [0, 0, 1, 0.1] }, 1600, 900),
    null,
  );
});

test("mirror marked areas within the visible crop after panning", () => {
  const box = { aspect: "9:16", layout: "fill", pan: 100, look: "mirror", rect: [0, 0, 0.5, 1] };
  assert.deepEqual([...crop(box, 1600, 900)], [1346.875, 0, 253.125, 900]);
  assert.deepEqual([...crop({ ...box, rect: [0.25, 0, 0.5, 1] }, 900, 1600)], [225, 0, 450, 1600]);
});

test("use the marked frame's brightness and compare its surroundings", () => {
  const black = [0, 0, 0, 255],
    white = [255, 255, 255, 255];
  const dark = measure([black, black, white], 1);
  assert.equal(dark.light, 0);
  assert.equal(dark.change, 255);
  const rect = [0.5, 0.25, 0.1, 0.1];
  assert.ok(labels({ rect }, dark).includes("Track detail"));
  assert.ok(labels({ rect }, dark).includes("Lift shadows"));
  assert.ok(
    labels({ rect }, measure([white, white], 0)).includes("Soften light"),
  );
});

test("respond to the selected waveform, timing and image purpose", () => {
  const peaks = Array(600).fill(0);
  peaks[240] = 1;
  const audio = { audio: true, peaks };
  assert.ok(labels({ ...audio, a: 240, b: 240 }).includes("Tame peak"));
  assert.ok(labels({ ...audio, b: 420 }).includes("Trim pause"));
  assert.ok(labels({ image: "insert" }).includes("Pop in"));
  assert.ok(labels({ image: "reference" }).includes("Match look"));
  assert.ok(labels({ a: 0, b: 0 }).includes("Hook"));
  assert.ok(labels({ a: 599, b: 599 }).includes("End hold"));
});

test("always give three distinct prompts, including without a decoder", () => {
  for (const rect of [null, [0, 0, 0.2, 0.1]])
    for (const image of [undefined, "reference", "insert"])
      for (const stats of [
        undefined,
        { margin: true },
        { light: 20, change: 37 },
        { light: 130, change: 0 },
      ]) {
        const choices = labels({ rect, image }, stats);
        assert.equal(choices.length, 3);
        assert.equal(new Set(choices).size, 3);
      }
});
