"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const romledger = require("../../extension/lib/romledger.js");

const SOURCE = fs.readFileSync(path.join(__dirname, "../../extension/content/queue.js"), "utf8");
const URL_OF_GAME = "https://dl3.vimm.net/?mediaId=1&token=t";
const SITE = {
  label: "Vimm's Lair",
  downloadUrl: () => URL_OF_GAME,
  messages: { slowDown: "Slow down.", paused: "Paused." },
};
const GAMES = ["First", "Second"].map((title) => ({
  title,
  url: `https://vimm.net/vault/${title}`,
  match: { state: "missing", exact: true },
}));

function fakeElement() {
  return { hidden: false, textContent: "", setAttribute() {}, append() {}, remove() {} };
}

function load(replies = {}) {
  const sent = [];
  const frames = [];
  const rows = [];
  const buttons = {};
  const panels = [];
  const page = {
    ask: async (message) => {
      sent.push(message.type);
      const reply = replies[message.type];
      return typeof reply === "function" ? reply(message) : (reply ?? { ok: true });
    },
    panel: (heading, onClose) => {
      const panel = { ...fakeElement(), close: onClose };
      panels.push(panel);
      return panel;
    },
    button: (label, onClick) => {
      buttons[label] = { ...fakeElement(), click: onClick };
      return buttons[label];
    },
    row: (label, ...nodes) => {
      rows.push([label, ...nodes.map((node) => node.textContent)]);
      return fakeElement();
    },
    badge: () => fakeElement(),
    notice: () => fakeElement(),
  };
  const context = {
    page,
    romledger,
    chrome: { storage: { local: { get: async () => ({ routeDownloads: true }) } } },
    document: { createElement: fakeElement, body: { append: (node) => frames.push(node) } },
    fetch: async () => ({ ok: true, status: 200, text: async () => "" }),
    DOMParser: class {
      parseFromString() {
        return {};
      }
    },
    setTimeout: (done) => setImmediate(done),
  };
  vm.runInNewContext(`${SOURCE}\nglobalThis.missingQueue = missingQueue;`, context);
  return { context, sent, frames, rows, buttons, panels };
}

async function start(replies) {
  const state = load(replies);
  await state.context.missingQueue.setUp(SITE, GAMES);
  return state;
}

const ARMED = { ok: true, armed: true };

test("a queue that cannot be armed starts no download", async () => {
  const state = await start({ "download-expect": { ok: true, armed: false } });
  await state.buttons["Download 2 missing"].click();
  assert.equal(state.frames.length, 0);
  assert.ok(!state.sent.includes("download-find"));
  assert.deepEqual(state.rows, [["First", "", romledger.DOWNLOADS_OFF]]);
});

test("a download that never appears is no longer expected", async () => {
  const state = await start({
    "download-expect": ARMED,
    "download-find": { ok: false, error: "refused" },
  });
  await state.buttons["Download 2 missing"].click();
  assert.deepEqual(state.sent, ["download-expect", "download-find", "download-unexpect"]);
});

test("closing the box stops the queue and cancels the download", async () => {
  let panel;
  const state = await start({
    "download-expect": ARMED,
    "download-find": { ok: true, id: 7 },
    "download-state": () => {
      panel.close();
      return { ok: true, state: "in_progress" };
    },
  });
  [panel] = state.panels;
  await state.buttons["Download 2 missing"].click();
  assert.equal(state.sent.filter((type) => type === "download-expect").length, 1);
  assert.ok(state.sent.includes("download-cancel"));
});

test("a browser error code is shown as a sentence", async () => {
  const state = await start({
    "download-expect": ARMED,
    "download-find": { ok: true, id: 7 },
    "download-state": { ok: true, state: "interrupted", reason: "NETWORK_FAILED" },
  });
  await state.buttons["Download 2 missing"].click();
  assert.deepEqual(state.rows, [["First", "", "The network connection failed."]]);
});

test("closing the box while the game page loads starts no download", async () => {
  const state = await start({ "download-expect": ARMED });
  const [panel] = state.panels;
  state.context.fetch = async () => {
    panel.close();
    return { ok: true, status: 200, text: async () => "" };
  };
  await state.buttons["Download 2 missing"].click();
  assert.equal(state.frames.length, 0);
  assert.deepEqual(state.sent, []);
});

test("a download that started as the queue stopped is cancelled, still expected", async () => {
  let panel;
  let finds = 0;
  const state = await start({
    "download-expect": ARMED,
    "download-find": () => {
      finds += 1;
      if (finds === 1) {
        panel.close();
        return { ok: true, id: null };
      }
      return { ok: true, id: 7 };
    },
  });
  [panel] = state.panels;
  await state.buttons["Download 2 missing"].click();
  assert.deepEqual(state.sent, [
    "download-expect",
    "download-find",
    "download-find",
    "download-cancel",
  ]);
});
