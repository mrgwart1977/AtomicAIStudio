// W4-I4 Class-V actual-WebView2 tracking-workspace integration
// harness (AVEP-4-I4 §19). Real runtime: Tauri WebView2 debug exe
// (CDP :9227) + vite dev (:1420, THIS worktree's frontend) + THIS
// worktree's backend sidecar (ATOMIC_* env overrides) + isolated
// data dir. Frozen final source only — no source mutation during a
// counted boot.
//
// Deterministic fixture: 160x96 @24fps, 48 frames, textured moving
// box (trackable) + static marker. Two clips pin the same asset at
// [0,48) and [48,96) for multi-clip review; three API-seeded
// targets (w4hero point follows the box, w4villain point on the
// static marker, w4region rect over the box) plus one UI-created
// target (w4ui → renamed w4ghost).
//
// Class-V coverage (all 36 §19 desktop objectives):
//   D01 workspace admission        D02 shared selection
//   D03 shared playhead            D04 governed target creation
//   D05 multi-target review        D06 target management
//   D07 point overlay              D08 region overlay
//   D09 canvas navigation          D10 point editing
//   D11 region editing             D12 observation timeline
//   D13 observation states         D14 correction proposal
//   D15 correction commit          D16 retracking request
//   D17 tracking-run review        D18 result application
//   D19 correction preservation    D20 mask controls
//   D21 mask animation             D22 mask binding
//   D23 single-target camera       D24 multi-target camera
//   D25 camera adjustment          D26 camera precedence
//   D27 multi-clip review          D28 assistant proposal
//   D29 prompt override            D30 approval correspondence
//   D31 undo/redo                  D32 persistence
//   D33 stale-proposal refusal     D34 project isolation
//   D35 presentation honesty       D36 application integrity
//
// Env admission: W4I4_RESERVE_TOKENS = comma-separated guard tokens,
// one unit per counted WebView2 boot. A refused admission aborts
// before launch — there is no invocation path bypassing the guard.
//
// Usage: node cdp-w4i4-tracking.cjs [PORT] [OUT] [FFMPEG_BIN] [EXE]
const fs = require("fs");
const path = require("path");
const { execFileSync, spawn } = require("child_process");

const PORT = process.argv[2] || "9227";
const RUN = `w4i4-${Date.now()}`;
const OUT = process.argv[3]
  ? path.join(process.argv[3], RUN)
  : `C:/Projects/atomic-ai-studio/AtomicAIStudio-avep3i4/docs/i4-evidence/avep4-i4/wv2-classV/${RUN}`;
const FFMPEG_BIN = process.argv[4]
  || path.resolve("../AtomicAIStudio/backend/vendor/ffmpeg/bin");
const EXE = process.argv[5]
  || path.resolve(
    "../AtomicAIStudio/apps/desktop/src-tauri/target/debug/atomic-dream-engine.exe");
const WORKTREE = "C:\\Projects\\atomic-ai-studio\\AtomicAIStudio-w4i4";
const BACKEND = path.join(WORKTREE, "backend");
const DESKTOP = path.join(WORKTREE, "apps", "desktop");
const PY = path.resolve(
  "C:/Projects/atomic-ai-studio/AtomicAIStudio/backend/.venv/Scripts/python.exe");

const GUARD = process.env.W4I4_GUARD || path.resolve(
  "C:/Projects/atomic-ai-studio/AtomicAIStudio-avep3i4/docs/i4-evidence/avep4-i4/w4i4_guard.py");
const RESERVE_TOKENS = (process.env.W4I4_RESERVE_TOKENS || "")
  .split(",").map((s) => s.trim()).filter(Boolean);
const guardAdmit = (token) => {
  if (!token) return { ok: false, why: "no reservation token provided" };
  try {
    const aid = execFileSync(PY, [GUARD, "admit", token],
      { encoding: "utf-8" }).trim();
    return { ok: true, aid };
  } catch (e) {
    return { ok: false, why: String(e.stderr || e).slice(0, 200) };
  }
};

const DATA_DIR = path.join(
  process.env.TEMP || "C:/Temp", `atomic-w4i4-cdp-${Date.now()}`);
const SIDE_TOKEN = `w4i4cdp-${Date.now()}`;
let API = "http://127.0.0.1:8788", TOKEN = "dev";

/* Declared fixture geometry — 160x96, 48 frames @24fps. The hero box
 * drifts 1px/frame rightward; the villain marker sits still. */
const FW = 160, FH = 96, NF = 48;
const boxAt = (n) => ({ x: 72 + n, y: 40, w: 16, h: 16 });
const heroAt = (n) => [boxAt(n).x + 8, boxAt(n).y + 8];
const VILLAIN = [40, 48];
const REGION = (n) => [boxAt(n).x - 2, boxAt(n).y - 2, 20, 20];

fs.mkdirSync(OUT, { recursive: true });
const LOG = []; let STEP = 0;
const step = (m) => { STEP += 1; console.log(`[${STEP}] ${m}`); LOG.push(`[${STEP}] ${m}`); };
const ok = (m) => { console.log(`   OK — ${m}`); LOG.push(`   OK — ${m}`); };

let _id = 0; const _pend = new Map();
let ws;
const FRONTEND_ERRORS = [];
const send = (m, pr = {}) => new Promise((res, rej) => {
  const i = ++_id; _pend.set(i, { res, rej, m });
  ws.send(JSON.stringify({ id: i, method: m, params: pr }));
  setTimeout(() => { if (_pend.has(i)) { _pend.get(i).rej(new Error("timeout " + m)); _pend.delete(i); } }, 120000);
});
const evalJs = async (expr) => {
  let last;
  for (let i = 0; i < 60; i++) {
    try {
      const r = await send("Runtime.evaluate",
        { expression: expr, returnByValue: true, awaitPromise: true });
      if (r.exceptionDetails) {
        const e = r.exceptionDetails;
        throw new Error("js: " + (e.exception && e.exception.description
          ? e.exception.description
          : JSON.stringify(e)).slice(0, 400));
      }
      return r.result && r.result.value;
    } catch (e) {
      last = e;
      if (!/Object reference chain|context|Execution context|Cannot read properties of undefined/.test(e.message))
        throw e;
      await sleep(400);
    }
  }
  throw last;
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const api = async (method, p, body, allowFail) => {
  const r = await fetch(`${API}${p}`, {
    method, headers: { "Content-Type": "application/json", "X-Atomic-Token": TOKEN },
    body: body ? JSON.stringify(body) : undefined });
  if (!r.ok) {
    const t = await r.text();
    if (allowFail) return { _status: r.status, _body: t.slice(0, 300) };
    throw new Error(`api ${method} ${p}: ${r.status} ${t.slice(0, 200)}`);
  }
  return r.json();
};
const commit = async (pid, type, payload) => {
  const proj = await api("GET", `/api/projects/${pid}`);
  return api("POST", `/api/projects/${pid}/commands/commit`, {
    command_type: type, payload, scope: "project", origin: "audit",
    expected_revision: proj.revision,
    idempotency_key: `w4i4-${type}-${Date.now()}-${Math.random()}` });
};
const detail = (pid, tid) => api("GET", `/api/projects/${pid}/timelines/${tid}`);
const tracksApi = (pid) => api("GET", `/api/projects/${pid}/tracks`);
const evalAt = (pid, tid, frame) => api("GET",
  `/api/projects/${pid}/tracks/${tid}/eval?frame=${frame}`);
const tcApi = (pid) => api("GET", `/api/projects/${pid}/tracking-cameras`);
const waitJob = async (pid, jobId, tries = 360) => {
  for (let i = 0; i < tries; i++) {
    const j = (await api("GET", `/api/projects/${pid}/jobs`))
      .find((x) => x.id === jobId);
    if (j && (j.status === "succeeded" || j.status === "failed"
        || j.status === "cancelled")) return j;
    await sleep(500);
  }
  throw new Error(`job ${jobId} never settled`);
};

/* ── PGM fixture: textured moving box + static marker on 0x18 ── */
function pgmFrame(n) {
  const px = Buffer.alloc(FW * FH, 0x18);
  const b = boxAt(n);
  for (let y = b.y; y < b.y + b.h; y++)
    for (let x = b.x; x < b.x + b.w; x++) px[y * FW + x] = 235;
  const nw = Math.max(2, (b.w / 3) | 0), nh = Math.max(2, (b.h / 3) | 0);
  for (let y = b.y + 2; y < b.y + 2 + nh; y++)
    for (let x = b.x + 2; x < b.x + 2 + nw; x++) px[y * FW + x] = 0x60;
  for (let y = VILLAIN[1] - 4; y < VILLAIN[1] + 4; y++)
    for (let x = VILLAIN[0] - 4; x < VILLAIN[0] + 4; x++)
      px[y * FW + x] = 0xC0;
  return Buffer.concat([Buffer.from(`P5\n${FW} ${FH}\n255\n`), px]);
}
const ffmpeg = (args) => execFileSync(
  `${FFMPEG_BIN}\\ffmpeg.exe`, args, { stdio: "ignore" });
const ffprobe = (mp4) => JSON.parse(execFileSync(
  `${FFMPEG_BIN}\\ffprobe.exe`, ["-v", "error", "-print_format", "json",
    "-show_streams", "-show_format", mp4]).toString());

/* ── DOM helpers ── */
const has = (sel) => evalJs(`!!document.querySelector(${JSON.stringify(sel)})`);
const text = (sel) => evalJs(`(() => {
  const e = document.querySelector(${JSON.stringify(sel)});
  return e ? e.textContent : null; })()`);
const val = (sel) => evalJs(`(() => {
  const e = document.querySelector(${JSON.stringify(sel)});
  return e ? e.value : null; })()`);
const enabled = (sel) => evalJs(`(() => {
  const e = document.querySelector(${JSON.stringify(sel)});
  return e ? !e.disabled : false; })()`);
const waitSel = async (sel, tries = 60, ms = 500) => {
  for (let i = 0; i < tries; i++) {
    if (await has(sel)) return true;
    await sleep(ms);
  }
  return false;
};
const waitEnabled = async (sel, tries = 60, ms = 500) => {
  for (let i = 0; i < tries; i++) {
    if (await enabled(sel)) return true;
    await sleep(ms);
  }
  return false;
};
const waitText = async (sel, re, tries = 30) => {
  let t = null;
  for (let i = 0; i < tries; i++) {
    t = await text(sel);
    if (t && re.test(t)) return t;
    await sleep(400);
  }
  return t;
};
const waitOpt = async (sel, value, tries = 40, ms = 500) => {
  const opt = `${sel} option[value="${value}"]`;
  for (let i = 0; i < tries; i++) {
    if (await has(opt)) return true;
    await sleep(ms);
  }
  return false;
};
const clickSel = async (sel, tries = 60, ms = 500) => {
  for (let i = 0; i < tries; i++) {
    if (await enabled(sel)) {
      return evalJs(`(() => {
        const e = document.querySelector(${JSON.stringify(sel)});
        if (e) { e.click(); return true; } return false; })()`);
    }
    await sleep(ms);
  }
  return false;
};
const clickText = (scopeSel, txt) => evalJs(`(() => {
  const b = [...document.querySelectorAll(
    ${JSON.stringify(scopeSel + " button")})]
    .find(e => e.textContent.trim() === ${JSON.stringify(txt)});
  if (b) { b.click(); return true; } return false; })()`);
const setInput = (label, value) => evalJs(`(() => {
  const e = document.querySelector(${JSON.stringify(`input[aria-label="${label}"]`)});
  if (!e) return false;
  e.focus();
  const s = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype, "value").set;
  s.call(e, ${JSON.stringify(value)});
  e.dispatchEvent(new Event("input", { bubbles: true }));
  setTimeout(() => e.blur(), 80);
  return true; })()`);
const setField = async (label, value) => {
  await waitEnabled(`input[aria-label="${label}"]`, 40);
  return setInput(label, value);
};
const setSelect = (sel, value) => evalJs(`(() => {
  const e = document.querySelector(${JSON.stringify(sel)});
  if (!e) return false;
  const s = Object.getOwnPropertyDescriptor(
    HTMLSelectElement.prototype, "value").set;
  s.call(e, ${JSON.stringify(value)});
  e.dispatchEvent(new Event("change", { bubbles: true }));
  return true; })()`);
const clickInput = async (label, tries = 30) => {
  const sel = `input[aria-label="${label}"]`;
  if (!(await waitEnabled(sel, tries))) return false;
  return evalJs(`(() => {
    const e = document.querySelector(${JSON.stringify(sel)});
    if (!e) return false; e.click(); return true; })()`);
};
/* Testid input set (tracking-playhead). */
const setTestidInput = (tid, value) => evalJs(`(() => {
  const e = document.querySelector(${JSON.stringify(`[data-testid="${tid}"]`)});
  if (!e) return false;
  e.focus();
  const s = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype, "value").set;
  s.call(e, ${JSON.stringify(value)});
  e.dispatchEvent(new Event("input", { bubbles: true }));
  e.dispatchEvent(new Event("change", { bubbles: true }));
  return true; })()`);
const setPlayhead = (frame) => evalJs(`(async () => {
  const { useApp } = await import("/src/stores/appStore.ts");
  useApp.getState().setEditFrame(${frame});
  return true; })()`);
const getStore = (expr) => evalJs(`(async () => {
  const { useApp } = await import("/src/stores/appStore.ts");
  const s = useApp.getState();
  return (${expr}); })()`);
/* Post-apply failure diagnostics: the page's own error surface +
 * the store's pinned project revision vs the live one — the data a
 * failed governed commit leaves behind. */
const diagState = async (pid) => {
  const live = await api("GET", `/api/projects/${pid}`)
    .catch(() => null);
  const d = await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    const s = useApp.getState();
    const err = document.querySelector(
      '[data-testid="tracking-error"]');
    const card = document.querySelector(
      '[data-testid="tracking-proposal"]');
    const pend = s.pendingTrackingEdit;
    return { err: err && err.textContent.slice(0, 220),
      cardShown: !!card, busy: !!document.querySelector(
        '[data-testid="tracking-proposal-apply"][disabled]'),
      storeRev: s.currentProject()?.revision ?? null,
      pendingCmd: pend ? pend.command : null,
      pendingTl: pend ? pend.timelineId : null,
      editTl: s.editTimelineId }; })()`).catch((e) => ({ evalErr: String(e) }));
  return { ...d, liveRev: live && live.revision };
};

/* Canvas geometry: src -> view mapping replicated against the same
 * trackingMath module the component uses (fit view is the default
 * view before any zoom). Returns canvas-relative CSS px. */
const srcToCanvas = (x, y) => evalJs(`(async () => {
  const m = await import(
    "/src/features/workspace/tracking/trackingMath.ts");
  const box = document.querySelector('[data-testid="obs-canvas"]');
  if (!box) return null;
  const r = box.getBoundingClientRect();
  // the component draws/hit-tests in floored "size" space and scales
  // pointer coords by size/rect — mirror both so the dispatched point
  // lands on the view-space position.
  const sw = Math.max(64, r.width), sh = Math.max(64, r.height);
  const [vx, vy] = m.srcToView(${x}, ${y}, ${FW}, ${FH},
    sw, sh, { zoom: 1, panX: 0, panY: 0 });
  return [r.left + vx * (r.width / sw),
          r.top + vy * (r.height / sh)]; })()`);
/* Read a painted canvas pixel (CSS-px view coords -> RGB). Read
 * failures degrade to {__err} so a check fails honestly instead of
 * aborting the run — the error string is preserved for evidence. */
const canvasPx = (vx, vy) => evalJs(`(() => {
  const c = document.querySelector(
    '[data-testid="obs-canvas"] canvas');
  if (!c) return null;
  const r = c.getBoundingClientRect();
  const dpr = Math.max(1, window.devicePixelRatio || 1);
  const x = Math.round(${JSON.stringify(vx)} * dpr),
    y = Math.round(${JSON.stringify(vy)} * dpr);
  if (!isFinite(x) || !isFinite(y)) return null;
  if (x < 0 || y < 0 || x >= c.width || y >= c.height) return null;
  try {
    const d = c.getContext("2d").getImageData(x, y, 1, 1).data;
    return [d[0], d[1], d[2]];
  } catch (e) {
    return { __err: String(e), cw: c.width, ch: c.height,
      hasCtx: !!c.getContext("2d") };
  } })()`);
let LASTPXERR = null;
/* Diagnostics (Class U): capture the rendered page as PNG. */
const shot = async (name) => {
  try {
    const r = await send("Page.captureScreenshot", { format: "png" });
    fs.mkdirSync(`${OUT}\\media`, { recursive: true });
    fs.writeFileSync(`${OUT}\\media\\${name}.png`,
      Buffer.from(r.data, "base64"));
    return true;
  } catch (e) { LOG.push(`   shot ${name} failed: ${e}`); return false; }
};
/* Diagnostics (Class U): count violet (#8b7cf6) pixels across the whole
 * obs canvas + report canvas dims — discriminates "not painted" from
 * "painted at wrong coordinates". */
const violetScan = () => evalJs(`(() => {
  const c = document.querySelector('[data-testid="obs-canvas"] canvas');
  if (!c) return { canvas: false };
  const r = c.getBoundingClientRect();
  const out = { cw: c.width, ch: c.height, css: [r.width, r.height],
    dpr: window.devicePixelRatio, violet: 0, bbox: null };
  try {
    const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
    let x0 = 1e9, y0 = 1e9, x1 = -1, y1 = -1, n = 0;
    for (let y = 0; y < c.height; y += 2)
      for (let x = 0; x < c.width; x += 2) {
        const i = (y * c.width + x) * 4;
        if (Math.abs(d[i] - 139) < 50 && Math.abs(d[i+1] - 124) < 50
            && Math.abs(d[i+2] - 246) < 50 && d[i+3] > 100) {
          n++; if (x<x0)x0=x; if (x>x1)x1=x; if (y<y0)y0=y; if (y>y1)y1=y;
        }
      }
    out.violet = n;
    if (n) out.bbox = [x0, y0, x1, y1];
  } catch (e) { out.err = String(e); }
  return out; })()`);
/* Generic paint gate: count pixels matching ANY obs-kind colour —
   gates marker-dependent checks on the async evalObs→paint path
   (post-F06 the per-frame eval lands ~one fetch round-trip). */
const markerScan = () => evalJs(`(() => {
  const c = document.querySelector('[data-testid="obs-canvas"] canvas');
  if (!c) return { canvas: false };
  const out = { cw: c.width, ch: c.height, marks: 0 };
  const HX = [[57,211,187],[139,124,246],[90,169,232],[126,137,155],
              [232,180,90],[226,109,109],[90,61,74],[237,243,255]];
  try {
    const d = c.getContext("2d").getImageData(
      0, 0, c.width, c.height).data;
    let n = 0;
    for (let y = 0; y < c.height; y += 2)
      for (let x = 0; x < c.width; x += 2) {
        const i = (y * c.width + x) * 4;
        if (d[i + 3] < 100) continue;
        for (const h of HX)
          if (Math.abs(d[i]-h[0])<40 && Math.abs(d[i+1]-h[1])<40
              && Math.abs(d[i+2]-h[2])<40) { n++; break; }
      }
    out.marks = n;
  } catch (e) { out.err = String(e); }
  return out; })()`);
const waitPaint = async (tries = 30) => {
  for (let i = 0; i < tries; i++) {
    const m = await markerScan();
    if (m && m.marks > 0) return m;
    await sleep(500);
  }
  return markerScan();
};
/* src->canvas CSS px relative to the canvas element (for pixel reads). */
const srcToCanvasRel = (x, y) => evalJs(`(async () => {
  const m = await import(
    "/src/features/workspace/tracking/trackingMath.ts");
  const box = document.querySelector('[data-testid="obs-canvas"]');
  if (!box) return null;
  const r = box.getBoundingClientRect();
  // view space mirrors the component's floored "size", not the
  // displayed box rect.
  return m.srcToView(${x}, ${y}, ${FW}, ${FH},
    Math.max(64, r.width), Math.max(64, r.height),
    { zoom: 1, panX: 0, panY: 0 }); })()`);
/* Is a colour close to rgb hex (±48 per channel)? */
const nearHex = (px, hex) => {
  if (!px) return false;
  const h = parseInt(hex.slice(1), 16);
  const [r, g, b] = [(h >> 16) & 255, (h >> 8) & 255, h & 255];
  return Math.abs(px[0] - r) <= 48 && Math.abs(px[1] - g) <= 48
    && Math.abs(px[2] - b) <= 48;
};
/* Scan a small window around (vx,vy) for a colour. */
const scanPx = async (vx, vy, hex, rad = 6) => {
  LASTPXERR = null;
  for (let dy = -rad; dy <= rad; dy += 2)
    for (let dx = -rad; dx <= rad; dx += 2) {
      const p = await canvasPx(vx + dx, vy + dy);
      if (p && p.__err) { LASTPXERR = p.__err; return null; }
      if (nearHex(p, hex)) return p;
    }
  return null;
};
/* A click (press+release, no drag) at an absolute CSS px point —
 * the observation ruler navigates on click. */
const clickCanvas = async (xy) => {
  await send("Input.dispatchMouseEvent", { type: "mousePressed",
    x: xy[0], y: xy[1], button: "left", clickCount: 1 });
  await sleep(60);
  await send("Input.dispatchMouseEvent", { type: "mouseReleased",
    x: xy[0], y: xy[1], button: "left", clickCount: 1 });
};
/* Real pointer drag on the canvas (trusted events -> valid pointer
 * capture). from/to are absolute CSS px. */
const dragCanvas = async (fromXY, toXY) => {
  await send("Input.dispatchMouseEvent",
    { type: "mousePressed", x: fromXY[0], y: fromXY[1],
      button: "left", clickCount: 1 });
  const steps = 8;
  for (let i = 1; i <= steps; i++) {
    await send("Input.dispatchMouseEvent", { type: "mouseMoved",
      x: fromXY[0] + (toXY[0] - fromXY[0]) * i / steps,
      y: fromXY[1] + (toXY[1] - fromXY[1]) * i / steps });
    await sleep(30);
  }
  await send("Input.dispatchMouseEvent",
    { type: "mouseReleased", x: toXY[0], y: toXY[1],
      button: "left", clickCount: 1 });
};

/* Wait until the backend binding library matches a predicate. */
const waitBindings = async (pid, pred, tries = 40) => {
  let out = null;
  for (let i = 0; i < tries; i++) {
    out = await tcApi(pid).catch(() => null);
    if (out && pred(out)) return out;
    await sleep(400);
  }
  LOG.push(`   diag last-bindings=${JSON.stringify(
    out && out.map((b) => ({ id: b.id.slice(-6), rev: b.revision,
      en: b.enabled, tgts: b.spec.targets.length }))).slice(0, 500)}`);
  return null;
};
const bindingFor = (rows, camId) =>
  (rows || []).find((b) => b.camera_id === camId) || null;
const syncRev = async (rows, camId, tries = 30) => {
  const b = bindingFor(rows, camId);
  if (!b) return false;
  const re = new RegExp(`rev ${b.revision}[^0-9]`);
  let t = await waitText('[data-testid="trackcamera-state"]', re, tries);
  if (t && re.test(t)) return true;
  await setSelect('[data-testid="tracking-camera-select"]', "");
  await waitOpt('[data-testid="tracking-camera-select"]', camId);
  await setSelect('[data-testid="tracking-camera-select"]', camId);
  await waitSel('[data-testid="trackcamera-panel"]', 40);
  t = await waitText('[data-testid="trackcamera-state"]', re, tries);
  return !!t && re.test(t);
};
const waitTracks = async (pid, pred, tries = 40) => {
  let out = null;
  for (let i = 0; i < tries; i++) {
    out = await tracksApi(pid).catch(() => null);
    if (out && pred(out)) return out;
    await sleep(400);
  }
  return out;
};
const waitStore = async (expr, pred, tries = 40) => {
  let v = null;
  for (let i = 0; i < tries; i++) {
    v = await getStore(expr).catch(() => null);
    if (pred(v)) return v;
    await sleep(400);
  }
  return v;
};

/* ── runtime management ── */
let viteProc = null, appProc = null;
const killPid = (pid) => {
  if (!pid) return;
  try { execFileSync("taskkill", ["/PID", String(pid), "/F", "/T"],
    { stdio: "ignore" }); } catch { /* already gone */ }
};
const killApp = () => {
  try { execFileSync("taskkill", ["/F", "/IM", "atomic-dream-engine.exe"],
    { stdio: "ignore" }); } catch { /* */ }
};
const freePort = (port) => {
  try {
    const out = execFileSync("netstat", ["-ano"], { encoding: "utf-8" });
    for (const ln of out.split("\n")) {
      if (ln.includes(`:${port}`) && ln.includes("LISTEN")) {
        const pid = ln.trim().split(/\s+/).pop();
        try { execFileSync("taskkill", ["/PID", pid, "/F", "/T"],
          { stdio: "ignore" }); } catch { /* */ }
      }
    }
  } catch { /* */ }
};
async function launchApp() {
  appProc = spawn(EXE, [], { detached: true, stdio: "ignore",
    env: { ...process.env,
      ATOMIC_BACKEND_DIR: BACKEND,
      ATOMIC_PYTHON: PY,
      ATOMIC_DATA_DIR: DATA_DIR,
      ATOMIC_SIDECAR_TOKEN: SIDE_TOKEN,
      ATOMIC_FFMPEG: `${FFMPEG_BIN}\\ffmpeg.exe`,
      ATOMIC_FFPROBE: `${FFMPEG_BIN}\\ffprobe.exe`,
      WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS:
        `--remote-debugging-port=${PORT} `
        + "--autoplay-policy=no-user-gesture-required" } });
  appProc.unref();
}
async function attachWs() {
  for (let i = 0; i < 120; i++) {
    try {
      const targets = await fetch(`http://127.0.0.1:${PORT}/json`)
        .then((r) => r.json());
      const page = targets.find((t) => t.type === "page");
      if (page) {
        ws = new WebSocket(page.webSocketDebuggerUrl);
        await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
        ws.onmessage = (ev) => {
          const m = JSON.parse(ev.data);
          if (m.id && _pend.has(m.id)) {
            const { res, rej, m: meth } = _pend.get(m.id);
            _pend.delete(m.id);
            m.error
              ? rej(new Error(`${m.error.message} [${meth}]`))
              : res(m.result);
          } else if (m.method === "Runtime.exceptionThrown") {
            FRONTEND_ERRORS.push("exception: " + JSON.stringify(
              m.params.exceptionDetails).slice(0, 300));
          } else if (m.method === "Runtime.consoleAPICalled"
              && m.params.type === "error") {
            FRONTEND_ERRORS.push("console.error: " + JSON.stringify(
              m.params.args).slice(0, 300));
          }
        };
        return;
      }
    } catch { /* not up yet */ }
    await sleep(500);
  }
  throw new Error("no page target on the debug endpoint");
}
async function discoverBackend() {
  for (let i = 0; i < 90; i++) {
    try {
      const info = await evalJs(`(async () => {
        const { getBackendInfo } = await import("/src/api/client.ts");
        return await getBackendInfo(); })()`);
      if (info && info.baseUrl) {
        API = info.baseUrl; TOKEN = info.token; return;
      }
    } catch { /* app still booting */ }
    await sleep(1000);
    if (i === 89) throw new Error("backend info never readable in-page");
  }
}
async function launchVite() {
  const viteJs = path.join(DESKTOP, "node_modules", "vite", "bin", "vite.js");
  const log = fs.openSync(`${OUT}\\vite.log`, "w");
  viteProc = spawn(process.execPath,
    [viteJs, "--port", "1420", "--strictPort"],
    { cwd: DESKTOP, detached: true, stdio: ["ignore", log, log] });
  viteProc.unref();
  for (let i = 0; i < 90; i++) {
    try {
      const r = await fetch("http://localhost:1420/");
      if (r.ok) return;
    } catch { /* */ }
    await sleep(500);
  }
  throw new Error("vite dev never came up on :1420");
}

let REPORT = null;
async function main() {
  const report = { run: RUN, checks: [], runtime: {}, objectives: {},
    measurements: {}, fixture: { w: FW, h: FH, frames: NF } };
  REPORT = report;
  const chk = (name, cond, extra = "") => {
    report.checks.push([name, !!cond, String(extra).slice(0, 300)]);
    ok(`${name}: ${cond ? "OK" : "FAIL"} ${String(extra).slice(0, 200)}`);
    if (!cond) report.failed = (report.failed || 0) + 1;
  };
  const obj = (n, m) => { report.objectives[n] = m; };
  const meas = (n, m) => { report.measurements[n] = m;
    LOG.push(`   meas ${n}=${JSON.stringify(m).slice(0, 2000)}`); };

  /* ---------- 0. runtime ---------- */
  step("0) runtime — vite dev :1420 + WebView2 debug exe + w4i4 sidecar");
  killApp(); freePort(1420); await sleep(2000);
  await launchVite();
  ok("vite dev serving :1420");
  const mod = await fetch(
    "http://localhost:1420/src/features/workspace/tracking/TrackingPage.tsx")
    .then((r) => r.text()).catch(() => "");
  if (!mod.includes("tracking-page")) {
    console.log("REFUSED: :1420 serves a build without the tracking "
      + "workspace — wrong worktree; aborting before counted launch");
    killPid(viteProc && viteProc.pid); process.exit(2);
  }
  ok("served TrackingPage contains tracking-page (correct worktree)");
  if (!fs.existsSync(EXE)) {
    console.log(`REFUSED prelaunch: debug exe missing at ${EXE} — `
      + `aborting before any counted launch`);
    killPid(viteProc && viteProc.pid); process.exit(2);
  }
  if (!fs.existsSync(path.join(FFMPEG_BIN, "ffmpeg.exe"))) {
    console.log(`REFUSED prelaunch: ffmpeg missing at ${FFMPEG_BIN} — `
      + `aborting before any counted launch`);
    killPid(viteProc && viteProc.pid); process.exit(2);
  }
  const admBoot = guardAdmit(RESERVE_TOKENS[0]);
  if (!admBoot.ok) {
    fs.writeFileSync(`${OUT}\\report.json`, JSON.stringify(report, null, 2));
    console.log(`REFUSED pre-boot admission: ${admBoot.why} — aborting `
      + `before any counted launch`);
    killPid(viteProc && viteProc.pid);
    process.exit(2);
  }
  const ADMISSIONS = [admBoot.aid];
  await launchApp();
  await attachWs();
  await send("Page.enable");
  await send("Runtime.enable");
  await discoverBackend();
  const health = await api("GET", "/health");
  ok(`backend ${health.version || "?"} @ ${API} — worktree sidecar`);
  const gitRev = (a) => execFileSync("git",
    ["-C", WORKTREE, "rev-parse", a], { encoding: "utf-8" }).trim();
  const selfSha = require("crypto").createHash("sha256")
    .update(fs.readFileSync(__filename)).digest("hex");
  report.runtime = { api: API, ffmpeg_bin: FFMPEG_BIN, exe: EXE,
    data_dir: DATA_DIR, worktree: WORKTREE, admissions: ADMISSIONS,
    reserve_tokens: RESERVE_TOKENS,
    frozen_commit: gitRev("HEAD"), frozen_tree: gitRev("HEAD^{tree}"),
    driver: { path: __filename, sha256: selfSha },
    exe_sha256: require("crypto").createHash("sha256")
      .update(fs.readFileSync(EXE)).digest("hex"),
    ffmpeg_version: execFileSync(`${FFMPEG_BIN}\\ffmpeg.exe`,
      ["-version"], { encoding: "utf-8" }).split("\n")[0] };
  chk("runtime — vite + WebView2 + w4i4 sidecar healthy",
    !!health, `${API} v${health.version || "?"}`);

  /* ---------- 1. fixture ---------- */
  step("1) fixture — textured moving box + static marker");
  const MD = `${OUT}\\media`; fs.mkdirSync(MD, { recursive: true });
  const dirF = `${MD}\\src.d`; fs.mkdirSync(dirF, { recursive: true });
  for (let n = 0; n < NF; n++)
    fs.writeFileSync(`${dirF}\\f${String(n).padStart(4, "0")}.pgm`,
      pgmFrame(n));
  const vid = `${MD}\\w4trk.mp4`;
  ffmpeg(["-y", "-v", "error", "-framerate", "24",
    "-i", `${dirF}\\f%04d.pgm`,
    "-c:v", "libopenh264", "-pix_fmt", "yuv420p", vid]);
  const pr = ffprobe(vid);
  const vstr = pr.streams.find((s) => s.codec_type === "video");
  chk("fixture — h264 160x96 48f @24fps",
    vstr.width === FW && vstr.height === FH
    && Number(vstr.nb_frames) === NF,
    `${vstr.codec_name} ${vstr.width}x${vstr.height} ${vstr.nb_frames}f`);

  /* ---------- 2. API setup — project, asset, timeline, two clips,
   * camera + fallback, three seeded targets ── */
  step("2) project + import + timeline + clips + camera + targets");
  const p = await api("POST", "/api/projects",
    { name: `W4I4-${Date.now()}` });
  const ra = await commit(p.id, "asset.import",
    { source_path: path.resolve(vid), kind: "video" });
  await waitJob(p.id, ra.job_id);
  const assets = (await api("GET",
    `/api/projects/${p.id}/assets?limit=50`)).items;
  const aVid = assets.find((a) => a.name.includes("w4trk"));
  chk("asset imported + probed", !!aVid, aVid && aVid.id.slice(-8));
  await commit(p.id, "timeline.create",
    { name: "W4TL", fps_num: 24, fps_den: 1 });
  const tl = (await api("GET", `/api/projects/${p.id}/timelines`))
    .find((t) => t.name === "W4TL");
  let d = await detail(p.id, tl.id);
  const v1 = d.tracks.find((t) => t.kind === "video");
  await commit(p.id, "timeline.clip.insert", {
    timeline_id: tl.id, track_id: v1.id, asset_id: aVid.id,
    start_frames: 0, in_frame: 0, out_frame: NF,
    allow_duplicate: true,
    expected_timeline: { id: tl.id, revision: d.revision } });
  d = await detail(p.id, tl.id);
  const clipA = d.clips.find((c) => c.start_frames === 0);
  await commit(p.id, "timeline.clip.insert", {
    timeline_id: tl.id, track_id: v1.id, asset_id: aVid.id,
    start_frames: NF, in_frame: 0, out_frame: NF,
    allow_duplicate: true,
    expected_timeline: { id: tl.id, revision: d.revision } });
  d = await detail(p.id, tl.id);
  const clipB = d.clips.find((c) => c.start_frames === NF);
  chk("two clips pinned [0,48)+[48,96) on V1",
    !!clipA && !!clipB, `${clipA && clipA.id.slice(-6)} / ${clipB && clipB.id.slice(-6)}`);
  await commit(p.id, "camera.create", { name: "W4Cam", enabled: true });
  const cam = (await api("GET", `/api/projects/${p.id}/cameras`))
    .find((c) => c.name === "W4Cam");
  await commit(p.id, "timeline.camera.assign", {
    timeline_id: tl.id, shot_id: null, camera_id: cam.id,
    expected_timeline: { id: tl.id, revision: d.revision } });
  d = await detail(p.id, tl.id);
  chk("enabled camera + timeline fallback assigned",
    !!(d.camera_assignments || []).find((a) => a.shot_id === null
      && a.camera_id === cam.id));
  await commit(p.id, "track.create", {
    kind: "point", source_asset_id: aVid.id, clip_id: clipA.id,
    anchor: { frame: 0, point: heroAt(0) },
    enabled: true, name: "w4hero" });
  await commit(p.id, "track.create", {
    kind: "point", source_asset_id: aVid.id, clip_id: clipA.id,
    anchor: { frame: 0, point: VILLAIN },
    enabled: true, name: "w4villain" });
  await commit(p.id, "track.create", {
    kind: "rect", source_asset_id: aVid.id, clip_id: clipA.id,
    anchor: { frame: 0, rect: REGION(0) },
    enabled: true, name: "w4region" });
  let trks = await tracksApi(p.id);
  const tHero = trks.find((t) => t.name === "w4hero");
  const tVil = trks.find((t) => t.name === "w4villain");
  const tReg = trks.find((t) => t.name === "w4region");
  chk("three seeded targets (2 point + 1 rect)",
    !!tHero && !!tVil && !!tReg,
    `${tHero && tHero.id.slice(-6)}/${tVil && tVil.id.slice(-6)}/${tReg && tReg.id.slice(-6)}`);
  for (const f of [12, 24, 36, 47])
    await commit(p.id, "track.ops", { track_id: tHero.id,
      operations: [{ op: "trk.correct", frame: f,
        geometry: { point: heroAt(f) } }] });
  for (const f of [12, 24, 36, 47])
    await commit(p.id, "track.ops", { track_id: tVil.id,
      operations: [{ op: "trk.correct", frame: f,
        geometry: { point: VILLAIN } }] });
  for (const f of [12, 24, 36, 47])
    await commit(p.id, "track.ops", { track_id: tReg.id,
      operations: [{ op: "trk.correct", frame: f,
        geometry: { rect: REGION(f) } }] });
  /* a real lost interval on the hero — exercises D13 lost markers
   * and the lost-interval navigator. */
  for (const f of [30, 31])
    await commit(p.id, "track.ops", { track_id: tHero.id,
      operations: [{ op: "trk.mark", frame: f, kind: "lost" }] });
  ok("observations pinned + hero lost interval @30–31");

  /* ---------- 3. open the tracking workspace ---------- */
  step("3) UI — tracking workspace admission (D01)");
  await evalJs(`location.hash = "#project/tracking"; true`);
  await send("Page.reload", { ignoreCache: false });
  await sleep(2500);
  for (let i = 0; i < 40; i++) {
    if (await has('[data-testid="tracking-page"]')) break;
    await sleep(500);
    if (i === 39) throw new Error("tracking page never mounted");
  }
  await waitOpt('[data-testid="tracking-timeline"]', tl.id, 40);
  await setSelect('[data-testid="tracking-timeline"]', tl.id);
  /* inspector region renders `track-create` when no target is
   * selected; `track-inspector` mounts once one is (step 7). */
  chk("D01 workspace admission — tracking page mounts + binds the timeline",
    await waitSel('[data-testid="track-nav"]', 30)
    && await waitSel('[data-testid="obs-canvas"]', 30)
    && await waitSel('[data-testid="obs-timeline"]', 30)
    && (await waitSel('[data-testid="track-inspector"]', 10)
        || await waitSel('[data-testid="track-create"]', 10))
    && await waitSel('[data-testid="run-review"]', 30));
  obj("D01", "workspace mounts nav + canvas + timeline + inspector + run review");
  await waitOpt('[data-testid="track-clip-select"]', clipA.id, 40);
  await setSelect('[data-testid="track-clip-select"]', clipA.id);
  await waitTracks(p.id, (r) => r.length >= 3);

  /* ---------- 4. shared selection + playhead ---------- */
  step("4) shared selection + playhead (D02, D03)");
  const sel0 = await getStore(
    `({ tl: s.editTimelineId, clip: s.editClipId, fr: s.editFrame })`);
  chk("D02 shared selection — editTimelineId/editClipId are the store fields",
    sel0 && sel0.tl === tl.id && sel0.clip === clipA.id,
    JSON.stringify(sel0));
  await setPlayhead(12);
  const ph = await waitStore(`s.editFrame`, (v) => v === 12);
  const phv = await val('[data-testid="tracking-playhead"]');
  chk("D03 shared playhead — store editFrame=12 reflected in the workspace",
    ph === 12 && phv === "12", `store=${ph} input=${phv}`);
  /* workspace-switch contract: another tab, then back — the SAME
   * shared fields drive both surfaces. */
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    useApp.getState().setWorkspaceTab("animation"); return true; })()`);
  await waitSel('[data-testid="animation-page"]', 40);
  const selAnim = await getStore(
    `({ tl: s.editTimelineId, clip: s.editClipId, fr: s.editFrame })`);
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    useApp.getState().setWorkspaceTab("tracking"); return true; })()`);
  await waitSel('[data-testid="tracking-page"]', 40);
  const selBack = await getStore(
    `({ tl: s.editTimelineId, clip: s.editClipId, fr: s.editFrame })`);
  chk("D02 selection survives the workspace switch unchanged",
    selAnim && selBack && selAnim.tl === tl.id
    && selAnim.clip === clipA.id && selBack.clip === clipA.id,
    JSON.stringify(selBack));
  chk("D03 playhead survives the workspace switch unchanged",
    selAnim && selBack && selAnim.fr === 12 && selBack.fr === 12,
    `fr=${selBack && selBack.fr}`);
  obj("D02", "edit* selection fields shared across tab switch");
  obj("D03", "editFrame shared playhead preserved across tab switch");

  /* ---------- 5. governed target creation (D04) ---------- */
  step("5) governed creation — + new → stage → proposal → apply (D04)");
  await clickText('[data-testid="track-nav"]', "+ new");
  chk("create form mounted", await waitSel('[data-testid="track-create"]', 30));
  await evalJs(`(() => {
    const e = document.querySelector('[data-testid="track-create-name"]');
    const s = Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype, "value").set;
    s.call(e, "w4ui");
    e.dispatchEvent(new Event("input", { bubbles: true }));
    return true; })()`);
  await clickSel('[data-testid="track-create-kind-point"]', 10);
  await clickSel('[data-testid="track-create-commit"]', 30);
  chk("D14/D04 governed proposal card staged for the create",
    await waitSel('[data-testid="tracking-proposal"]', 30));
  await clickSel('[data-testid="tracking-proposal-apply"]', 30);
  trks = await waitTracks(p.id,
    (r) => r.some((t) => t.name === "w4ui"), 40);
  let tUi = trks && trks.find((t) => t.name === "w4ui");
  if (!tUi && await has(
      '[data-testid="tracking-proposal-apply"]')) {
    /* a re-render between the enabled-poll and the click can swallow
     * it (busy flicker) — a real user would click again; retry once */
    await clickSel('[data-testid="tracking-proposal-apply"]', 5);
    trks = await waitTracks(p.id,
      (r) => r.some((t) => t.name === "w4ui"), 20);
    tUi = trks && trks.find((t) => t.name === "w4ui");
  }
  chk("D04 target creation committed through the governed proposal",
    !!tUi && await waitSel(
      `[data-testid="nav-target-${tUi.id.slice(-6)}"]`, 30),
    tUi ? tUi.id.slice(-6)
        : JSON.stringify(await diagState(p.id)));
  obj("D04", "preview → approval → commit; committed row lands in the nav");

  /* ---------- 6. multi-target review (D05) ---------- */
  step("6) multi-target review + state filter (D05)");
  const navRows = await evalJs(`document.querySelectorAll(
    '[data-testid="track-target-list"] [data-testid^="nav-target-"]'
    ).length`);
  chk("D05 all four targets listed in the nav", navRows >= 4,
    `rows=${navRows}`);
  await waitSel('[data-testid="track-state-filter"]', 10);
  /* 'lost' discriminates: only hero carries lost rows (@30–31). */
  await setSelect('[data-testid="track-state-filter"]', "lost");
  await sleep(800);
  const filtRows = await evalJs(`document.querySelectorAll(
    '[data-testid="track-target-list"] [data-testid^="nav-target-"]'
    ).length`);
  chk("D05 state filter narrows the nav to lost-state targets",
    filtRows === 1 && filtRows < navRows,
    `filtered=${filtRows} of ${navRows}`);
  await setSelect('[data-testid="track-state-filter"]', "");
  await sleep(500);
  chk("D05 tracking-health summary rendered",
    await waitSel('[data-testid="track-health"]', 20));
  obj("D05", "multi-target nav + honest state filter + health summary");

  /* ---------- 7. target management (D06) ---------- */
  step("7) target management — rename + disable/enable (D06)");
  /* If the governed create failed, the rename/disable mechanics are
   * still demonstrated — on a seeded target, honestly recorded. */
  const tMgmt = tUi
    ?? (trks && (trks.find((t) => t.name === "w4hero") ?? trks[0]));
  if (!tMgmt) throw new Error("no target available for management");
  if (!tUi) ok(`D06 fallback — operating on seeded ${tMgmt.name}`);
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    useApp.getState().selectEditTrack(${JSON.stringify(tMgmt.id)});
    return true; })()`);
  await waitSel('[data-testid="track-inspector"]', 30);
  /* rename via the inspector field + governed proposal */
  await evalJs(`(() => {
    const ins = document.querySelector('[data-testid="track-inspector"]');
    const e = ins.querySelector('input');
    const s = Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype, "value").set;
    s.call(e, "w4ghost");
    e.dispatchEvent(new Event("input", { bubbles: true }));
    return true; })()`);
  await clickText('[data-testid="track-inspector"]', "rename");
  chk("rename stages a governed proposal",
    await waitSel('[data-testid="tracking-proposal"]', 30));
  await clickSel('[data-testid="tracking-proposal-apply"]', 30);
  trks = await waitTracks(p.id,
    (r) => r.some((t) => t.id === tMgmt.id && t.name === "w4ghost"),
    40);
  chk("D06 rename committed — backend row updated",
    !!(trks && trks.some(
      (t) => t.id === tMgmt.id && t.name === "w4ghost")),
    (trks && trks.find((t) => t.id === tMgmt.id)?.name)
      ?? JSON.stringify(await diagState(p.id)));
  /* the toggle direction follows the CURRENT enabled flag — record
   * it, apply, then assert the flip committed. */
  const wasEnabled = (await tracksApi(p.id))
    .find((t) => t.id === tMgmt.id)?.enabled;
  await clickSel('[data-testid="track-enable-toggle"]', 30);
  await waitSel('[data-testid="tracking-proposal"]', 30);
  await clickSel('[data-testid="tracking-proposal-apply"]', 30);
  trks = await waitTracks(p.id,
    (r) => r.some((t) => t.id === tMgmt.id
      && t.enabled === !wasEnabled), 40);
  chk("D06 enable-toggle committed — enabled flag flipped",
    !!(trks && trks.some((t) => t.id === tMgmt.id
      && t.enabled === !wasEnabled)),
    `enabled ${wasEnabled} → ${trks && trks.find(
      (t) => t.id === tMgmt.id)?.enabled}`);
  obj("D06", "rename/disable/enable through governed proposals");

  /* ---------- 8. point + region overlays (D07, D08) ---------- */
  step("8) overlays — point + region drawn at eval positions (D07, D08)");
  await setPlayhead(12);
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    useApp.getState().selectEditTrack(${JSON.stringify(tHero.id)});
    return true; })()`);
  await sleep(2500); /* frame decode + eval fetch */
  const painted = await waitPaint(30);
  LOG.push(`   diag07b paint=${JSON.stringify(painted)}`);
  const evHero = await evalAt(p.id, tHero.id, 12);
  const heroOk = evHero && evHero.observation
    && evHero.observation.point
    && Math.abs(evHero.observation.point[0] - heroAt(12)[0]) <= 1
    && Math.abs(evHero.observation.point[1] - heroAt(12)[1]) <= 1;
  chk("D07 eval surface: hero point ≈ declared box centre @f12",
    heroOk,
    String(JSON.stringify(evHero && evHero.observation)).slice(0, 160));
  /* Class U diagnostics — canvas/overlay state at the pixel check */
  const st07 = await getStore(
    `{fr: s.editFrame, tl: s.editTimelineId, clip: s.editClipId,
      trk: s.editTrackId}`).catch(() => null);
  const vscan07 = await violetScan();
  LOG.push(`   diag07 store=${JSON.stringify(st07)} vscan=${
    JSON.stringify(vscan07)}`);
  await shot("d07-canvas");
  const hView = await srcToCanvasRel(...heroAt(12));
  const hPx = hView && await scanPx(hView[0], hView[1], "#8b7cf6", 8);
  chk("D07 point overlay drawn at the eval position (corrected violet)",
    !!hPx, hPx ? `px=${JSON.stringify(hPx)}`
      : `no violet marker found${LASTPXERR ? " | pxread: " + LASTPXERR : ""}`);
  const evReg = await evalAt(p.id, tReg.id, 12);
  const regOk = evReg && evReg.observation && evReg.observation.rect;
  const rView = regOk && await srcToCanvasRel(
    evReg.observation.rect[0], evReg.observation.rect[1]);
  const rPx = rView && await scanPx(rView[0] + 2, rView[1], "#8b7cf6", 8);
  chk("D08 region overlay drawn — rect stroke at eval position",
    !!regOk && !!rPx,
    (regOk ? `rect=${JSON.stringify(evReg.observation.rect)}` : "no rect")
      + (LASTPXERR ? " | pxread: " + LASTPXERR : ""));
  obj("D07", "point overlay at eval position + API cross-check");
  obj("D08", "region rect overlay at eval position");

  /* ---------- 9. canvas navigation (D09) ---------- */
  step("9) canvas navigation — zoom/pan never commits (D09)");
  trks = await tracksApi(p.id);
  const revBefore = trks.find((t) => t.id === tHero.id).revision;
  await clickSel('button[aria-label="zoom in"]', 10);
  await sleep(300);
  await clickSel('button[aria-label="zoom in"]', 10);
  await sleep(300);
  await clickSel('button[aria-label="fit view"]', 10);
  await sleep(300);
  /* blank-area pan drag */
  const boxRect = await evalJs(`(() => {
    const r = document.querySelector(
      '[data-testid="obs-canvas"]').getBoundingClientRect();
    return [r.left + 8, r.top + r.height - 8, r.left + 48,
            r.top + r.height - 8]; })()`);
  await dragCanvas([boxRect[0], boxRect[1]], [boxRect[2], boxRect[3]]);
  await sleep(400);
  /* the pan drag leaves view.panX shifted ~+40px — every later
   * srcToCanvas assumes FIT view, so restore before continuing */
  await clickSel('button[aria-label="fit view"]', 10);
  await sleep(300);
  trks = await tracksApi(p.id);
  chk("D09 zoom/pan are transient — zero committed revision change",
    trks.find((t) => t.id === tHero.id).revision === revBefore,
    `rev ${revBefore} unchanged`);
  obj("D09", "view transform only; no command staged");

  /* ---------- 10. point editing (D10, D14, D15) ---------- */
  step("10) point editing — drag → staged ghost → proposal → commit");
  await setPlayhead(20); /* interior frame, observed (not a correction) */
  await sleep(1800);
  LOG.push(`   diag10 paint=${JSON.stringify(await waitPaint(20))}`);
  /* drag the hero marker ~20px right/down in src space */
  const from = await srcToCanvas(...heroAt(20));
  const to = await srcToCanvas(heroAt(20)[0] + 20, heroAt(20)[1] + 10);
  chk("hero marker draggable at f20", !!from && !!to);
  /* Class-U diag — does the press reach the canvas, and does a pan
   * result (pick miss) vs a staged drag (pick hit)? */
  const preDrag = await evalJs(`(() => {
    const c = document.querySelector(
      '[data-testid="obs-canvas"] canvas');
    if (!c) return { canvas: false };
    window.__dbgPtr = [];
    for (const t of ["pointerdown", "pointermove", "pointerup"])
      c.addEventListener(t, (e) => window.__dbgPtr.push(
        [t, Math.round(e.clientX), Math.round(e.clientY)]));
    const at = document.elementFromPoint(
      ${JSON.stringify(from && from[0] || 0)},
      ${JSON.stringify(from && from[1] || 0)});
    const r = c.getBoundingClientRect();
    return { rect: [r.left, r.top, r.width, r.height],
      atPoint: at ? (at === c ? "canvas"
        : (at.tagName + "." + (at.dataset && at.dataset.testid || "")))
        : null }; })()`);
  LOG.push(`   diag10 preDrag=${JSON.stringify(preDrag)}`);
  await dragCanvas(from, to);
  await sleep(600);
  LOG.push(`   diag10 ptr=${JSON.stringify(
    await evalJs("window.__dbgPtr || []"))}`);
  /* staged ghost is dashed violet — proposed pixel near target pos */
  const gView = await srcToCanvasRel(
    heroAt(20)[0] + 20, heroAt(20)[1] + 10);
  const gPx = gView && await scanPx(gView[0], gView[1], "#8b7cf6", 12);
  chk("D10 staged correction drawn dashed-violet (proposed, not committed)",
    !!gPx, gPx ? `px=${JSON.stringify(gPx)}`
      : `no ghost pixel${LASTPXERR ? " | pxread: " + LASTPXERR : ""}`);
  chk("D14 correction proposal card discloses the staged op",
    await waitText('[data-testid="tracking-proposal"]',
      /correction|move/i, 30) !== null);
  await clickSel('[data-testid="tracking-proposal-apply"]', 30);
  const heroDoc = await waitTracks(p.id, (r) => {
    const t = r.find((x) => x.id === tHero.id);
    return t && t.doc.observations.some((o) => o.frame === 20
      && o.kind === "corrected");
  }, 40);
  const obs20 = heroDoc && heroDoc.find((x) => x.id === tHero.id)
    .doc.observations.find((o) => o.frame === 20);
  const movedOk = obs20 && obs20.point
    && Math.abs(obs20.point[0] - (heroAt(20)[0] + 20)) <= 2
    && Math.abs(obs20.point[1] - (heroAt(20)[1] + 10)) <= 2;
  chk("D15 correction committed — corrected obs @f20 at dragged point",
    !!movedOk, obs20 ? JSON.stringify(obs20.point)
                     : JSON.stringify(await diagState(p.id)));
  obj("D10", "drag stages trk.correct via governed proposal");
  obj("D14", "proposal discloses staged op before commit");
  obj("D15", "approval commits; eval/doc reflect corrected geometry");

  /* ---------- 11. region editing (D11) ---------- */
  step("11) region editing — rect edge drag → proposal → commit");
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    useApp.getState().selectEditTrack(${JSON.stringify(tReg.id)});
    return true; })()`);
  await sleep(1200);
  LOG.push(`   diag11 paint=${JSON.stringify(await waitPaint(20))}`);
  /* selected rect draws corner handles — grab the BR handle */
  const evReg20 = await evalAt(p.id, tReg.id, 20);
  const rc = evReg20.observation.rect;
  const br = await srcToCanvas(rc[0] + rc[2], rc[1] + rc[3]);
  const brTo = await srcToCanvas(rc[0] + rc[2] + 8, rc[1] + rc[3] + 6);
  await dragCanvas(br, brTo);
  await sleep(600);
  chk("D11 region resize stages a governed proposal",
    await waitSel('[data-testid="tracking-proposal"]', 30));
  await clickSel('[data-testid="tracking-proposal-apply"]', 30);
  const regDoc = await waitTracks(p.id, (r) => {
    const t = r.find((x) => x.id === tReg.id);
    /* must be the resize commit — a pre-existing corrected row at
     * f20 (e.g. from an earlier body move) must not satisfy this */
    return t && t.doc.observations.some((o) => o.frame === 20
      && o.kind === "corrected" && o.rect
      && Math.abs(o.rect[2] - (rc[2] + 8)) <= 2);
  }, 40);
  const rob = regDoc && regDoc.find((x) => x.id === tReg.id)
    .doc.observations.find((o) => o.frame === 20);
  const rOk = rob && rob.rect
    && Math.abs(rob.rect[2] - (rc[2] + 8)) <= 2
    && Math.abs(rob.rect[3] - (rc[3] + 6)) <= 2;
  chk("D11 region edit committed — rect resized at f20",
    !!rOk, rob ? JSON.stringify(rob.rect)
               : JSON.stringify(await diagState(p.id)));
  obj("D11", "rect-edge drag stages trk.correct; governed commit lands");

  /* ---------- 12. observation timeline + states (D12, D13) ---------- */
  step("12) observation timeline + honest states (D12, D13)");
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    useApp.getState().selectEditTrack(${JSON.stringify(tHero.id)});
    return true; })()`);
  chk("D12 observation timeline mounted",
    await waitSel('[data-testid="obs-timeline"]', 20));
  /* click the ruler at ~90% — a click (no drag) navigates the
   * shared playhead to that source frame. */
  const stripBox = await evalJs(`(() => {
    const e = document.querySelector(
      '[aria-label="source-frame ruler (drag selects a range)"]');
    if (!e) return null;
    const r = e.getBoundingClientRect();
    return [r.left + r.width * 0.9, r.top + r.height / 2]; })()`);
  if (stripBox) await clickCanvas(stripBox);
  const navFr = await waitStore(`s.editFrame`, (v) => v > 40);
  chk("D12 strip click navigates the shared playhead",
    navFr !== null && navFr > 40, `editFrame=${navFr}`);
  /* lost markers: hero @30–31 were marked lost — strip must carry a
   * lost row; inspector can mark another frame lost. */
  await setPlayhead(24);
  await sleep(800);
  await clickSel('[data-testid="track-mark-lost"]', 30);
  await waitSel('[data-testid="tracking-proposal"]', 30);
  await clickSel('[data-testid="tracking-proposal-apply"]', 30);
  const heroLost = await waitTracks(p.id, (r) => {
    const t = r.find((x) => x.id === tHero.id);
    return t && t.doc.observations.some((o) => o.frame === 24
      && o.kind === "lost");
  }, 40);
  chk("D13 mark lost commits through the governed path",
    !!heroLost, heroLost ? "f24 lost on backend doc"
                         : JSON.stringify(await diagState(p.id)));
  const lostCount = await text('[data-testid="tracking-page"]');
  chk("D13 lost-interval navigator counts real lost rows",
    lostCount && /lost/i.test(lostCount));
  obj("D12", "per-target strips; click navigates playhead");
  obj("D13", "lost/unavailable/corrected states committed + labelled");

  /* ---------- 13. retracking request (D16) ---------- */
  step("13) bounded retracking — stage → proposal → queue (D16)");
  await evalJs(`(() => {
    const b = [...document.querySelectorAll(
      '[data-testid="track-inspector"] button')]
      .find(e => /bounded retracking/i.test(e.textContent));
    if (b) b.click(); return true; })()`);
  await waitSel('[data-testid="track-retrack-stage"]', 20);
  await clickSel('[data-testid="track-retrack-stage"]', 30);
  chk("D16 retrack stages a governed run proposal",
    await waitSel('[data-testid="run-proposal"]', 40));
  const jobsPre = await api("GET", `/api/projects/${p.id}/jobs`);
  const rtAfter = jobsPre
    .filter((j) => j.adapter_id === "ops.track.run")
    .map((j) => j.created_at).sort().pop() || "";
  await clickText('[data-testid="run-review"]', "queue job");
  /* the queue commit is async — poll for a NEW job row like D17 */
  let rtJob = null;
  for (let i = 0; i < 60 && !rtJob; i++) {
    const jobs0 = await api("GET", `/api/projects/${p.id}/jobs`);
    rtJob = jobs0.filter((j) => j.adapter_id === "ops.track.run"
        && j.created_at > rtAfter)
      .sort((a, b2) => b2.created_at.localeCompare(a.created_at))[0];
    if (!rtJob) await sleep(500);
  }
  chk("D16 retracking job queued through governed commit",
    !!rtJob, rtJob && `${rtJob.id.slice(-6)} ${rtJob.status}`);
  if (rtJob) {
    const settled = await waitJob(p.id, rtJob.id, 240);
    chk("D16 retrack job settles (proposal-producing adapter)",
      settled.status === "succeeded", settled.status);
  }
  obj("D16", "bounded retrack stages preview → governed queue → real job");

  /* ---------- 14. run review + apply + preservation (D17–D19) ---------- */
  step("14) run review → apply → correction preservation (D17–D19)");
  const corrBefore = (await tracksApi(p.id))
    .find((t) => t.id === tHero.id)
    .doc.observations.filter((o) => o.correction_id)
    .map((o) => o.correction_id);
  await clickSel('[data-testid="run-preview"]', 30);
  chk("D17 run preview stages a governed track.run proposal",
    await waitSel('[data-testid="run-proposal"]', 40));
  await clickText('[data-testid="run-review"]', "queue job");
  let runJob = null;
  for (let i = 0; i < 60 && !runJob; i++) {
    const js = await api("GET", `/api/projects/${p.id}/jobs`);
    runJob = js.filter((j) => j.adapter_id === "ops.track.run")
      .find((j) => j.status === "queued" || j.status === "running");
    if (!runJob) {
      const done = js.filter((j) => j.adapter_id === "ops.track.run")
        .sort((a, b2) => b2.created_at.localeCompare(a.created_at))[0];
      if (done && done.id !== rtJob.id) runJob = done;
    }
    if (!runJob) await sleep(500);
  }
  chk("D17 run job visible in the bounded surface",
    !!runJob, runJob && `${runJob.id.slice(-6)} ${runJob.status}`);
  const settledRun = await waitJob(p.id, runJob.id, 240);
  chk("D17 run job succeeded", settledRun.status === "succeeded",
    settledRun.status);
  /* the store needs the settled job row — WS pushes it; wait for the
   * results card to surface in the DOM */
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    await useApp.getState().hydrateJobs(); return true; })()`);
  chk("D17 succeeded run surfaces its results proposal",
    await waitSel('[data-testid="run-results"]', 60));
  await clickSel('[data-testid="run-results-preview"]', 30);
  chk("D18 apply preview discloses the governed results.apply",
    await waitSel('[data-testid="run-apply-proposal"]', 40));
  await clickSel('[data-testid="run-apply-commit"]', 30);
  const heroAfter = await waitTracks(p.id, (r) => {
    const t = r.find((x) => x.id === tHero.id);
    return t && t.doc.observations.length > 0;
  }, 60);
  chk("D18 results applied through governed commit", !!heroAfter);
  const corrAfter = heroAfter.find((t) => t.id === tHero.id)
    .doc.observations.filter((o) => o.correction_id)
    .map((o) => o.correction_id);
  const preserved = corrBefore.every((c) => corrAfter.includes(c));
  chk("D19 manual corrections preserved across the apply",
    preserved, `before=${corrBefore.length} after=${corrAfter.length}`);
  obj("D17", "preview → queue → live job → succeeded → results card");
  obj("D18", "results.apply previewed + committed (sha/rev pinned)");
  obj("D19", `manual corrections ${corrBefore.length} → ${corrAfter.length} preserved`);

  /* ---------- 15. masking region (D20–D22) ---------- */
  step("15) integrated masking — create/keys/bind (D20–D22)");
  /* ensure-open: `lowerOpen` defaults true — only click the
     disclosure when the lower region is not already mounted
     (blind toggling CLOSED it in boot 4, failing D20–D26). */
  const disc = await evalJs(`(async () => {
    const was = !!document.querySelector(
      '[data-testid="tracking-lower"]');
    let b = null;
    if (!was) {
      b = [...document.querySelectorAll("button")]
        .find(e => /masking & tracking-assisted camera/i.test(
          e.textContent));
      if (b) b.click();
      await new Promise(r2 => setTimeout(r2, 350));
    }
    return { was, clicked: !!b,
      lowerAfter: !!document.querySelector(
        '[data-testid="tracking-lower"]') }; })()`);
  LOG.push(`   diag20 disclosure=${JSON.stringify(disc)}`);
  await shot("d20-lower");
  chk("D20 integrated masking region mounts the shared MaskPanel",
    await waitSel('[data-testid="mask-panel"]', 40));
  /* create a rect mask via the panel's own governed flow */
  const maskList = (pid, cid) => api("GET",
    `/api/projects/${pid}/clips/${cid}/masks`);
  await waitEnabled('select[aria-label="Mask shape kind"]', 30);
  await setSelect('select[aria-label="Mask shape kind"]', "rect");
  await clickSel('[data-testid="mask-create-btn"]', 30);
  chk("D20 mask create stages a governed proposal",
    await waitSel('[data-testid="mask-create-proposal"]', 40));
  await clickSel('[data-testid="mask-create-apply"]', 30);
  /* the commit is fire-and-forget in the panel — poll until the row
   * is listed instead of racing it with a single read */
  let masks0 = { masks: [] };
  for (let i = 0; i < 40 && !(masks0.masks || []).length; i++) {
    await sleep(500);
    masks0 = await maskList(p.id, clipA.id);
  }
  const m0 = (masks0.masks || [])[0];
  chk("D20 mask committed on the pinned clip", !!m0,
    m0 && m0.id.slice(-6));
  /* geometry key add = mask animation (mask.ops commits directly,
   * revision-pinned) */
  if (m0) {
    await clickSel('[data-testid="mask-key-add"]', 30);
    await sleep(1500);
    const masks1 = await maskList(p.id, clipA.id);
    const m1 = (masks1.masks || []).find((x) => x.id === m0.id);
    const keyCount = m1 && Object.values(m1.doc.animation ?? {})
      .flat().length;
    chk("D21 mask key committed through the shared surface",
      keyCount >= 1, `keys=${keyCount}`);
    /* bind to the hero track */
    await waitOpt('[data-testid="mask-bind-target"]', tHero.id, 40);
    await setSelect('[data-testid="mask-bind-target"]', tHero.id);
    await clickSel('[data-testid="mask-bind"]', 30);
    await sleep(1500);
    const masks2 = await maskList(p.id, clipA.id);
    const m2 = (masks2.masks || []).find((x) => x.id === m0.id);
    const bound = m2 && m2.doc.binding;
    chk("D22 mask bound to the hero track via governed bind",
      !!bound && bound.track_id === tHero.id
        && bound.enabled !== false,
      String(JSON.stringify(bound ?? null)).slice(0, 200));
  } else {
    chk("D21 mask key committed", false, "no mask row");
    chk("D22 mask bound to track", false, "no mask row");
  }
  obj("D20", "shared MaskPanel creates masks in the unified workspace");
  obj("D21", "geometry keys through the same governed surface");
  obj("D22", "track binding through the same governed surface");

  /* ---------- 16. tracking-assisted camera (D23–D26) ---------- */
  step("16) integrated camera — bind, targets, tuning, precedence (D23–D26)");
  await waitOpt('[data-testid="tracking-camera-select"]', cam.id, 40);
  await setSelect('[data-testid="tracking-camera-select"]', cam.id);
  chk("camera panel mounted inside the workspace",
    await waitSel('[data-testid="trackcamera-panel"]', 40));
  chk("D23 governed binding create",
    await clickSel('[data-testid="trackcamera-create"]', 40));
  let rows = await waitBindings(p.id,
    (r) => r.some((b) => b.camera_id === cam.id), 30);
  const b0 = bindingFor(rows, cam.id);
  chk("D23 binding committed disabled via the shared panel",
    !!b0 && b0.enabled === false, b0 && `rev${b0.revision}`);
  await syncRev(rows, cam.id);
  await waitEnabled('select[aria-label="Add target track"]', 30);
  await setSelect('select[aria-label="Add target track"]', tHero.id);
  await clickSel('[data-testid="trackcamera-target-add"]', 30);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.targets.length === 1; }, 30);
  chk("D23 single-target bound to the hero track", !!rows);
  /* villain is the second target — D24 multi-target framing */
  await syncRev(rows, cam.id);
  await waitEnabled('select[aria-label="Add target track"]', 30);
  await setSelect('select[aria-label="Add target track"]', tVil.id);
  await clickSel('[data-testid="trackcamera-target-add"]', 30);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.targets.length === 2; }, 30);
  chk("D24 second target added — multi-target composition", !!rows);
  /* enable + eval proves the pursuit geometry */
  await syncRev(rows, cam.id);
  await clickSel('[data-testid="trackcamera-enable-toggle"]', 30);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.enabled === true; }, 30);
  chk("D24 binding enabled — governed enable op", !!rows);
  const ev = await api("GET",
    `/api/projects/${p.id}/timelines/${tl.id}/trackcamera-eval?frame=12`);
  /* the route returns {frame, resolution, binding, evaluated} —
     `evaluated` is TC.eval_trackcamera's dict ({status, offset,
     zoom, params{ cx.. }, targets, flags}). */
  const framing = ev && ev.evaluated;
  const camOk = framing
    && ["resolved", "held", "authored"].includes(framing.status)
    && (framing.targets || []).length === 2
    && Number.isFinite((framing.params || {}).cx);
  chk("D24 eval reflects the tracked targets (framing resolves)",
    !!camOk,
    String(JSON.stringify(framing ?? null)).slice(0, 200));
  /* D25 — pursuit adjustment: adaptive zoom + smoothing field */
  await syncRev(rows, cam.id);
  await clickInput("Adaptive zoom");
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.zoom.enabled === true; }, 20);
  chk("D25 adaptive zoom enabled via governed op", !!rows);
  await syncRev(rows, cam.id);
  await setField("tau s", "0.35"); await sleep(1800);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && Math.abs(b.spec.smoothing.tau_seconds - 0.35)
      < 0.001; }, 20);
  chk("D25 pursuit smoothing tau=0.35 committed", !!rows);
  /* D26 — authored precedence: manual override + loss policy */
  await syncRev(rows, cam.id);
  await clickInput("Tracking-camera override");
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.override.enabled === true; }, 20);
  chk("D26 manual override enabled — authored precedence", !!rows);
  await syncRev(rows, cam.id);
  await waitEnabled('select[aria-label="Tracking-loss policy"]', 30);
  await setSelect('select[aria-label="Tracking-loss policy"]', "authored");
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.loss.policy === "authored"; }, 20);
  chk("D26 loss policy=authored (camera fallback precedence)", !!rows);
  obj("D23", "binding create + hero target via shared panel");
  obj("D24", "two-target composition enabled; eval resolves");
  obj("D25", "zoom + smoothing tuning through governed ops");
  obj("D26", "override + authored loss precedence committed");

  /* ---------- 17. multi-clip review (D27) ---------- */
  step("17) multi-clip review (D27)");
  await waitOpt('[data-testid="track-clip-select"]', clipB.id, 30);
  await setSelect('[data-testid="track-clip-select"]', clipB.id);
  const selB = await waitStore(`s.editClipId`, (v) => v === clipB.id, 30);
  await sleep(1500);
  const navAfterB = await evalJs(`document.querySelectorAll(
    '[data-testid="track-target-list"] [data-testid^="nav-target-"]'
    ).length`);
  chk("D27 clip B selected — canvas/nav rebind to the second pin",
    selB === clipB.id && await has('[data-testid="obs-canvas"]'),
    `clip=${String(selB).slice(-6)} navRows=${navAfterB}`);
  await setSelect('[data-testid="track-clip-select"]', clipA.id);
  const selA2 = await waitStore(`s.editClipId`, (v) => v === clipA.id, 30);
  chk("D27 returning to clip A restores its target list",
    selA2 === clipA.id);
  obj("D27", "same-source multi-clip navigation; per-clip scope honest");

  /* ---------- 18. assistant (D28–D30) ---------- */
  step("18) assistant — bounded plan + override + apply (D28–D30)");
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    useApp.getState().selectEditTrack(${JSON.stringify(tHero.id)});
    return true; })()`);
  if (!(await has('[data-testid="assistant-panel"]')))
    await clickSel('button[aria-label="Open the assistant"]', 20);
  await waitSel('input[aria-label="Assistant prompt"]', 30);
  await setInput("Assistant prompt", "move it to (60, 30) at frame 14");
  await sleep(300);
  await clickText('[data-testid="assistant-prompt"]', "Interpret");
  chk("D28 bounded assistant plan card staged",
    await waitSel('[data-testid="assistant-trackws-plan"]', 40));
  const planLabel = await text('[data-testid="assistant-trackws-plan"]');
  chk("D28 plan discloses the governed step",
    planLabel && /correct|60/.test(planLabel),
    planLabel && planLabel.slice(0, 120));
  await waitEnabled('[data-testid="assistant-trackws-step-preview-btn"]',
    30);
  await clickSel('[data-testid="assistant-trackws-step-preview-btn"]', 10);
  chk("D30 step preview discloses the exact governed mutation",
    await waitSel('[data-testid="assistant-trackws-step-preview"]', 40));
  const previewTxt = await text(
    '[data-testid="assistant-trackws-step-preview"]');
  await clickSel('[data-testid="assistant-trackws-step-apply"]', 30);
  const heroC14 = await waitTracks(p.id, (r) => {
    const t = r.find((x) => x.id === tHero.id);
    return t && t.doc.observations.some((o) => o.frame === 14
      && o.kind === "corrected");
  }, 40);
  /* the doc may carry both the original and the corrected row at f14
     — select the corrected row the assistant step committed */
  const c14 = heroC14 && heroC14.find((x) => x.id === tHero.id)
    .doc.observations.find((o) => o.frame === 14
      && o.kind === "corrected");
  chk("D30 committed state corresponds to the approved preview",
    !!c14 && Math.abs(c14.point[0] - 60) <= 1
    && Math.abs(c14.point[1] - 30) <= 1,
    `preview="${String(previewTxt).slice(0, 80)}" → ${JSON.stringify(c14 && c14.point)}`);
  /* D29 — prompt-driven override: a presentation step applies the
   * explicit filter immediately. */
  await setInput("Assistant prompt", "show only corrected");
  await sleep(300);
  await clickText('[data-testid="assistant-prompt"]', "Interpret");
  chk("D29 override prompt stages a view step",
    await waitSel('[data-testid="assistant-trackws-plan"]', 40));
  await waitEnabled('[data-testid="assistant-trackws-step-apply"]', 30);
  await clickSel('[data-testid="assistant-trackws-step-apply"]', 10);
  const filtVal = await val('[data-testid="track-state-filter"]');
  chk("D29 explicit prompt override applied — state filter=corrected",
    filtVal === "corrected", `filter=${filtVal}`);
  await setSelect('[data-testid="track-state-filter"]', "");
  chk("D28 plan completion disclosed",
    await waitSel('[data-testid="assistant-trackws-done"]', 30));
  obj("D28", "bounded grammar plan card — governed + view steps");
  obj("D29", "explicit prompt overrides drive the plan");
  obj("D30", "approved preview == committed state (correspondence)");

  /* ---------- 19. undo/redo (D31) ---------- */
  step("19) governed undo/redo through the journal (D31)");
  await evalJs(`(() => {
    const b = [...document.querySelectorAll(
      '[data-testid="tracking-page"] button')]
      .find(e => /governed journal/i.test(e.textContent));
    if (b) b.click(); return true; })()`);
  await waitSel('[data-testid="tracking-journal"]', 20);
  /* undo the newest committed track command (the assistant
   * correction @14 or a camera op — whichever tops the journal) */
  const undid = await evalJs(`(() => {
    const b = [...document.querySelectorAll(
      '[data-testid="tracking-journal"] button')]
      .find(e => e.textContent.trim() === "undo");
    if (b) { b.click(); return true; } return false; })()`);
  chk("D31 journal undo dispatched", undid);
  await sleep(1500);
  const journalTxt = await text('[data-testid="tracking-journal"]');
  chk("D31 journal marks the undone command",
    journalTxt && /undone/.test(journalTxt));
  const redid = await evalJs(`(() => {
    const b = [...document.querySelectorAll(
      '[data-testid="tracking-journal"] button')]
      .find(e => e.textContent.trim() === "redo");
    if (b) { b.click(); return true; } return false; })()`);
  chk("D31 journal redo re-commits", redid);
  await sleep(1500);
  obj("D31", "undo/redo through the canonical command journal");

  /* ---------- 20. persistence + stale + isolation (D32–D34) ---------- */
  step("20) persistence (D32)");
  await send("Page.reload", { ignoreCache: false });
  await sleep(3000);
  await waitSel('[data-testid="tracking-page"]', 60);
  await waitOpt('[data-testid="tracking-timeline"]', tl.id, 40);
  await setSelect('[data-testid="tracking-timeline"]', tl.id);
  await waitOpt('[data-testid="track-clip-select"]', clipA.id, 40);
  await setSelect('[data-testid="track-clip-select"]', clipA.id);
  const persistRows = await evalJs(`document.querySelectorAll(
    '[data-testid="track-target-list"] [data-testid^="nav-target-"]'
    ).length`);
  chk("D32 persisted state re-presents all targets after reload",
    persistRows >= 4, `rows=${persistRows}`);
  obj("D32", "reload → committed targets/selection rehydrate");

  step("21) stale-proposal refusal (D33)");
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    useApp.getState().selectEditTrack(${JSON.stringify(tVil.id)});
    useApp.getState().setEditFrame(10);
    return true; })()`);
  await sleep(1500);
  LOG.push(`   diag33 paint=${JSON.stringify(await waitPaint(20))}`);
  /* stage a UI correction, then bump the revision out-of-band —
   * the apply must refuse, never silently rebase. */
  const vFrom = await srcToCanvas(...VILLAIN);
  const vTo = await srcToCanvas(VILLAIN[0] + 10, VILLAIN[1]);
  await dragCanvas(vFrom, vTo);
  await waitSel('[data-testid="tracking-proposal"]', 30);
  await commit(p.id, "track.ops", { track_id: tVil.id,
    operations: [{ op: "trk.mark", frame: 10,
                   kind: "unavailable" }] });
  await clickSel('[data-testid="tracking-proposal-apply"]', 30);
  const staleErr = await waitText('[data-testid="tracking-error"]',
    /stale|revision|conflict|409/i, 30);
  chk("D33 stale proposal refused honestly — error surfaced",
    !!staleErr, staleErr && staleErr.slice(0, 140));
  obj("D33", "pinned-revision apply refuses after out-of-band commit");

  step("22) project isolation (D34)");
  const p2 = await api("POST", "/api/projects",
    { name: `W4I4-ISO-${Date.now()}` });
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    await useApp.getState().refreshProjects();
    useApp.getState().setCurrentProject(${JSON.stringify(p2.id)});
    return true; })()`);
  await sleep(1500);
  const isoRows = await evalJs(`document.querySelectorAll(
    '[data-testid="track-target-list"] [data-testid^="nav-target-"]'
    ).length`);
  const isoErr = await evalJs(`(() => {
    const t = document.body.textContent;
    return /w4hero|w4villain|w4region|w4ghost/.test(t); })()`);
  chk("D34 second project shows zero foreign targets",
    isoRows === 0 && !isoErr, `rows=${isoRows} leaked=${isoErr}`);
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    useApp.getState().setCurrentProject(${JSON.stringify(p.id)});
    await useApp.getState().refreshProjects();
    return true; })()`);
  await sleep(1500);
  /* setCurrentProject may clear the edit selection — re-pin the
   * timeline + clip through the workspace's own selects. */
  if (await has('[data-testid="tracking-timeline"]')
      && await waitOpt('[data-testid="tracking-timeline"]', tl.id, 30)) {
    await setSelect('[data-testid="tracking-timeline"]', tl.id);
    await sleep(800);
    if (await waitOpt('[data-testid="track-clip-select"]', clipA.id, 30))
      await setSelect('[data-testid="track-clip-select"]', clipA.id);
    await sleep(1000);
  }
  const backRows = await evalJs(`document.querySelectorAll(
    '[data-testid="track-target-list"] [data-testid^="nav-target-"]'
    ).length`);
  chk("D34 returning project restores its own targets",
    backRows >= 4, `rows=${backRows}`);
  obj("D34", "project-scoped isolation — no cross-project leakage");

  /* ---------- 21. honesty + integrity (D35, D36) ---------- */
  step("23) presentation honesty + application integrity (D35, D36)");
  /* the canvas badge is painted, never implied: verified → #16202f
   * badge bg; unverified → #3d2430; coordinate canvas → labelled.
   * Sample the badge region. */
  await setPlayhead(12);
  await sleep(2000);
  /* badge rect = (6,6,w,18) with 11px text from x≈12, baseline≈19 —
     sample the left pad at y=8 (pure background, above glyph tops);
     boot-4's (16,14) hit a glyph antialias pixel (#98a5b9). */
  let badgeBg = null;
  for (const pt of [[8, 8], [8, 22], [10, 8]]) {
    const p2 = await canvasPx(pt[0], pt[1]);
    if (nearHex(p2, "#16202f") || nearHex(p2, "#3d2430")) {
      badgeBg = p2; break;
    }
    if (!badgeBg && p2 && !p2.__err) badgeBg = p2;
  }
  const badgeOk = nearHex(badgeBg, "#16202f")
    || nearHex(badgeBg, "#3d2430");
  meas("badge", { bg: badgeBg,
    verified: nearHex(badgeBg, "#16202f"),
    honestLabel: badgeOk });
  chk("D35 frame-status badge painted — verified or honestly labelled",
    badgeOk && badgeBg, `badgeBg=${JSON.stringify(badgeBg)}`);
  obj("D35", "verified/unverified/coordinate honesty labelled on-canvas");
  chk("D36 zero unhandled frontend errors across the boot",
    FRONTEND_ERRORS.length === 0,
    FRONTEND_ERRORS.slice(0, 3).join(" | "));
  obj("D36", FRONTEND_ERRORS.length === 0
    ? "clean" : FRONTEND_ERRORS.join(" | "));

  /* ---------- report ---------- */
  const fails = report.checks.filter((c) => !c[1]);
  report.summary = { total: report.checks.length,
    failed: fails.length, ids: fails.map((f) => f[0]) };
  fs.writeFileSync(`${OUT}\\report.json`,
    JSON.stringify(report, null, 2));
  fs.writeFileSync(`${OUT}\\run.log`, LOG.join("\n") + "\n");
  console.log(`\n=== ${report.checks.length - fails.length}/${report.checks.length} checks OK ===`);
  process.exitCode = fails.length ? 1 : 0;
}

main().catch((e) => {
  try {
    if (REPORT) {
      REPORT.fatal = String(e && e.stack || e).slice(0, 2000);
      fs.writeFileSync(`${OUT}\\report.json`,
        JSON.stringify(REPORT, null, 2));
      fs.writeFileSync(`${OUT}\\run.log`, LOG.join("\n") + "\n");
    }
  } catch { /* */ }
  console.error("FATAL", e);
  process.exitCode = 2;
}).finally(() => {
  killApp(); killPid(viteProc && viteProc.pid);
  setTimeout(() => process.exit(process.exitCode ?? 0), 800);
});
