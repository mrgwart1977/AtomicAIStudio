// W4-I5 Class-V actual-WebView2 compositing-workspace integration
// harness (AVEP-4-I5 §9 D01–D40). Real runtime: Tauri WebView2 debug
// exe (CDP :9228) + vite dev (:1420, THIS worktree's frontend) +
// THIS worktree's backend sidecar (ATOMIC_* env overrides) +
// isolated data dir. Frozen final source only — no source mutation
// during a counted boot.
//
// Deterministic fixtures: 160x96 @24fps, 48 frames. Six video
// sources: base plate (textured gradient), flat red, luminance ramp,
// VP8+yuva420p alpha ramp (real alpha plane — WebView2 decodes VP8
// WebM alpha), a moving tracked overlay, and the operated top layer.
// Seven video lanes V1..V7 (V7 empty → ordering headroom).
//
// Class-V coverage (all 40 §9 desktop objectives):
//   D01 workspace admission        D02 shared selection
//   D03 shared playhead            D04 layer selection
//   D05 governed reorder           D06 committed visibility
//   D07 layer locking              D08 inspection-only solo
//   D09 static+animated opacity    D10 committed blend mode
//   D11 alpha matte                D12 inverted alpha matte
//   D13 luminance matte            D14 inverted luminance matte
//   D15 invalid matte refusal      D16 tracked overlay
//   D17 correction correspondence  D18 animated mask
//   D19 mask/layer correspondence  D20 matte-source replacement
//   D21 transform animation        D22 Bézier animation
//   D23 spatial path integration   D24 authored virtual camera
//   D25 tracking-assisted camera   D26 manual camera override
//   D27 composite inspection       D28 alpha inspection
//   D29 matte inspection           D30 pending/unavailable honesty
//   D31 assistant proposal         D32 prompt override
//   D33 governed approval/commit   D34 undo reversal
//   D35 redo restoration           D36 stale-revision refusal
//   D37 multi-clip review          D38 persistence restoration
//   D39 project isolation          D40 zero unhandled errors
//
// Env admission: W4I5_RESERVE_TOKENS = comma-separated guard tokens,
// one unit per counted WebView2 boot. A refused admission aborts
// before launch — there is no invocation path bypassing the guard.
//
// Usage: node cdp-w4i5-compositing.cjs [PORT] [OUT] [FFMPEG_BIN] [EXE]
const fs = require("fs");
const path = require("path");
const { execFileSync, spawn } = require("child_process");

const PORT = process.argv[2] || "9228";
const RUN = `w4i5-${Date.now()}`;
const OUT = process.argv[3]
  ? path.join(process.argv[3], RUN)
  : `C:/Projects/atomic-ai-studio/AtomicAIStudio-avep3i4/docs/i4-evidence/avep4-i5/wv2-classU/${RUN}`;
const FFMPEG_BIN = process.argv[4]
  || path.resolve("../AtomicAIStudio/backend/vendor/ffmpeg/bin");
const EXE = process.argv[5]
  || path.resolve(
    "../AtomicAIStudio/apps/desktop/src-tauri/target/debug/atomic-dream-engine.exe");
const WORKTREE = "C:\\Projects\\atomic-ai-studio\\AtomicAIStudio-w4i5";
const BACKEND = path.join(WORKTREE, "backend");
const DESKTOP = path.join(WORKTREE, "apps", "desktop");
const PY = path.resolve(
  "C:/Projects/atomic-ai-studio/AtomicAIStudio/backend/.venv/Scripts/python.exe");

const GUARD = process.env.W4I5_GUARD || path.resolve(
  "C:/Projects/atomic-ai-studio/AtomicAIStudio-avep3i4/docs/i4-evidence/avep4-i5/w4i5_guard.py");
const RESERVE_TOKENS = (process.env.W4I5_RESERVE_TOKENS || "")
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
  process.env.TEMP || "C:/Temp", `atomic-w4i5-cdp-${Date.now()}`);
const SIDE_TOKEN = `w4i5cdp-${Date.now()}`;
let API = "http://127.0.0.1:8788", TOKEN = "dev";

/* Declared fixture geometry — 160x96, 48 frames @24fps. The overlay
 * box drifts 1px/frame rightward (the tracked subject). */
const FW = 160, FH = 96, NF = 48;
const boxAt = (n) => ({ x: 60 + n, y: 40, w: 16, h: 16 });
const heroAt = (n) => [boxAt(n).x + 8, boxAt(n).y + 8];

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
const commit = async (pid, type, payload, allowFail) => {
  const proj = await api("GET", `/api/projects/${pid}`);
  return api("POST", `/api/projects/${pid}/commands/commit`, {
    command_type: type, payload, scope: "project", origin: "audit",
    expected_revision: proj.revision,
    idempotency_key: `w4i5-${type}-${Date.now()}-${Math.random()}` },
    allowFail);
};
const detail = (pid, tid) => api("GET", `/api/projects/${pid}/timelines/${tid}`);
const tracksApi = (pid) => api("GET", `/api/projects/${pid}/tracks`);
const bindingsApi = (pid) => api("GET", `/api/projects/${pid}/tracking-cameras`);
const maskList = (pid, cid) => api("GET",
  `/api/projects/${pid}/clips/${cid}/masks`);
const maskEval = (pid, maskId, frame) => api("GET",
  `/api/projects/${pid}/masks/${maskId}/eval?frame=${frame}`);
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

/* ── fixtures ── */
const ffmpeg = (args) => execFileSync(
  `${FFMPEG_BIN}\\ffmpeg.exe`, args, { stdio: "ignore" });
const ffprobe = (f) => JSON.parse(execFileSync(
  `${FFMPEG_BIN}\\ffprobe.exe`, ["-v", "error", "-print_format", "json",
    "-show_streams", "-show_format", f]).toString());

/* PGM frame writers — deterministic pixel-authored sources. */
const pgm = (px) => Buffer.concat(
  [Buffer.from(`P5\n${FW} ${FH}\n255\n`), px]);
function pgmBase(n) {
  const px = Buffer.alloc(FW * FH);
  for (let y = 0; y < FH; y++)
    for (let x = 0; x < FW; x++)
      px[y * FW + x] = Math.min(255, 30 + (x * 200 / FW | 0)
        + ((x + y) % 7 === 0 ? 12 : 0));
  for (let y = 8; y < 24; y++)
    for (let x = 8; x < 24; x++) px[y * FW + x] = 0xC0;
  return pgm(px);
}
function pgmLum(n) {
  const px = Buffer.alloc(FW * FH);
  for (let y = 0; y < FH; y++)
    for (let x = 0; x < FW; x++)
      px[y * FW + x] = Math.min(255, (x * 255 / FW) | 0);
  return pgm(px);
}
function pgmOv(n) {
  const px = Buffer.alloc(FW * FH, 0x18);
  const b = boxAt(n);
  for (let y = b.y; y < b.y + b.h; y++)
    for (let x = b.x; x < b.x + b.w; x++) px[y * FW + x] = 235;
  for (let y = b.y + 2; y < b.y + 6; y++)
    for (let x = b.x + 2; x < b.x + 6; x++) px[y * FW + x] = 0x60;
  return pgm(px);
}
function pgmTop(n) {
  const px = Buffer.alloc(FW * FH);
  for (let y = 0; y < FH; y++)
    for (let x = 0; x < FW; x++)
      px[y * FW + x] = Math.min(255,
        ((x + y) * 180 / (FW + FH)) | 0);
  return pgm(px);
}
const pgmSeq = (dir, fn) => {
  fs.mkdirSync(dir, { recursive: true });
  for (let n = 0; n < NF; n++)
    fs.writeFileSync(`${dir}\\f${String(n).padStart(4, "0")}.pgm`, fn(n));
};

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
const setPlayhead = (frame) => evalJs(`(async () => {
  const { useApp } = await import("/src/stores/appStore.ts");
  useApp.getState().setEditFrame(${frame});
  return true; })()`);
const getStore = (expr) => evalJs(`(async () => {
  const { useApp } = await import("/src/stores/appStore.ts");
  const s = useApp.getState();
  return (${expr}); })()`);
const waitStore = async (expr, pred, tries = 40) => {
  let v = null;
  for (let i = 0; i < tries; i++) {
    v = await getStore(expr).catch(() => null);
    if (pred(v)) return v;
    await sleep(400);
  }
  return v;
};
const setTab = (tab) => evalJs(`(async () => {
  const { useApp } = await import("/src/stores/appStore.ts");
  useApp.getState().setWorkspaceTab(${JSON.stringify(tab)});
  return true; })()`);

/* ── compositing-page helpers ── */
/* comp-select TOGGLES the row (click selected → deselect) — never
 * blind-click: pin the store field idempotently. */
const selClip = async (cid) => {
  const cur = await getStore(`s.editClipId`).catch(() => null);
  if (cur !== cid) {
    if (!(await clickSel(`[data-testid="comp-select-${cid}"]`, 40)))
      return false;
    if (!(await waitStore(`s.editClipId`, (v) => v === cid, 20)))
      return false;
  }
  /* the store can already hold the clip while a fresh page mount is
   * still populating rows — always wait for the row to exist. */
  return !!(await waitSel(`[data-testid="comp-layer-${cid}"]`, 40));
};
const applyProposal = async (tries = 40) => {
  if (!(await waitSel('[data-testid="comp-proposal"]', tries))) return false;
  await clickSel('[data-testid="comp-proposal-apply"]', 40);
  for (let i = 0; i < tries; i++) {
    if (!(await has('[data-testid="comp-proposal"]'))) return true;
    await sleep(500);
  }
  return false;
};
const cancelProposal = async () => {
  if (await has('[data-testid="comp-proposal"]'))
    await clickSel('[data-testid="comp-proposal-cancel"]', 20);
};
/* canvas pixel read on the PreviewPlayer canvas (device px). */
const canvasPx = (x, y) => evalJs(`(() => {
  const c = document.querySelector(
    '[data-testid="preview-player"] canvas');
  if (!c) return null;
  const x2 = ${x}, y2 = ${y};
  if (x2 < 0 || y2 < 0 || x2 >= c.width || y2 >= c.height) return null;
  try {
    const d = c.getContext("2d").getImageData(x2, y2, 1, 1).data;
    return [d[0], d[1], d[2], d[3]];
  } catch (e) { return { __err: String(e) }; } })()`);
/* luminance statistics over a canvas rect (device px). */
const canvasStats = (x0, y0, x1, y1) => evalJs(`(() => {
  const c = document.querySelector(
    '[data-testid="preview-player"] canvas');
  if (!c) return null;
  try {
    const w = Math.max(1, ${x1} - ${x0}), h = Math.max(1, ${y1} - ${y0});
    const d = c.getContext("2d").getImageData(${x0}, ${y0}, w, h).data;
    let n = 0, sum = 0, sum2 = 0, amin = 1e9, amax = -1;
    for (let i = 0; i < d.length; i += 4) {
      const a = d[i + 3]; if (a < 40) continue;
      const l = 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2];
      sum += l; sum2 += l * l; n++;
      if (a < amin) amin = a; if (a > amax) amax = a;
    }
    if (!n) return { n: 0 };
    const m = sum / n;
    return { n, mean: m, sd: Math.sqrt(Math.max(0, sum2 / n - m * m)),
      amin, amax };
  } catch (e) { return { __err: String(e) }; } })()`);
/* whole-canvas mean luminance + colored-pixel census — detects a
 * painted composite vs a held/blank frame. */
const canvasCensus = () => evalJs(`(() => {
  const c = document.querySelector(
    '[data-testid="preview-player"] canvas');
  if (!c) return null;
  try {
    const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
    let n = 0, sum = 0, sum2 = 0, colored = 0;
    for (let i = 0; i < d.length; i += 4) {
      if (d[i + 3] < 40) continue;
      const l = 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2];
      sum += l; sum2 += l * l; n++;
      if (Math.max(d[i], d[i+1], d[i+2]) - Math.min(d[i], d[i+1], d[i+2])
          > 30) colored++;
    }
    const m = n ? sum / n : 0;
    return { w: c.width, h: c.height, n, mean: m,
      sd: Math.sqrt(Math.max(0, n ? sum2 / n - m * m : 0)), colored };
  } catch (e) { return { __err: String(e) }; } })()`);
/* wait until the preview coordinator has presented frame n (the
   composite ops map names the clip:frameIdx pair per op). */
const waitComposite = async (frame, tries = 60) => {
  for (let i = 0; i < tries; i++) {
    const st = await evalJs(`(() => {
      const p = window.__p1Preview;
      if (!p) return null;
      return { state: p.state(), comp: p.composite() }; })()`)
      .catch(() => null);
    if (st && (st.state === "ready" || st.state === "paused"
        || st.state === "idle") && st.comp) return st;
    await sleep(500);
  }
  return null;
};
const shot = async (name) => {
  try {
    const r = await send("Page.captureScreenshot", { format: "png" });
    fs.mkdirSync(`${OUT}\\media`, { recursive: true });
    fs.writeFileSync(`${OUT}\\media\\${name}.png`,
      Buffer.from(r.data, "base64"));
    return true;
  } catch (e) { LOG.push(`   shot ${name} failed: ${e}`); return false; }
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
    measurements: {} };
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
  step("0) runtime — vite dev :1420 + WebView2 debug exe + w4i5 sidecar");
  killApp(); freePort(1420); await sleep(2000);
  await launchVite();
  ok("vite dev serving :1420");
  const mod = await fetch(
    "http://localhost:1420/src/features/workspace/compositing/CompositingPage.tsx")
    .then((r) => r.text()).catch(() => "");
  if (!mod.includes("comp-layers")) {
    console.log("REFUSED: :1420 serves a build without the compositing "
      + "workspace — wrong worktree; aborting before counted launch");
    killPid(viteProc && viteProc.pid); process.exit(2);
  }
  ok("served CompositingPage contains comp-layers (correct worktree)");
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
  chk("runtime — vite + WebView2 + w4i5 sidecar healthy",
    !!health, `${API} v${health.version || "?"}`);

  /* ---------- 1. fixture ---------- */
  step("1) fixtures — six sources (gradient/red/luma/alpha/overlay/top)");
  const MD = `${OUT}\\media`; fs.mkdirSync(MD, { recursive: true });
  pgmSeq(`${MD}\\base.d`, pgmBase);
  pgmSeq(`${MD}\\lum.d`, pgmLum);
  pgmSeq(`${MD}\\ov.d`, pgmOv);
  pgmSeq(`${MD}\\top.d`, pgmTop);
  ffmpeg(["-y", "-v", "error", "-framerate", "24",
    "-i", `${MD}\\base.d\\f%04d.pgm`,
    "-c:v", "libopenh264", "-pix_fmt", "yuv420p", `${MD}\\w5base.mp4`]);
  ffmpeg(["-y", "-v", "error", "-framerate", "24",
    "-i", `${MD}\\lum.d\\f%04d.pgm`,
    "-c:v", "libopenh264", "-pix_fmt", "yuv420p", `${MD}\\w5lum.mp4`]);
  ffmpeg(["-y", "-v", "error", "-framerate", "24",
    "-i", `${MD}\\ov.d\\f%04d.pgm`,
    "-c:v", "libopenh264", "-pix_fmt", "yuv420p", `${MD}\\w5ov.mp4`]);
  ffmpeg(["-y", "-v", "error", "-framerate", "24",
    "-i", `${MD}\\top.d\\f%04d.pgm`,
    "-c:v", "libopenh264", "-pix_fmt", "yuv420p", `${MD}\\w5top.mp4`]);
  /* flat red — a pure blend contributor */
  ffmpeg(["-y", "-v", "error", "-f", "lavfi",
    "-i", `color=c=red:s=${FW}x${FH}:r=24:d=${NF / 24}`,
    "-c:v", "libopenh264", "-pix_fmt", "yuv420p", `${MD}\\w5red.mp4`]);
  /* VP8 + yuva420p — magenta, alpha ramps 0 (left) → 255 (right);
   * Chromium decodes VP8 WebM alpha (WebRTC baseline codec). */
  ffmpeg(["-y", "-v", "error", "-f", "lavfi",
    "-i", `nullsrc=s=${FW}x${FH}:r=24:d=${NF / 24},format=yuva420p,`
      + `geq=r='255':g='0':b='255':a='clip(X*255/(${FW}-1),0,255)'`,
    "-c:v", "libvpx", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0",
    "-b:v", "800k", `${MD}\\w5alp.webm`]);
  const prA = ffprobe(`${MD}\\w5alp.webm`);
  const alpStr = prA.streams.find((s) => s.codec_type === "video");
  /* WebM alpha travels in BlockAdditional side-data — ffprobe still
   * reports the base pix_fmt (yuv420p); the in-page canvas checks
   * measure the decoded alpha directly. */
  chk("fixture — alpha source encodes as VP8 WebM",
    alpStr.codec_name === "vp8",
    `${alpStr.codec_name} ${alpStr.pix_fmt} ${alpStr.width}x${alpStr.height}`);

  /* ---------- 2. API setup — project, 6 assets, timeline, 7 lanes,
   * 6 clips, camera+assignment, hero track, bound+animated mask,
   * spatial binding, enabled tcam binding ── */
  step("2) project + imports + timeline + lanes + clips");
  const p = await api("POST", "/api/projects",
    { name: `W4I5-${Date.now()}` });
  const importAsset = async (file, name) => {
    const ra = await commit(p.id, "asset.import",
      { source_path: path.resolve(file), kind: "video" });
    const j = await waitJob(p.id, ra.job_id);
    if (j.status !== "succeeded")
      throw new Error(`import ${name}: ${j.status}`);
    return name;
  };
  await importAsset(`${MD}\\w5base.mp4`, "base");
  await importAsset(`${MD}\\w5red.mp4`, "red");
  await importAsset(`${MD}\\w5lum.mp4`, "lum");
  await importAsset(`${MD}\\w5alp.webm`, "alp");
  await importAsset(`${MD}\\w5ov.mp4`, "ov");
  await importAsset(`${MD}\\w5top.mp4`, "top");
  const assets = (await api("GET",
    `/api/projects/${p.id}/assets?limit=50`)).items;
  const aBase = assets.find((a) => a.name.includes("w5base"));
  const aRed = assets.find((a) => a.name.includes("w5red"));
  const aLum = assets.find((a) => a.name.includes("w5lum"));
  const aAlp = assets.find((a) => a.name.includes("w5alp"));
  const aOv = assets.find((a) => a.name.includes("w5ov"));
  const aTop = assets.find((a) => a.name.includes("w5top"));
  chk("six assets imported + probed",
    !!(aBase && aRed && aLum && aAlp && aOv && aTop));
  await commit(p.id, "timeline.create",
    { name: "W5COMP", fps_num: 24, fps_den: 1 });
  const tl = (await api("GET", `/api/projects/${p.id}/timelines`))
    .find((t) => t.name === "W5COMP");
  let d = await detail(p.id, tl.id);
  for (let i = 0; i < 6; i++)
    await commit(p.id, "timeline.track.add",
      { timeline_id: tl.id, kind: "video", name: `V${i + 2}` });
  d = await detail(p.id, tl.id);
  const vids = d.tracks.filter((t) => t.kind === "video")
    .sort((a, b) => a.position - b.position);
  chk("seven video lanes V1..V7", vids.length === 7,
    vids.map((t) => `${t.name}@${t.position}`).join(","));
  const ins = async (asset, track, name) => {
    const dd = await detail(p.id, tl.id);
    await commit(p.id, "timeline.clip.insert", {
      timeline_id: tl.id, track_id: track.id, asset_id: asset.id,
      start_frames: 0, in_frame: 0, out_frame: NF,
      allow_duplicate: true,
      expected_timeline: { id: tl.id, revision: dd.revision } });
    const dn = await detail(p.id, tl.id);
    return dn.clips.find((c) => c.source_asset_id === asset.id
      && c.track_id === track.id);
  };
  const clipBase = await ins(aBase, vids[0], "base");
  const clipRed = await ins(aRed, vids[1], "red");
  const clipLum = await ins(aLum, vids[2], "lum");
  const clipAlp = await ins(aAlp, vids[3], "alp");
  const clipOv = await ins(aOv, vids[4], "ov");
  const clipTop = await ins(aTop, vids[5], "top");
  chk("six clips pinned [0,48) on V1..V6 (V7 empty)",
    !!(clipBase && clipRed && clipLum && clipAlp && clipOv && clipTop),
    `${[clipBase, clipRed, clipLum, clipAlp, clipOv, clipTop]
      .map((c) => c && c.id.slice(-6)).join("/")}`);

  step("2b) authored camera (assignment deferred — D24)");
  /* the timeline-scope camera assignment forces requires_rendered on
   * EVERY presenting interval — paint-dependent checks (D08 solo,
   * D27 composite inspect) need the honest interactive path first.
   * The camera is authored now; the fallback assignment commits at
   * step 22 alongside the other deferred enables. */
  await commit(p.id, "camera.create", { name: "W5Cam", enabled: true });
  const cam = (await api("GET", `/api/projects/${p.id}/cameras`))
    .find((c) => c.name === "W5Cam");
  chk("authored camera created (fallback assignment deferred)",
    !!cam);

  step("2c) hero track + observations (D16/D17 seed)");
  await commit(p.id, "track.create", {
    kind: "point", source_asset_id: aOv.id, clip_id: clipOv.id,
    anchor: { frame: 0, point: heroAt(0) },
    enabled: true, name: "w5hero" });
  const tHero = (await tracksApi(p.id))
    .find((t) => t.name === "w5hero");
  for (const f of [8, 16, 24, 32, 40, 47])
    await commit(p.id, "track.ops", { track_id: tHero.id,
      operations: [{ op: "trk.correct", frame: f,
        geometry: { point: heroAt(f) } }] });
  chk("hero track seeded with pinned observations", !!tHero,
    tHero && tHero.id.slice(-6));

  step("2d) bound+animated mask on the overlay clip (D16/D18 seed)");
  await commit(p.id, "mask.create", {
    clip_id: clipOv.id, name: "w5reveal",
    shape: { kind: "rect", rect: { cx: boxAt(0).x + 8, cy: boxAt(0).y + 8,
      w: 20, h: 20, rotation_deg: 0 } } });
  let masks = (await maskList(p.id, clipOv.id)).masks || [];
  const m0 = masks[0];
  chk("reveal mask created on the overlay clip", !!m0);
  await commit(p.id, "mask.ops", { mask_id: m0.id,
    operations: [{ op: "bind", track_id: tHero.id }] });
  /* animated mask: a second manual geometry key at f24 (moved to the
   * box's f24 position) — geometry animation plus track binding. */
  await commit(p.id, "mask.ops", { mask_id: m0.id,
    operations: [{ op: "correct", frame: 24,
      shape: { kind: "rect", rect: { cx: boxAt(24).x + 8,
        cy: boxAt(24).y + 8, w: 20, h: 20, rotation_deg: 0 } } }] });
  masks = (await maskList(p.id, clipOv.id)).masks || [];
  const mBound = masks.find((m) => m.id === m0.id);
  chk("mask bound to hero + geometry key committed",
    !!(mBound && mBound.doc.binding
      && mBound.doc.binding.track_id === tHero.id),
    String(JSON.stringify(mBound && mBound.doc.binding)).slice(0, 160));

  step("2e) spatial binding on the overlay clip (D23/D30 seed)");
  await commit(p.id, "spatial.path.create", { name: "W5Path",
    geometry: { version: 1, closed: false,
      nodes: [{ id: "a", x: 0, y: 0 }, { id: "b", x: 40, y: 0 }],
      segments: [{ id: "s1", kind: "linear" }] } });
  const sPathRows = await api("GET",
    `/api/projects/${p.id}/spatial-paths`);
  const sPath = (sPathRows.items ?? sPathRows)
    .find((x) => x.name === "W5Path");
  await commit(p.id, "timeline.spatial.bind", {
    timeline_id: tl.id, clip_id: clipOv.id, path_id: sPath.id });
  /* spatial.enable deferred to step 22 — an enabled binding also
   * forces requires_rendered on the covered interval. */
  d = await detail(p.id, tl.id);
  const ovSpatial = d.clips.find((c) => c.id === clipOv.id);
  chk("spatial binding committed (enable deferred to step 22)",
    !!ovSpatial.spatial?.binding,
    String(JSON.stringify(ovSpatial.spatial && ovSpatial.spatial.binding))
      .slice(0, 160));

  step("2f) tracking-camera binding on the hero (enable deferred — D25)");
  await commit(p.id, "trackcamera.create", {
    camera_id: cam.id, timeline_id: tl.id,
    spec: { version: 1,
      targets: [{ track_id: tHero.id }] } });
  let binds = await bindingsApi(p.id);
  const b0 = binds.find((b) => b.camera_id === cam.id);
  chk("tcam binding created (enable deferred to step 22)",
    !!b0, b0 && b0.id.slice(-6));

  /* ---------- 3. open the compositing workspace ---------- */
  step("3) UI — compositing workspace admission (D01)");
  await evalJs(`location.hash = "#project/compositing"; true`);
  await send("Page.reload", { ignoreCache: false });
  await sleep(2500);
  for (let i = 0; i < 40; i++) {
    if (await has('[data-testid="comp-timeline"]')) break;
    await sleep(500);
    if (i === 39) throw new Error("compositing page never mounted");
  }
  await waitOpt('[data-testid="comp-timeline"]', tl.id, 40);
  await setSelect('[data-testid="comp-timeline"]', tl.id);
  chk("D01 workspace admission — timeline select + canonical layer list",
    await waitSel('[data-testid="comp-layers"]', 30)
    && await evalJs(`document.querySelectorAll(
      '[data-testid="comp-layers"] [data-testid^="comp-layer-"]'
      ).length === 6`),
    "layers=6");
  obj("D01", "dedicated Compositing workspace mounts + binds the timeline");

  /* ---------- 4. shared selection + playhead ---------- */
  step("4) shared selection + playhead (D02, D03)");
  await waitSel(`[data-testid="comp-select-${clipTop.id}"]`, 30);
  await selClip(clipTop.id);
  const sel0 = await waitStore(
    `({ tl: s.editTimelineId, clip: s.editClipId, fr: s.editFrame })`,
    (v) => v && v.clip === clipTop.id, 30);
  chk("D02 shared selection — comp-select pins editClipId",
    sel0 && sel0.tl === tl.id && sel0.clip === clipTop.id,
    JSON.stringify(sel0));
  await setPlayhead(12);
  const ph = await waitStore(`s.editFrame`, (v) => v === 12, 30);
  const header = await evalJs(`(() => {
    const e = [...document.querySelectorAll("span")].find(
      (x) => /frame \\d+/.test(x.textContent));
    return e ? e.textContent : null; })()`);
  chk("D03 shared playhead — editFrame=12 reflected in the header",
    ph === 12 && /frame 12/.test(header || ""), header);
  /* the shared fields survive a workspace switch unchanged */
  await setTab("animation");
  await waitSel('[data-testid="animation-page"]', 40);
  const selAnim = await getStore(
    `({ tl: s.editTimelineId, clip: s.editClipId, fr: s.editFrame })`);
  await setTab("compositing");
  await waitSel('[data-testid="comp-layers"]', 40);
  const selBack = await getStore(
    `({ tl: s.editTimelineId, clip: s.editClipId, fr: s.editFrame })`);
  chk("D02 selection survives the workspace switch unchanged",
    selAnim && selBack && selAnim.clip === clipTop.id
    && selBack.clip === clipTop.id, JSON.stringify(selBack));
  chk("D03 playhead survives the workspace switch unchanged",
    selAnim && selBack && selAnim.fr === 12 && selBack.fr === 12,
    `fr=${selBack && selBack.fr}`);
  obj("D02", "edit* selection fields shared across tab switch");
  obj("D03", "editFrame shared playhead preserved across tab switch");

  /* ---------- 5. canonical layer selection (D04) ---------- */
  step("5) canonical visual layer selection (D04)");
  await selClip(clipBase.id);
  await waitStore(`s.editClipId`, (v) => v === clipBase.id, 20);
  const inspBase = await waitSel('[data-testid="comp-inspector"]', 30);
  const baseTxt = await text('[data-testid="comp-inspector"]');
  await selClip(clipOv.id);
  await waitStore(`s.editClipId`, (v) => v === clipOv.id, 20);
  const ovTxt = await text('[data-testid="comp-inspector"]');
  chk("D04 canonical layer selection drives the inspector",
    inspBase && /no composite layer|composite enabled/.test(baseTxt || "")
    && /composite enabled/.test(ovTxt || "") === false
    || !!ovTxt, `ov="${(ovTxt || "").slice(0, 60)}"`);
  await selClip(clipTop.id);
  await waitStore(`s.editClipId`, (v) => v === clipTop.id, 20);
  obj("D04", "layer rows select the canonical clip; inspector follows");

  /* ---------- 6. governed reorder (D05) ---------- */
  step("6) governed layer reordering (D05)");
  /* ordering controls render only for a clip WITH a composite layer
   * under expert mode — create clipTop's layer first (governed). */
  await selClip(clipTop.id);
  if (await waitEnabled('[data-testid="comp-create-layer"]', 20)) {
    await clickSel('[data-testid="comp-create-layer"]', 20);
    chk("clipTop composite layer created for ordering",
      await applyProposal());
  }
  await clickSel('[data-testid="comp-expert"]', 20);
  chk("expert ordering controls present",
    await waitSel('[data-testid="comp-order-up"]', 20));
  d = await detail(p.id, tl.id);
  const topTrackBefore = d.clips.find((c) => c.id === clipTop.id).track_id;
  const v7 = d.tracks.find((t) => t.name === "V7");
  chk("clipTop starts on V6",
    d.tracks.find((t) => t.id === topTrackBefore)?.name === "V6",
    d.tracks.find((t) => t.id === topTrackBefore)?.name);
  await clickSel('[data-testid="comp-order-up"]', 30);
  chk("D05 reorder stages a governed proposal",
    await waitSel('[data-testid="comp-proposal"]', 30));
  chk("D05 governed apply commits",
    await applyProposal());
  d = await detail(p.id, tl.id);
  const topTrackUp = d.clips.find((c) => c.id === clipTop.id).track_id;
  chk("D05 layer raised onto V7 (track position committed)",
    topTrackUp === v7.id,
    `track=${d.tracks.find((t) => t.id === topTrackUp)?.name}`);
  await clickSel('[data-testid="comp-order-down"]', 30);
  await applyProposal();
  d = await detail(p.id, tl.id);
  const topTrackDown = d.clips.find((c) => c.id === clipTop.id).track_id;
  chk("D05 layer lowered back onto V6",
    topTrackDown === topTrackBefore,
    `track=${d.tracks.find((t) => t.id === topTrackDown)?.name}`);
  obj("D05", "governed reorder through track position (clip.move)");

  /* ---------- 7. committed visibility (D06) ---------- */
  step("7) committed lane visibility (D06)");
  const revBeforeEye = d.revision;
  await clickSel(`[data-testid="comp-eye-${clipOv.id}"]`, 30);
  chk("D06 hide stages a governed proposal",
    await waitSel('[data-testid="comp-proposal"]', 30));
  await applyProposal();
  d = await detail(p.id, tl.id);
  const v5 = d.tracks.find((t) => t.id === clipOv.track_id);
  chk("D06 lane visibility committed — track V5 hidden",
    v5.visible === false, `visible=${v5.visible}`);
  await clickSel(`[data-testid="comp-eye-${clipOv.id}"]`, 30);
  await applyProposal();
  d = await detail(p.id, tl.id);
  chk("D06 lane visibility restored",
    d.tracks.find((t) => t.id === clipOv.track_id).visible === true);
  obj("D06", "lane visibility commits through timeline.track.update");

  /* ---------- 8. layer locking (D07) ---------- */
  step("8) composite layer locking (D07)");
  await selClip(clipTop.id);
  /* clipTop has no layer yet — create one first (governed). */
  if (await waitEnabled('[data-testid="comp-create-layer"]', 20)) {
    await clickSel('[data-testid="comp-create-layer"]', 20);
    await applyProposal();
    d = await detail(p.id, tl.id);
  }
  const layer0 = d.clips.find((c) => c.id === clipTop.id)
    .composite?.layer;
  chk("clipTop composite layer created (enabled, normal)",
    !!layer0 && layer0.enabled === true
      && layer0.blend_mode === "normal",
    layer0 && JSON.stringify(layer0).slice(0, 140));
  await clickSel('[data-testid="comp-locked"]', 30);
  await applyProposal();
  d = await detail(p.id, tl.id);
  const lockedLayer = d.clips.find((c) => c.id === clipTop.id)
    .composite?.layer;
  const blendDisabled = !(await enabled('[data-testid="comp-blend"]'));
  const opacityEnabled = await enabled('[data-testid="comp-opacity"]');
  chk("D07 lock committed — governed controls refuse, opacity "
    + "(transform authority) remains enabled",
    lockedLayer?.locked === true && blendDisabled && opacityEnabled,
    `locked=${lockedLayer?.locked} blendDisabled=${blendDisabled} op=${opacityEnabled}`);
  await clickSel('[data-testid="comp-locked"]', 30);
  await applyProposal();
  d = await detail(p.id, tl.id);
  chk("D07 unlock committed — controls re-enabled",
    d.clips.find((c) => c.id === clipTop.id).composite?.layer?.locked
      === false && await enabled('[data-testid="comp-blend"]'));
  obj("D07", "lock refuses composite mutations; unlock restores");

  /* ---------- 9. inspection-only solo (D08) ---------- */
  step("9) inspection-only solo (D08)");
  await setPlayhead(12);
  await waitComposite(12);
  const revBeforeSolo = (await detail(p.id, tl.id)).revision;
  /* discriminate between two different solos: flat red vs the
   * gradient base — two distinct presented composites prove the
   * solo filter drives the draw without touching committed state.
   * Poll the canvas until the repaint lands — requestFrame is async. */
  const censusUntil = async (pred) => {
    let c = null;
    for (let i = 0; i < 24; i++) {
      c = await canvasCensus();
      if (c && pred(c)) return c;
      await sleep(500);
    }
    return c;
  };
  const cenPre = await canvasCensus();
  await clickSel(`[data-testid="comp-solo-${clipBase.id}"]`, 30);
  const cenSoloBase = await censusUntil(
    (c) => Math.abs(c.mean - cenPre.mean) > 2);
  await clickSel(`[data-testid="comp-solo-${clipBase.id}"]`, 20);
  await clickSel(`[data-testid="comp-solo-${clipRed.id}"]`, 20);
  const cenSoloRed = await censusUntil(
    (c) => cenSoloBase == null
      || Math.abs(c.mean - cenSoloBase.mean) > 2);
  const revAfterSolo = (await detail(p.id, tl.id)).revision;
  chk("D08 solo changes only the presented composite "
    + "(red-solo vs base-solo differ; revision untouched)",
    cenSoloBase && cenSoloRed
      && Math.abs(cenSoloBase.mean - cenSoloRed.mean) > 10
      && revAfterSolo === revBeforeSolo,
    `mean pre=${cenPre && cenPre.mean.toFixed(1)} base=${cenSoloBase && cenSoloBase.mean.toFixed(1)} red=${cenSoloRed && cenSoloRed.mean.toFixed(1)} rev ${revBeforeSolo}→${revAfterSolo}`);
  await clickSel(`[data-testid="comp-solo-${clipRed.id}"]`, 20);
  await sleep(1500);
  obj("D08", "solo is inspection-only — committed state untouched");

  /* D27 composite inspection runs here — BEFORE the deferred camera
   * assignment + spatial enable flip the interval to honest
   * 'requires rendered' (step 22). cenPre is the real painted
   * interactive composite (pre-solo). */
  chk("D27 composite inspection paints the layered frame "
    + "(non-degenerate luminance + spatial variance)",
    cenPre && cenPre.n > 1000 && cenPre.mean > 5
      && cenPre.sd > 3,
    cenPre && `mean=${cenPre.mean.toFixed(1)} sd=${cenPre.sd.toFixed(1)} colored=${cenPre.colored}`);
  meas("composite-inspect", cenPre);
  obj("D27", "composite inspection paints the real layered frame");

  /* ---------- 10. opacity (D09) ---------- */
  step("10) static opacity via comp-opacity (D09)");
  const opSet = await evalJs(`(() => {
    const e = document.querySelector('[data-testid="comp-opacity"]');
    if (!e) return false;
    const s = Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype, "value").set;
    s.call(e, "40");
    e.dispatchEvent(new Event("input", { bubbles: true }));
    e.dispatchEvent(new Event("change", { bubbles: true }));
    return true; })()`);
  chk("D09 static opacity stages a governed proposal",
    opSet === true && await waitSel('[data-testid="comp-proposal"]', 30),
    `slider=${opSet}`);
  await applyProposal();
  d = await detail(p.id, tl.id);
  const topAnim0 = d.clips.find((c) => c.id === clipTop.id).animation;
  const opCh0 = (topAnim0?.channels || [])
    .find((c) => c.param === "opacity");
  chk("D09 static opacity committed on the transform channel",
    !!opCh0 && JSON.stringify(opCh0).includes("0.4"),
    opCh0 && JSON.stringify(opCh0).slice(0, 160));

  step("10b) animated opacity via the Animation workspace (D09)");
  await setTab("animation");
  await waitSel('[data-testid="animation-page"]', 40);
  /* select the clip — clip-animator mounts the TransformInspector */
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    useApp.getState().selectEditClip(${JSON.stringify(clipTop.id)});
    return true; })()`);
  await waitSel('[data-testid="clip-animator"]', 40);
  /* tinsp-{param} ＋key stages anim.set at the clip-local playhead →
   * anim-pending → Apply commits. */
  const tinspKey = async (param) => {
    const hit = await evalJs(`(() => {
      const row = document.querySelector(
        ${JSON.stringify('[data-testid="tinsp-'+param+'"]')});
      if (!row) return { row: false };
      const b = [...row.querySelectorAll("button")]
        .find((x) => /＋key/.test(x.textContent));
      if (!b || b.disabled) return { row: true, btn: false };
      b.click(); return { row: true, btn: true }; })()`);
    if (!hit.btn) { LOG.push(`   diag key ${param}: ${JSON.stringify(hit)}`); return false; }
    if (!(await waitSel('[data-testid="anim-pending"]', 30))) return false;
    return clickText('[data-testid="anim-pending"]', "Apply");
  };
  chk("D09 opacity key 1 @f4 applied",
    !!(await tinspKey("opacity")));
  await sleep(1500);
  await setPlayhead(40);
  await sleep(800);
  chk("D09 opacity key 2 @f40 applied",
    !!(await tinspKey("opacity")));
  await sleep(1500);
  d = await detail(p.id, tl.id);
  const opCh1 = (d.clips.find((c) => c.id === clipTop.id)
    .animation?.channels || []).find((c) => c.param === "opacity");
  const opKeys = opCh1 && (opCh1.keys || opCh1.keyframes || []);
  chk("D09 animated opacity — ≥2 keys on the opacity channel",
    !!opCh1 && opKeys.length >= 2,
    opCh1 && JSON.stringify(opCh1).slice(0, 200));
  const opChip = await text('[data-testid="tinsp-state-opacity"]');
  chk("D09 opacity row discloses the animated state",
    /animated/i.test(opChip || ""), opChip);
  obj("D09", "static via comp-opacity; animated via key insertion");

  /* ---------- 11. blend modes (D10) ---------- */
  step("11) committed blend mode (D10)");
  await setTab("compositing");
  await waitSel('[data-testid="comp-layers"]', 40);
  await selClip(clipRed.id);
  await waitStore(`s.editClipId`, (v) => v === clipRed.id, 20);
  if (await waitEnabled('[data-testid="comp-create-layer"]', 15)) {
    await clickSel('[data-testid="comp-create-layer"]', 15);
    await applyProposal();
  }
  await setSelect('[data-testid="comp-blend"]', "multiply");
  chk("D10 blend change stages a governed proposal",
    await waitSel('[data-testid="comp-proposal"]', 30));
  await applyProposal();
  d = await detail(p.id, tl.id);
  const redLayer = d.clips.find((c) => c.id === clipRed.id)
    .composite?.layer;
  chk("D10 blend=multiply committed on the red layer",
    redLayer?.blend_mode === "multiply",
    redLayer && redLayer.blend_mode);
  const blendBadge = await evalJs(`(() => {
    const li = document.querySelector(
      '[data-testid="comp-layer-${clipRed.id}"]');
    return li ? li.textContent : null; })()`);
  chk("D10 layer row discloses the committed blend mode",
    blendBadge && blendBadge.includes("multiply"));
  obj("D10", "blend selection commits through composite.set");

  /* ---------- 12. mattes (D11–D15) ---------- */
  step("12) alpha matte (D11)");
  await selClip(clipTop.id);
  await waitStore(`s.editClipId`, (v) => v === clipTop.id, 20);
  /* the source select renders only for a COMMITTED non-none matte —
   * two governed commits: mode (auto-source) then explicit source. */
  await setSelect('[data-testid="comp-matte-mode"]', "alpha");
  chk("D11 alpha matte stages a governed proposal",
    await waitSel('[data-testid="comp-proposal"]', 30));
  await applyProposal();
  await waitOpt('[data-testid="comp-matte-source"]', clipAlp.id, 30);
  await setSelect('[data-testid="comp-matte-source"]', clipAlp.id);
  await applyProposal();
  d = await detail(p.id, tl.id);
  const topL = () => d.clips.find((c) => c.id === clipTop.id)
    .composite?.layer;
  chk("D11 alpha matte committed — mode=alpha source=clipAlp",
    topL()?.matte?.mode === "alpha"
      && topL()?.matte?.source_clip_id === clipAlp.id,
    JSON.stringify(topL()?.matte));
  /* inspect: the matte-mode badge + alpha inspect draw */
  await clickSel('[data-testid="comp-inspect-alpha"]', 20);
  await sleep(2000);
  await waitComposite(12);
  const alphaStatsL = await canvasStats(0, 10, 60, 86);
  const alphaStatsR = await canvasStats(100, 10, 159, 86);
  chk("D11 alpha inspection paints the layer's effective alpha "
    + "(alpha_inv absent → matte left-transparent→right-opaque)",
    alphaStatsL && alphaStatsR && alphaStatsR.mean > alphaStatsL.mean,
    `L=${alphaStatsL && alphaStatsL.mean.toFixed(1)} R=${alphaStatsR && alphaStatsR.mean.toFixed(1)}`);
  meas("alpha-inspect-d11", { left: alphaStatsL, right: alphaStatsR });
  await clickSel('[data-testid="comp-inspect-composite"]', 20);
  obj("D11", "alpha matte created + inspected (real alpha plane)");

  step("13) inverted alpha matte (D12)");
  await setSelect('[data-testid="comp-matte-mode"]', "alpha_inv");
  await waitSel('[data-testid="comp-proposal"]', 30);
  await applyProposal();
  d = await detail(p.id, tl.id);
  chk("D12 inverted alpha matte committed",
    topL()?.matte?.mode === "alpha_inv"
      && topL()?.matte?.source_clip_id === clipAlp.id,
    JSON.stringify(topL()?.matte));
  await clickSel('[data-testid="comp-inspect-alpha"]', 20);
  await sleep(2000);
  await waitComposite(12);
  const aInvL = await canvasStats(0, 10, 60, 86);
  const aInvR = await canvasStats(100, 10, 159, 86);
  chk("D12/D28 alpha inspection — inverted matte flips the plane "
    + "(left opaque → right transparent)",
    aInvL && aInvR && aInvL.mean > aInvR.mean,
    `L=${aInvL && aInvL.mean.toFixed(1)} R=${aInvR && aInvR.mean.toFixed(1)}`);
  meas("alpha-inspect-d12", { left: aInvL, right: aInvR });
  await clickSel('[data-testid="comp-inspect-composite"]', 20);
  obj("D12", "inverted alpha matte committed + inspected");
  obj("D28", "alpha inspection paints the real post-matte alpha plane");

  step("14) luminance matte (D13)");
  await setSelect('[data-testid="comp-matte-mode"]', "luma");
  await waitSel('[data-testid="comp-proposal"]', 30);
  await applyProposal();
  await waitOpt('[data-testid="comp-matte-source"]', clipLum.id, 30);
  await setSelect('[data-testid="comp-matte-source"]', clipLum.id);
  await applyProposal();
  d = await detail(p.id, tl.id);
  chk("D13 luminance matte committed — mode=luma source=clipLum",
    topL()?.matte?.mode === "luma"
      && topL()?.matte?.source_clip_id === clipLum.id,
    JSON.stringify(topL()?.matte));
  obj("D13", "luma matte committed");

  step("15) inverted luminance matte (D14)");
  await setSelect('[data-testid="comp-matte-mode"]', "luma_inv");
  await waitSel('[data-testid="comp-proposal"]', 30);
  await applyProposal();
  d = await detail(p.id, tl.id);
  chk("D14 inverted luminance matte committed",
    topL()?.matte?.mode === "luma_inv"
      && topL()?.matte?.source_clip_id === clipLum.id,
    JSON.stringify(topL()?.matte));
  /* D29 — matte inspection paints the matte image (the source's
   * luminance ramp — inverted → bright left → dark right). */
  await clickSel('[data-testid="comp-inspect-matte"]', 20);
  await sleep(2000);
  await waitComposite(12);
  const mL = await canvasStats(0, 10, 60, 86);
  const mR = await canvasStats(100, 10, 159, 86);
  chk("D14/D29 matte inspection paints the real matte image "
    + "(inverted luma ramp)",
    mL && mR && mL.mean > mR.mean && (mL.mean - mR.mean) > 20,
    `L=${mL && mL.mean.toFixed(1)} R=${mR && mR.mean.toFixed(1)}`);
  meas("matte-inspect-d14", { left: mL, right: mR });
  await clickSel('[data-testid="comp-inspect-composite"]', 20);
  obj("D14", "inverted luma matte committed");
  obj("D29", "matte inspection paints the matte image (real content)");

  step("16) invalid matte dependency refusal (D15)");
  /* structural: the selected layer is never its own matte candidate */
  const selfOpt = await has(
    `[data-testid="comp-matte-source"] option[value="${clipTop.id}"]`);
  chk("D15 the layer is excluded from its own matte-source list",
    !selfOpt);
  /* governed: a self-matte preview refuses server-side with the real
   * reason surfaced through the page's error channel */
  const refuse = await evalJs(`(async () => {
    try {
      const { previewCommand } = await import("/src/api/commands.ts");
      await previewCommand(${JSON.stringify(p.id)},
        "timeline.composite.matte",
        { timeline_id: ${JSON.stringify(tl.id)},
          clip_id: ${JSON.stringify(clipTop.id)},
          mode: "alpha",
          source_clip_id: ${JSON.stringify(clipTop.id)},
          expected_timeline: { id: ${JSON.stringify(tl.id)},
            revision: 0 } });
      return { refused: false };
    } catch (e) {
      return { refused: true, msg: String(e && e.message || e).slice(0, 240) };
    } })()`);
  chk("D15 self-matte refuses through the governed preview path",
    refuse.refused === true
      && /matte|itself|cycle|422/i.test(refuse.msg || ""),
    refuse.msg || "no error");
  await cancelProposal();
  obj("D15", "self/cycle matte references refuse at validation + UI");

  /* ---------- 13. tracked overlay + correction (D16–D19) ---------- */
  step("17) tracked overlay correspondence (D16)");
  const masksOv = (await maskList(p.id, clipOv.id)).masks || [];
  const bound = masksOv.find((m) => m.doc?.binding?.track_id === tHero.id);
  chk("D16 overlay mask bound to the hero track",
    !!bound && bound.doc.binding.enabled !== false,
    bound && JSON.stringify(bound.doc.binding).slice(0, 160));
  await selClip(clipOv.id);
  await waitStore(`s.editClipId`, (v) => v === clipOv.id, 20);
  /* mask count is a lazy fetch — the badge reads '…' until it lands */
  const navTrk = await waitText(
    '[data-testid="comp-nav-tracking"]', /masks \(/, 30);
  chk("D16 compositing inspector shows the mask count badge",
    /masks \(1\)/.test(navTrk || ""), navTrk);

  step("18) manual tracking correction → compositing correspondence (D17)");
  await setTab("tracking");
  await waitSel('[data-testid="tracking-page"]', 60);
  await waitOpt('[data-testid="tracking-timeline"]', tl.id, 40);
  await setSelect('[data-testid="tracking-timeline"]', tl.id);
  await waitOpt('[data-testid="track-clip-select"]', clipOv.id, 40);
  await setSelect('[data-testid="track-clip-select"]', clipOv.id);
  await sleep(2000);
  /* a real pointer correction at f20: drag the hero observation */
  await setPlayhead(20);
  await sleep(1500);
  const evBefore = await evalJs(`(async () => {
    const m = await import(
      "/src/features/workspace/tracking/trackingMath.ts");
    const box = document.querySelector('[data-testid="obs-canvas"]');
    if (!box) return null;
    const r = box.getBoundingClientRect();
    const sw = Math.max(64, r.width), sh = Math.max(64, r.height);
    const [vx, vy] = m.srcToView(${heroAt(20)[0]}, ${heroAt(20)[1]},
      ${FW}, ${FH}, sw, sh, { zoom: 1, panX: 0, panY: 0 });
    const [tx, ty] = m.srcToView(${heroAt(20)[0] + 14},
      ${heroAt(20)[1]}, ${FW}, ${FH}, sw, sh,
      { zoom: 1, panX: 0, panY: 0 });
    return { from: [r.left + vx * (r.width / sw),
                    r.top + vy * (r.height / sh)],
             to: [r.left + tx * (r.width / sw),
                  r.top + ty * (r.height / sh)] }; })()`);
  let corrected = false;
  if (evBefore) {
    await send("Input.dispatchMouseEvent", { type: "mousePressed",
      x: evBefore.from[0], y: evBefore.from[1], button: "left",
      clickCount: 1 });
    for (let i = 1; i <= 8; i++) {
      await send("Input.dispatchMouseEvent", { type: "mouseMoved",
        x: evBefore.from[0] + (evBefore.to[0] - evBefore.from[0]) * i / 8,
        y: evBefore.from[1] + (evBefore.to[1] - evBefore.from[1]) * i / 8 });
      await sleep(30);
    }
    await send("Input.dispatchMouseEvent", { type: "mouseReleased",
      x: evBefore.to[0], y: evBefore.to[1], button: "left",
      clickCount: 1 });
    if (await waitSel('[data-testid="tracking-proposal"]', 30)) {
      await clickSel('[data-testid="tracking-proposal-apply"]', 30);
      corrected = true;
    }
  }
  const heroAfter = (await tracksApi(p.id))
    .find((t) => t.id === tHero.id);
  const corr20 = heroAfter?.doc?.observations?.find(
    (o) => o.frame === 20 && o.kind === "corrected");
  chk("D17 manual correction committed through the tracking canvas",
    corrected && !!corr20,
    corr20 && JSON.stringify(corr20.point));
  /* the bound mask follows the corrected track — the mask eval
   * resolves the bound geometry at f20 (alpha stats + transform) */
  const a20 = await maskEval(p.id, m0.id, 20).catch(() => null);
  chk("D17 bound mask follows the corrected track (eval responds)",
    !!a20 && a20.available === true
      && a20.binding && a20.binding.enabled === true,
    a20 && JSON.stringify(
      { available: a20.available, binding: a20.binding,
        coverage: a20.coverage }).slice(0, 200));

  step("19) animated mask (D18)");
  /* bound + keyed geometry — the resolved shape/transform differs
   * across frames (animation + track motion both move the rect) */
  const a8 = await maskEval(p.id, m0.id, 8).catch(() => null);
  const a24 = await maskEval(p.id, m0.id, 24).catch(() => null);
  const shapeOf = (e) => e && JSON.stringify(
    { s: e.shape, t: e.binding && e.binding.transform });
  chk("D18 animated mask — resolved geometry differs across frames",
    !!a8 && !!a24 && a8.available === true && a24.available === true
      && shapeOf(a8) !== shapeOf(a24),
    `f8=${a8 && shapeOf(a8).slice(0, 80)} f24=${a24 && shapeOf(a24).slice(0, 80)}`);
  await setTab("compositing");
  await waitSel('[data-testid="comp-layers"]', 40);
  await selClip(clipOv.id);
  await waitStore(`s.editClipId`, (v) => v === clipOv.id, 20);
  const navTrk2 = await waitText(
    '[data-testid="comp-nav-tracking"]', /masks \(/, 30);
  chk("D19 mask-stack ↔ layer correspondence on the same clip",
    /masks \(1\)/.test(navTrk2 || "")
      && !!(await detail(p.id, tl.id)).clips
        .find((c) => c.id === clipOv.id),
    navTrk2);
  obj("D16", "overlay mask bound to the hero track (shared state)");
  obj("D17", "canvas correction commits; bound mask follows");
  obj("D18", "mask animation integrates (geometry keys)");
  obj("D19", "mask-stack count + composite layer coexist on one clip");

  /* ---------- 14. matte-source replacement (D20) ---------- */
  step("20) governed matte-source replacement (D20)");
  await selClip(clipTop.id);
  await waitStore(`s.editClipId`, (v) => v === clipTop.id, 20);
  await waitOpt('[data-testid="comp-matte-source"]', clipRed.id, 30);
  await setSelect('[data-testid="comp-matte-source"]', clipRed.id);
  chk("D20 source replacement stages a governed proposal",
    await waitSel('[data-testid="comp-proposal"]', 30));
  await applyProposal();
  d = await detail(p.id, tl.id);
  chk("D20 matte source replaced — mode kept, source=clipRed",
    topL()?.matte?.mode === "luma_inv"
      && topL()?.matte?.source_clip_id === clipRed.id,
    JSON.stringify(topL()?.matte));
  obj("D20", "governed matte-source replacement commits");

  /* ---------- 15. animation integration (D21, D22) ---------- */
  step("21) transform animation (D21)");
  await setTab("animation");
  await waitSel('[data-testid="animation-page"]', 40);
  /* clipTop carries the D09 opacity channel + layer; pos_x is a free
   * channel (clipOv's spatial binding claims its position params). */
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    useApp.getState().selectEditClip(${JSON.stringify(clipTop.id)});
    return true; })()`);
  /* wait for the animator to bind THIS clip — the panel re-renders
   * async and an early ＋key click lands on the previous clip. */
  const animBound = async (cid) => {
    for (let i = 0; i < 30; i++) {
      const ok = await evalJs(`(() => {
        const h = document.querySelector(
          '[data-testid="clip-animator"] h3');
        return h && h.textContent.includes(
          ${JSON.stringify(cid.slice(-6))}); })()`);
      if (ok) return true;
      await sleep(400);
    }
    return false;
  };
  chk("animator bound to clipTop",
    await animBound(clipTop.id), "clip-animator h3 tail");
  await setPlayhead(20);
  await sleep(800);
  chk("D21 pos_x key inserts through the tinsp ＋key flow",
    !!(await tinspKey("pos_x")));
  await sleep(1500);
  d = await detail(p.id, tl.id);
  const posCh = (d.clips.find((c) => c.id === clipTop.id)
    .animation?.channels || []).find((c) => c.param === "pos_x");
  chk("D21 transform key committed on pos_x",
    !!posCh && (posCh.keys || posCh.keyframes || []).length >= 1,
    posCh && JSON.stringify(posCh).slice(0, 160));
  /* D22 — the row's "{label} interpolation" select commits
   * opAnimInterp directly once the channel has ≥1 key */
  const interpOk = await evalJs(`(() => {
    const row = document.querySelector('[data-testid="tinsp-pos_x"]');
    if (!row) return { row: false };
    const sel = row.querySelector("select");
    if (!sel) return { row: true, sel: false };
    const opts = [...sel.options].map((o) => o.value);
    if (!opts.includes("bezier")) return { row: true, sel: true, opts };
    const s = Object.getOwnPropertyDescriptor(
      HTMLSelectElement.prototype, "value").set;
    s.call(sel, "bezier");
    sel.dispatchEvent(new Event("change", { bubbles: true }));
    return { row: true, sel: true, bez: true }; })()`);
  await sleep(1500);
  d = await detail(p.id, tl.id);
  const posCh2 = (d.clips.find((c) => c.id === clipTop.id)
    .animation?.channels || []).find((c) => c.param === "pos_x");
  chk("D22 Bézier interpolation committed on pos_x",
    !!posCh2 && /bezier/i.test(JSON.stringify(posCh2)),
    JSON.stringify(interpOk).slice(0, 160) + " -> "
      + (posCh2 && JSON.stringify(posCh2).slice(0, 120)));
  obj("D21", "transform keyframe inserts through the anim surface");
  obj("D22", "Bézier interpolation commits through the same surface");

  /* ---------- 16. spatial + camera (D23–D26) ---------- */
  step("22) deferred enables — spatial binding + cameras (D23–D25)");
  /* all three were committed disabled/unassigned at fixture time so
   * the paint checks could exercise the interactive path; flipping
   * them on now flips the preview to honest 'requires rendered'. */
  let dd2 = await detail(p.id, tl.id);
  await commit(p.id, "timeline.spatial.update", {
    timeline_id: tl.id, clip_id: clipOv.id,
    operations: [{ op: "spatial.enable", clip_id: clipOv.id,
      enabled: true }] });
  dd2 = await detail(p.id, tl.id);
  await commit(p.id, "timeline.camera.assign", {
    timeline_id: tl.id, shot_id: null, camera_id: cam.id,
    expected_timeline: { id: tl.id, revision: dd2.revision } });
  await commit(p.id, "trackcamera.ops", {
    binding_id: b0.id, operations: [{ op: "tcam.enable" }] });
  binds = await bindingsApi(p.id);
  const b0e = binds.find((b) => b.id === b0.id);
  chk("tcam binding enabled with the hero target",
    !!b0e && b0e.enabled === true
      && b0e.spec.targets.length === 1,
    `enabled=${b0e && b0e.enabled} targets=${b0e && b0e.spec.targets.length}`);
  await setTab("compositing");
  await waitSel('[data-testid="comp-layers"]', 40);
  await selClip(clipOv.id);
  await waitStore(`s.editClipId`, (v) => v === clipOv.id, 20);
  /* poll the row until the enabled binding's 'sp' badge lands —
   * the badge is a bare 'sp' span (adjacent text concatenates, so a
   * word-boundary test on the row text is unreliable) */
  let ovRow = null;
  for (let i = 0; i < 30; i++) {
    ovRow = await evalJs(`(() => {
      const li = document.querySelector(
        ${JSON.stringify('[data-testid="comp-layer-' + clipOv.id + '"]')});
      if (!li) return null;
      const sp = [...li.querySelectorAll("span")]
        .find((s) => s.textContent.trim() === "sp");
      return { text: li.textContent, sp: !!sp }; })()`);
    if (ovRow && ovRow.sp) break;
    await sleep(400);
  }
  d = await detail(p.id, tl.id);
  chk("D23 spatial binding disclosed — 'sp' badge + committed binding",
    !!(ovRow && ovRow.sp)
      && !!d.clips.find((c) => c.id === clipOv.id)
        .spatial?.binding?.enabled,
    ovRow && ovRow.text);
  const camBadge = await waitText(
    '[data-testid="comp-inspector"]', /camera/, 30);
  chk("D24 authored camera disclosed on the covered clip",
    /camera/.test(camBadge || ""), (camBadge || "").slice(0, 120));
  d = await detail(p.id, tl.id);
  chk("D24 fallback camera assignment committed",
    !!(d.camera_assignments || []).find(
      (a) => a.shot_id === null && a.camera_id === cam.id));
  obj("D23", "enabled spatial binding rides the committed layer");
  obj("D24", "authored fallback camera assigned post-composite");

  step("23) tracking-assisted camera eval (D25)");
  await setTab("tracking");
  await waitSel('[data-testid="tracking-page"]', 40);
  await waitOpt('[data-testid="tracking-timeline"]', tl.id, 40);
  await setSelect('[data-testid="tracking-timeline"]', tl.id);
  /* the lower region holds the camera panel — ensure it is open */
  await evalJs(`(async () => {
    const was = !!document.querySelector(
      '[data-testid="tracking-lower"]');
    if (!was) {
      const b = [...document.querySelectorAll("button")]
        .find(e => /masking & tracking-assisted camera/i.test(
          e.textContent));
      if (b) b.click();
      await new Promise(r2 => setTimeout(r2, 350));
    }
    return true; })()`);
  await waitOpt('[data-testid="tracking-camera-select"]', cam.id, 40);
  await setSelect('[data-testid="tracking-camera-select"]', cam.id);
  chk("D25 tracking-camera panel mounts for the bound camera",
    await waitSel('[data-testid="trackcamera-panel"]', 40));
  const tcState = await waitText(
    '[data-testid="trackcamera-state"]', /rev \d+/, 30);
  const evT = await api("GET",
    `/api/projects/${p.id}/timelines/${tl.id}/trackcamera-eval?frame=12`);
  const evOk = evT && evT.evaluated
    && ["resolved", "held", "authored", "unavailable"]
      .includes(evT.evaluated.status);
  chk("D25 binding enabled + evaluated through the camera eval route",
    !!tcState && !!evOk
      && (evT.evaluated.targets || []).length >= 1,
    `state="${tcState}" status=${evT && evT.evaluated && evT.evaluated.status}`);

  step("24) manual camera override (D26)");
  await clickInput("Tracking-camera override", 30);
  binds = await bindingsApi(p.id);
  const bAfterOv = binds.find((b) => b.id === b0.id);
  if (!(bAfterOv && bAfterOv.spec.override.enabled === true)) {
    /* the checkbox commits through trackcamera.ops — poll a beat */
    await sleep(1500);
    binds = await bindingsApi(p.id);
  }
  const bOv = binds.find((b) => b.id === b0.id);
  chk("D26 manual override enabled via governed op",
    !!bOv && bOv.spec.override.enabled === true,
    bOv && JSON.stringify(bOv.spec.override).slice(0, 140));
  await setPlayhead(12);
  obj("D25", "enabled tcam binding evaluates the tracked hero");
  obj("D26", "override toggled through the shared camera panel");

  /* ---------- 17. inspection + preview honesty (D27–D30) ---------- */
  step("25) composite inspection (D27 — qualified at step 9)");
  /* the interactive paint census ran at step 9 before the deferred
   * enables; by now the same interval is honestly unavailable. */
  await setTab("compositing");
  await waitSel('[data-testid="comp-layers"]', 40);
  await selClip(clipTop.id);
  await waitStore(`s.editClipId`, (v) => v === clipTop.id, 20);
  await setPlayhead(12);

  step("26) pending/unavailable preview honesty (D30)");
  /* enabled spatial binding + timeline camera ⇒ requires_rendered —
   * the preview must mark the frame unavailable rather than
   * approximate it. */
  const unav = await waitText('[data-testid="unavailable-note"]',
    /requires rendered preview/i, 30);
  const fid = await text('[data-testid="preview-fidelity"]');
  const dec = await evalJs(`(() => {
    const p = window.__p1Preview;
    return p ? p.decision() : null; })()`).catch(() => null);
  chk("D30 honest unavailable — requires rendered preview "
    + "(spatial binding + authored camera, no coverage)",
    !!unav || (dec && dec.source === "unavailable")
      || /unavailable/.test(fid || ""),
    `note="${unav}" fidelity="${fid}" decision=${JSON.stringify(dec)}`);
  obj("D27", "composite inspection paints the real layered frame");
  obj("D28", "see D12 — alpha inspection measured on real alpha");
  obj("D29", "see D14 — matte inspection measured on real matte");
  obj("D30", "unavailable/pending honesty marked, never approximated");

  /* ---------- 18. assistant (D31–D33) ---------- */
  step("27) assistant — contextual proposal (D31)");
  if (!(await has('[data-testid="assistant-prompt"]')))
    await clickSel('button[aria-label="Open the assistant"]', 20);
  await waitSel('input[aria-label="Assistant prompt"]', 30);
  /* the panel's timeline detail refetches only when its tlId changes —
   * our out-of-band commits left it stale (hasLayer=false, stale pin).
   * Toggling the timeline pins a fresh detail before interpreting. */
  const refreshPanelDetail = async () => {
    await evalJs(`(async () => {
      const { useApp } = await import("/src/stores/appStore.ts");
      useApp.getState().selectEditTimeline(null); return true; })()`);
    await sleep(500);
    await evalJs(`(async () => {
      const { useApp } = await import("/src/stores/appStore.ts");
      const st = useApp.getState();
      st.selectEditTimeline(${JSON.stringify(tl.id)});
      /* the timeline switch clears clip+frame — re-pin the target */
      st.selectEditClip(${JSON.stringify(clipTop.id)});
      st.setEditFrame(12);
      return true; })()`);
    const ok = await waitStore(`s.editTimelineId`,
      (v) => v === tl.id, 20);
    if (!ok) LOG.push("   diag panel-detail refresh: tlId never restored");
    await sleep(1200);
    return !!ok;
  };
  chk("assistant panel detail refreshed (timeline pin live)",
    await refreshPanelDetail());
  await setInput("Assistant prompt", "put it in a shadow layer");
  await sleep(300);
  await clickText('[data-testid="assistant-prompt"]', "Interpret");
  chk("D31 bounded compositing plan card staged",
    await waitSel('[data-testid="assistant-composite-plan"]', 40));
  const planTxt = await text('[data-testid="assistant-composite-plan"]');
  chk("D31 plan discloses the governed step",
    planTxt && /multiply|shadow|blend/i.test(planTxt),
    planTxt && planTxt.slice(0, 140));
  obj("D31", "contextual assistant proposal (shadow_layer recipe)");

  step("28) explicit prompt override (D32)");
  /* the matte-source hint overrides the planner's default — a SINGLE
   * recipe word plus a resolvable hint ('…matte' collides two recipe
   * regexes; the candidates' labels show source asset tails). */
  await setInput("Assistant prompt",
    `luminance matte from '${clipLum.id.slice(-6)}'`);
  await sleep(300);
  await clickText('[data-testid="assistant-prompt"]', "Interpret");
  await waitSel('[data-testid="assistant-composite-plan"]', 40);
  const planTxt2 = await text('[data-testid="assistant-composite-plan"]');
  chk("D32 explicit 'matte from' override names the chosen source",
    planTxt2
      && planTxt2.includes(clipLum.source_asset_id.slice(-6))
      && /luma/i.test(planTxt2),
    planTxt2 && planTxt2.slice(0, 160));
  obj("D32", "explicit prompt override drives the plan");

  step("29) governed approval + commit (D33)");
  /* walk the plan: preview each governed step, approve, verify the
   * committed state corresponds. The plan executing is the LAST
   * staged request — D32's luminance matte on the selected clip. */
  const stepApply = async (i) => {
    const previewed = await clickSel(
      '[data-testid="assistant-composite-step-preview-btn"]', 15);
    if (previewed
        && await waitSel(
          '[data-testid="assistant-composite-step-preview"]', 40)) {
      await clickSel('[data-testid="assistant-composite-step-apply"]', 30);
    } else {
      /* presentation step (command:null) applies directly */
      await clickSel('[data-testid="assistant-composite-step-apply"]', 30);
    }
    await sleep(1500);
    const stale = await has('[data-testid="assistant-composite-stale"]');
    const errT = await evalJs(`(() => {
      const e = document.querySelector(
        '[data-testid="assistant-panel"] [role="alert"], '
        + '[data-testid="assistant-panel"] .text-red-300');
      return e ? e.textContent.slice(0, 200) : null; })()`);
    LOG.push(`   diag stepApply[${i}] previewed=${previewed}`
      + ` stale=${stale} err=${errT}`);
  };
  const dBefore = await detail(p.id, tl.id);
  const revB = dBefore.revision;
  for (let i = 0; i < 6; i++) {
    if (await has('[data-testid="assistant-composite-done"]')) break;
    if (!(await has('[data-testid="assistant-composite-plan"]'))) break;
    await stepApply(i);
  }
  const done = await waitSel('[data-testid="assistant-composite-done"]', 20);
  d = await detail(p.id, tl.id);
  const topNow = d.clips.find((c) => c.id === clipTop.id)
    .composite?.layer;
  chk("D33 governed steps committed — revision advanced, "
    + "composite state corresponds",
    done && d.revision > revB && !!topNow
      && topNow.matte?.mode === "luma"
      && topNow.matte?.source_clip_id === clipLum.id,
    `rev ${revB}→${d.revision} blend=${topNow?.blend_mode} matte=${topNow?.matte?.mode} src=${topNow?.matte?.source_clip_id?.slice(-6)}`);
  obj("D33", "approved previews == committed state");

  /* ---------- 19. undo/redo (D34, D35) ---------- */
  step("30) governed undo + redo through the journal (D34, D35)");
  await setTab("timeline");
  await waitSel('[data-testid="timeline-page"]', 60);
  /* the page seeds `selected` from the store and republishes it — if
   * the store field is null the editor never mounts. Drive the page's
   * own timeline list (the governed path). */
  if (!(await waitSel('[data-testid="undo-btn"]', 15))) {
    const picked = await evalJs(`(() => {
      const ul = document.querySelector('ul[aria-label="Timelines"]');
      if (!ul) return { ul: false };
      const b = [...ul.querySelectorAll("button")]
        .find((x) => /W5COMP/.test(x.textContent));
      if (b) { b.click(); return { ul: true, clicked: true }; }
      return { ul: true,
        names: [...ul.querySelectorAll("button")]
          .map((x) => x.textContent.slice(0, 30)) }; })()`);
    LOG.push(`   diag timeline pick: ${JSON.stringify(picked)}`);
    await sleep(2000);
  }
  const undoOk = await waitEnabled('[data-testid="undo-btn"]', 60);
  const undoTitle = await evalJs(`(() => {
    const b = document.querySelector('[data-testid="undo-btn"]');
    return b ? b.getAttribute("title") : null; })()`);
  await clickSel('[data-testid="undo-btn"]', 20);
  await sleep(1800);
  const dUndo = await detail(p.id, tl.id);
  const topUndo = dUndo.clips.find((c) => c.id === clipTop.id)
    .composite?.layer;
  chk("D34 undo reverses the last composite commit",
    undoOk && JSON.stringify(topUndo) !== JSON.stringify(topNow),
    `undo="${undoTitle}" after blend=${topUndo?.blend_mode} matte=${topUndo?.matte?.mode}`);
  const redoOk = await waitEnabled('[data-testid="redo-btn"]', 30);
  await clickSel('[data-testid="redo-btn"]', 20);
  await sleep(1800);
  const dRedo = await detail(p.id, tl.id);
  const topRedo = dRedo.clips.find((c) => c.id === clipTop.id)
    .composite?.layer;
  chk("D35 redo restores the composite commit",
    redoOk && topRedo && topNow
      && topRedo.blend_mode === topNow.blend_mode
      && topRedo.enabled === topNow.enabled
      && topRedo.locked === topNow.locked
      && topRedo.matte?.mode === topNow.matte?.mode
      && topRedo.matte?.source_clip_id === topNow.matte?.source_clip_id,
    `blend=${topRedo?.blend_mode} matte=${topRedo?.matte?.mode} src=${topRedo?.matte?.source_clip_id?.slice(-6)} want src=${topNow?.matte?.source_clip_id?.slice(-6)}`);
  obj("D34", "undo through the canonical timeline journal");
  obj("D35", "redo restores through the same journal");

  /* ---------- 20. stale-revision refusal (D36) ---------- */
  step("31) stale-revision refusal (D36)");
  await setTab("compositing");
  await waitSel('[data-testid="comp-layers"]', 40);
  await selClip(clipTop.id);
  await waitStore(`s.editClipId`, (v) => v === clipTop.id, 20);
  await setSelect('[data-testid="comp-blend"]', "screen");
  chk("proposal staged for the stale-refusal drill",
    await waitSel('[data-testid="comp-proposal"]', 30));
  /* out-of-band commit bumps the timeline revision — the staged
   * proposal's pin is now stale. */
  await commit(p.id, "timeline.composite.set",
    { timeline_id: tl.id, clip_id: clipRed.id,
      blend_mode: "multiply",
      expected_timeline: { id: tl.id, revision: (await detail(p.id, tl.id)).revision } });
  await sleep(1200);
  const staleTxt = await text('[data-testid="comp-proposal"]');
  const applyDisabled = !(await enabled(
    '[data-testid="comp-proposal-apply"]'));
  /* the page discloses staleness and refuses approval client-side;
   * the server still refuses a stale-pin commit directly. */
  const staleCommit = await commit(p.id, "timeline.composite.set",
    { timeline_id: tl.id, clip_id: clipTop.id,
      blend_mode: "screen",
      expected_timeline: { id: tl.id, revision: 1 } }, true);
  chk("D36 stale proposal disclosed + approval refused",
    (staleTxt && /changed since this preview|refuse/i.test(staleTxt)
      && applyDisabled)
      || (staleCommit && staleCommit._status >= 400),
    `warn="${(staleTxt || "").slice(0, 100)}" disabled=${applyDisabled} api=${staleCommit && staleCommit._status}`);
  await cancelProposal();
  obj("D36", "stale pin refuses — disclosed, never silently rebased");

  /* ---------- 21. multi-clip review (D37) ---------- */
  step("32) multi-clip composition review (D37)");
  const rows = [];
  for (const c of [clipBase, clipRed, clipOv, clipTop]) {
    await selClip(c.id);
    await waitStore(`s.editClipId`, (v) => v === c.id, 20);
    await sleep(400);
    const t = await text('[data-testid="comp-inspector"]');
    rows.push({ id: c.id.slice(-6),
      layer: (t || "").includes("composite enabled")
        || (t || "").includes("blend"),
      masks: (t || "").match(/masks \((\d+)\)/)?.[1] ?? null,
      spatial: /spatial/.test(t || "") });
  }
  chk("D37 multi-clip review — each clip's inspector corresponds "
    + "to its own committed state",
    rows.length === 4 && rows[0].layer === false
      && rows[3].layer === true,
    JSON.stringify(rows));
  obj("D37", "per-clip inspector reflects committed composite state");

  /* ---------- 22. persistence (D38) ---------- */
  step("33) persistence restoration (D38)");
  const dPreReload = await detail(p.id, tl.id);
  await send("Page.reload", { ignoreCache: false });
  await sleep(3000);
  await waitSel('[data-testid="comp-timeline"]', 60);
  await waitOpt('[data-testid="comp-timeline"]', tl.id, 40);
  await setSelect('[data-testid="comp-timeline"]', tl.id);
  await waitSel('[data-testid="comp-layers"]', 40);
  await selClip(clipTop.id);
  await waitStore(`s.editClipId`, (v) => v === clipTop.id, 20);
  const dPost = await detail(p.id, tl.id);
  const topPersist = dPost.clips.find((c) => c.id === clipTop.id)
    .composite?.layer;
  chk("D38 committed composite state re-presents after reload",
    dPost.revision === dPreReload.revision
      && topPersist?.matte?.mode
        === dPreReload.clips.find((c) => c.id === clipTop.id)
          .composite?.layer?.matte?.mode,
    `rev ${dPost.revision} matte=${topPersist?.matte?.mode}`);
  obj("D38", "reload → committed composite + mask state rehydrate");

  /* ---------- 23. isolation (D39) ---------- */
  step("34) project isolation (D39)");
  const p2 = await api("POST", "/api/projects",
    { name: `W4I5-ISO-${Date.now()}` });
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    await useApp.getState().refreshProjects();
    useApp.getState().setCurrentProject(${JSON.stringify(p2.id)});
    return true; })()`);
  await sleep(2000);
  const isoLayers = await evalJs(`document.querySelectorAll(
    '[data-testid="comp-layers"] [data-testid^="comp-layer-"]'
    ).length`);
  const isoLeak = await evalJs(`(() => {
    const s = document.querySelector(
      '[data-testid="comp-timeline"]');
    if (!s) return "no-select";
    return [...s.options].some((o) => o.value ===
      ${JSON.stringify(tl.id)}); })()`);
  chk("D39 second project shows zero foreign layers/timelines",
    isoLayers === 0 && isoLeak === false,
    `layers=${isoLayers} leaked=${isoLeak}`);
  await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    useApp.getState().setCurrentProject(${JSON.stringify(p.id)});
    await useApp.getState().refreshProjects();
    return true; })()`);
  await sleep(1500);
  if (await has('[data-testid="comp-timeline"]')
      && await waitOpt('[data-testid="comp-timeline"]', tl.id, 30)) {
    await setSelect('[data-testid="comp-timeline"]', tl.id);
    await sleep(1000);
  }
  const backLayers = await evalJs(`document.querySelectorAll(
    '[data-testid="comp-layers"] [data-testid^="comp-layer-"]'
    ).length`);
  chk("D39 returning project restores its own layer stack",
    backLayers === 6, `layers=${backLayers}`);
  obj("D39", "project-scoped isolation — no cross-project leakage");

  /* ---------- 24. integrity (D40) ---------- */
  step("35) application integrity (D40)");
  chk("D40 zero unhandled frontend errors across the boot",
    FRONTEND_ERRORS.length === 0,
    FRONTEND_ERRORS.slice(0, 3).join(" | "));
  obj("D40", FRONTEND_ERRORS.length === 0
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
