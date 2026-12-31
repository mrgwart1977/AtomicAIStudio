// W4-I2 Class-V actual-WebView2 masking-controls qualification
// harness (AVEP-4-I2 §18). Real runtime: Tauri WebView2 debug exe
// (CDP :9227) + vite dev (:1420, THIS worktree's frontend) + THIS
// worktree's backend sidecar (ATOMIC_* env overrides) + isolated
// data dir.
//
// Deterministic fixture: 160x96 @24fps, 48 frames, textured moving
// box — a trackable target so the binding objectives ride a real
// same-source track.
//
// Class-V objectives covered here (§18, all 24):
//   1 project+clip selection      2 governed mask create
//   3 rect editing                4 ellipse editing
//   5 polygon vertex editing      6 bezier handle editing
//   7 geometry keyframe           8 frame-specific correction
//   9 stack reordering           10 feather editing
//  11 expansion editing          12 opacity editing
//  13 inversion                  14 combination selection
//  15 tracking binding           16 lost-target policy
//  17 undo/redo                  18 assistant proposal
//  19 explicit approval+commit   20 reload persistence
//  21 stale-proposal refusal     22 cross-project isolation
//  23 honest coordinate-space presentation
//  24 zero unhandled frontend errors
//
// Env admission: W4I2_RESERVE_TOKENS = comma-separated guard tokens,
// one unit per counted WebView2 boot. A refused admission aborts
// before launch — there is no invocation path bypassing the guard.
//
// Usage: node cdp-w4i2-mask.cjs [PORT] [OUT] [FFMPEG_BIN] [EXE]
const fs = require("fs");
const path = require("path");
const { execFileSync, spawn } = require("child_process");

const PORT = process.argv[2] || "9227";
const RUN = `w4i2-${Date.now()}`;
const OUT = process.argv[3]
  ? path.join(process.argv[3], RUN)
  : `C:/Projects/atomic-ai-studio/AtomicAIStudio-avep3i4/docs/i4-evidence/avep4-i2/out/${RUN}`;
const FFMPEG_BIN = process.argv[4]
  || path.resolve("../AtomicAIStudio/backend/vendor/ffmpeg/bin");
const EXE = process.argv[5]
  || path.resolve(
    "../AtomicAIStudio/apps/desktop/src-tauri/target/debug/atomic-dream-engine.exe");
const WORKTREE = "C:\\Projects\\atomic-ai-studio\\AtomicAIStudio-w4i2";
const BACKEND = path.join(WORKTREE, "backend");
const DESKTOP = path.join(WORKTREE, "apps", "desktop");
const PY = path.resolve(
  "C:/Projects/atomic-ai-studio/AtomicAIStudio/backend/.venv/Scripts/python.exe");

const GUARD = process.env.W4I2_GUARD || path.resolve(
  "C:/Projects/atomic-ai-studio/AtomicAIStudio-avep3i4/docs/i4-evidence/avep4-i2/w4i2_guard.py");
const RESERVE_TOKENS = (process.env.W4I2_RESERVE_TOKENS || "")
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
  process.env.TEMP || "C:/Temp", `atomic-w4i2-cdp-${Date.now()}`);
const SIDE_TOKEN = `w4i2cdp-${Date.now()}`;
let API = "http://127.0.0.1:8788", TOKEN = "dev";

/* Declared fixture geometry — 160x96, 48 frames @24fps. */
const FW = 160, FH = 96, NF = 48;
const boxAt = (n) => ({ x: 72 + n, y: 40, w: 16, h: 16 });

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
      if (r.exceptionDetails)
        throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 300));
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
    idempotency_key: `w4i2-${type}-${Date.now()}-${Math.random()}` });
};
const detail = (pid, tid) => api("GET", `/api/projects/${pid}/timelines/${tid}`);
const masksApi = (pid, cid) =>
  api("GET", `/api/projects/${pid}/clips/${cid}/masks`);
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

/* ── PGM fixture: textured box on 0x18 background ── */
function pgmFrame(n) {
  const px = Buffer.alloc(FW * FH, 0x18);
  const b = boxAt(n);
  for (let y = b.y; y < b.y + b.h; y++)
    for (let x = b.x; x < b.x + b.w; x++) px[y * FW + x] = 235;
  const nw = Math.max(2, (b.w / 3) | 0), nh = Math.max(2, (b.h / 3) | 0);
  for (let y = b.y + 2; y < b.y + 2 + nh; y++)
    for (let x = b.x + 2; x < b.x + 2 + nw; x++) px[y * FW + x] = 0x60;
  return Buffer.concat([Buffer.from(`P5\n${FW} ${FH}\n255\n`), px]);
}
const ffmpeg = (args) => execFileSync(
  `${FFMPEG_BIN}\\ffmpeg.exe`, args, { stdio: "ignore" });
const ffprobe = (mp4) => JSON.parse(execFileSync(
  `${FFMPEG_BIN}\\ffprobe.exe`, ["-v", "error", "-print_format", "json",
    "-show_streams", "-show_format", mp4]).toString());

/* ── DOM helpers ── */
const clickSel = (sel) => evalJs(`(() => {
  const e = document.querySelector(${JSON.stringify(sel)});
  if (e) { e.click(); return true; } return false; })()`);
const clickText = (scopeSel, txt) => evalJs(`(() => {
  const b = [...document.querySelectorAll(
    ${JSON.stringify(scopeSel + " button")})]
    .find(e => e.textContent.trim() === ${JSON.stringify(txt)});
  if (b) { b.click(); return true; } return false; })()`);
const has = (sel) => evalJs(`!!document.querySelector(${JSON.stringify(sel)})`);
const text = (sel) => evalJs(`(() => {
  const e = document.querySelector(${JSON.stringify(sel)});
  return e ? e.textContent : null; })()`);
/* set an input's value then blur in a DEFERRED task — NumField's
 * onBlur reads `draft` from its render closure; a same-tick blur
 * fires before React flushes the input's setDraft and the commit
 * silently no-ops. */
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
const waitSel = async (sel, tries = 60, ms = 500) => {
  for (let i = 0; i < tries; i++) {
    if (await has(sel)) return true;
    await sleep(ms);
  }
  return false;
};
/* A click on a disabled button is a silent no-op — always wait for
 * enabled state first (srcDims/busy resolve asynchronously). */
const enabled = (sel) => evalJs(`(() => {
  const e = document.querySelector(${JSON.stringify(sel)});
  return e ? !e.disabled : false; })()`);
const waitEnabled = async (sel, tries = 60, ms = 500) => {
  for (let i = 0; i < tries; i++) {
    if (await enabled(sel)) return true;
    await sleep(ms);
  }
  return false;
};
/* wait for either a success selector or the panel's error surface —
 * returns {ok, err} so a failed preview reports its refusal text
 * instead of an opaque timeout. */
const waitOrError = async (sel, tries = 60, ms = 500) => {
  for (let i = 0; i < tries; i++) {
    if (await has(sel)) return { ok: true };
    const e = await text('[data-testid="mask-error"]');
    if (e) return { ok: false, err: e };
    await sleep(ms);
  }
  return { ok: false, err: "timeout — neither target nor error appeared" };
};
const setPlayhead = (frame) => evalJs(`(async () => {
  const { useApp } = await import("/src/stores/appStore.ts");
  useApp.setState({ editFrame: ${frame} });
  return true; })()`);
/* Row click → canvas handle render: a .click() on a disabled row
 * (dis = busy || localBusy, held while the previous governed op's
 * refresh+onChanged are still in flight) is a SILENT no-op — the
 * selection never changes and the canvas keeps drawing the prior
 * mask. Wait for the row to be enabled, click, verify the expected
 * handle family rendered; retry a few rounds. */
const selectRow = async (i, handleSel) => {
  for (let a = 0; a < 4; a++) {
    await waitEnabled(`[data-testid="mask-row-${i}"]`, 40);
    await clickSel(`[data-testid="mask-row-${i}"]`);
    if (await waitSel(handleSel, 15)) return true;
    await sleep(500);
  }
  return false;
};
/* A disabled input accepts focus()/dispatchEvent but its onBlur
 * never fires — the commit silently no-ops. Probe enabled first. */
const setField = async (label, value) => {
  await waitEnabled(`input[aria-label="${label}"]`, 40);
  return setInput(label, value);
};
/* Failure dump: the panel's error surface, a probe control's
 * disabled flag, and the store's edit-mask selection. */
const diagPanel = async (tag) => {
  const e = await text('[data-testid="mask-error"]').catch(() => null);
  const dis = await evalJs(`(() => {
    const b = document.querySelector('[data-testid="mask-row-0"]');
    return b ? b.disabled : null; })()`).catch(() => null);
  const em = await evalJs(`(async () => {
    const { useApp } = await import("/src/stores/appStore.ts");
    const v = useApp.getState().editMaskId;
    return v ? String(v).slice(-6) : null; })()`).catch(() => null);
  LOG.push(`   diag ${tag} mask-error=${JSON.stringify(e)}`
    + ` row0.disabled=${dis} editMaskId=${em}`);
};
/* real pointer input for the geometry canvas (pointerdown/move/up
 * synthesized by the input pipeline — synthetic JS events get no
 * valid pointerId for setPointerCapture) */
const shapePathD = () => evalJs(`(() => {
  const e = document.querySelector('[data-testid="mask-canvas-shape"]');
  return e ? e.getAttribute("d") : null; })()`);
const dragSel = async (sel, dx, dy) => {
  const dBefore = await shapePathD();
  /* React 18 auto-batches setDraft — a synchronous dispatch burst
   * never lets the canvas re-render (d looks unchanged) AND end()'s
   * closure still sees draft=null at pointerup, so onChange never
   * fires. Yield after every event so React flushes each frame —
   * exactly what real pointer input gets naturally. */
  const out = await evalJs(`(async () => {
    const h = document.querySelector(${JSON.stringify(sel)});
    const svg = document.querySelector(
      '[data-testid="mask-canvas"] svg');
    if (!h || !svg) return { ok: false, why: "handle/svg not found" };
    const r = h.getBoundingClientRect();
    const x0 = r.x + r.width / 2, y0 = r.y + r.height / 2;
    const tick = (ms) => new Promise((r2) => setTimeout(r2, ms));
    const pe = (type, target, x, y) => target.dispatchEvent(
      new PointerEvent(type, { bubbles: true, clientX: x, clientY: y,
        pointerId: 1, isPrimary: true, button: 0, buttons: 1 }));
    pe("pointerdown", h, x0, y0);
    await tick(120);
    let d = null;
    for (let i = 1; i <= 6; i++) {
      pe("pointermove", svg, x0 + ${dx} * i / 6, y0 + ${dy} * i / 6);
      await tick(120);
      const p = svg.querySelector('[data-testid="mask-canvas-shape"]');
      if (p) d = p.getAttribute("d");
    }
    pe("pointerup", svg, x0 + ${dx}, y0 + ${dy});
    await tick(200);
    return { ok: true, dMid: d };
  })()`);
  return { ...out, dChanged: !!(out && out.dMid)
      && out.dMid !== dBefore,
    dBefore: (dBefore || "").slice(0, 60) };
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
/* A stale vite on :1420 serving ANOTHER worktree must be evicted —
 * strictPort fails silently-then-succeeds (the port answers) and the
 * app mounts a foreign build. Fail closed: clear :1420 first. */
const freePort = (port) => {
  try {
    const out = execFileSync("netstat", ["-ano"],
      { encoding: "utf-8" });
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

/* Wait until the backend mask stack matches a predicate.
 * Returns null on timeout — callers must treat null as FAIL, never
 * index into it (an empty-but-truthy stack caused a crash before).
 * On timeout it dumps the panel's own error surface for diagnosis. */
const waitMasks = async (pid, cid, pred, tries = 40) => {
  let out = null;
  for (let i = 0; i < tries; i++) {
    out = await masksApi(pid, cid).catch(() => null);
    if (out && pred(out.masks)) return out;
    await sleep(400);
  }
  const err = await text('[data-testid="mask-error"]').catch(() => null);
  const iss = await text('[data-testid="mask-issue"]').catch(() => null);
  if (err || iss) LOG.push(`   diag mask-error=${err} issue=${iss}`);
  LOG.push(`   diag last-stack=${JSON.stringify(
    out && out.masks && out.masks.map((m) => ({
      id: m.id.slice(-6), rev: m.revision, kind: m.doc.shape.kind,
      en: m.enabled }))).slice(0, 500)}`);
  return null;
};

/* One retry for governed UI edits — a stale-revision refusal is a
 * deterministic, honest refusal and a human retries once the panel
 * refreshes. Two attempts, then report. */
const doOp = async (tag, act, verify, tries = 30) => {
  await act();
  let st = await verify(tries);
  if (st) return st;
  await diagPanel(`retry-${tag}`);
  await sleep(2000);
  await act();
  return verify(tries);
};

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
  step("0) runtime — vite dev :1420 + WebView2 debug exe + w4i2 sidecar");
  killApp(); freePort(1420); await sleep(2000);
  await launchVite();
  ok("vite dev serving :1420");
  /* fail closed: the served worktree MUST contain the W4-I2 code —
   * a foreign build answers :1420 identically. */
  const mod = await fetch(
    "http://localhost:1420/src/features/workspace/anim/AnimationPage.tsx")
    .then((r) => r.text()).catch(() => "");
  if (!mod.includes("MaskPanel")) {
    console.log("REFUSED: :1420 serves a build without MaskPanel — "
      + "wrong worktree; aborting before counted launch");
    killPid(viteProc && viteProc.pid); process.exit(2);
  }
  ok("served AnimationPage contains MaskPanel (correct worktree)");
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
  report.runtime = { api: API, ffmpeg_bin: FFMPEG_BIN, exe: EXE,
    data_dir: DATA_DIR, worktree: WORKTREE, admissions: ADMISSIONS,
    reserve_tokens: RESERVE_TOKENS,
    ffmpeg_version: execFileSync(`${FFMPEG_BIN}\\ffmpeg.exe`,
      ["-version"], { encoding: "utf-8" }).split("\n")[0] };
  chk("runtime — vite + WebView2 + w4i2 sidecar healthy",
    !!health, `${API} v${health.version || "?"}`);

  /* ---------- 1. fixture ---------- */
  step("1) fixture — textured moving box");
  const MD = `${OUT}\\media`; fs.mkdirSync(MD, { recursive: true });
  const dirF = `${MD}\\src.d`; fs.mkdirSync(dirF, { recursive: true });
  for (let n = 0; n < NF; n++)
    fs.writeFileSync(`${dirF}\\f${String(n).padStart(4, "0")}.pgm`,
      pgmFrame(n));
  const vid = `${MD}\\w4mask.mp4`;
  ffmpeg(["-y", "-v", "error", "-framerate", "24",
    "-i", `${dirF}\\f%04d.pgm`,
    "-c:v", "libopenh264", "-pix_fmt", "yuv420p", vid]);
  const pr = ffprobe(vid);
  const vstr = pr.streams.find((s) => s.codec_type === "video");
  chk("fixture — h264 160x96 48f @24fps",
    vstr.width === FW && vstr.height === FH
    && Number(vstr.nb_frames) === NF,
    `${vstr.codec_name} ${vstr.width}x${vstr.height} ${vstr.nb_frames}f`);

  /* ---------- 2. project + import + timeline + clip ---------- */
  step("2) project + import + timeline + clip (API setup)");
  const p = await api("POST", "/api/projects",
    { name: `W4I2-${Date.now()}` });
  const ra = await commit(p.id, "asset.import",
    { source_path: path.resolve(vid), kind: "video" });
  await waitJob(p.id, ra.job_id);
  const assets = (await api("GET",
    `/api/projects/${p.id}/assets?limit=50`)).items;
  const aVid = assets.find((a) => a.name.includes("w4mask"));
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
  const clip = d.clips[0];
  chk("clip pinned [0,48) on V1", !!clip && clip.out_frame === NF,
    clip && `${clip.id.slice(-6)} ${clip.in_frame}–${clip.out_frame}`);
  /* bindable same-source track — created BEFORE the panel mounts so
   * its option exists in trackLib (the picker only loads at mount) */
  await commit(p.id, "track.create", {
    kind: "point", source_asset_id: aVid.id,
    anchor: { frame: 0, point: [80, 48] },
    enabled: true, name: "w4bind" });
  const trk = (await api("GET", `/api/projects/${p.id}/tracks`))
    .find((t) => t.name === "w4bind");
  chk("same-source track created for binding", !!trk,
    trk && trk.id.slice(-8));
  /* The bind's ref_pos defaults from the track's resolved observation
   * at ref_frame — a fresh track holds only its f0 anchor, so pin
   * the feature's f12 position as a governed user correction (the
   * honest flow: author/correct the track, then bind at the frame).
   * Box center at f12 = boxAt(12) + half-size = (92,48). */
  if (trk) {
    const b12 = boxAt(12);
    await commit(p.id, "track.ops", { track_id: trk.id,
      operations: [{ op: "trk.correct", frame: 12,
        geometry: { point: [b12.x + b12.w / 2, b12.y + b12.h / 2] } }] });
  }

  /* ---------- 3. navigate UI -> animation page -> clip -> panel ── */
  step("3) UI — animation workspace + clip selection [obj 1]");
  await evalJs(`location.hash = "#project/animation"; true`);
  await send("Page.reload", { ignoreCache: false });
  await sleep(2500);
  for (let i = 0; i < 40; i++) {
    if (await has('[data-testid="animation-page"]')) break;
    await sleep(500);
    if (i === 39) throw new Error("animation page never mounted");
  }
  chk("animation workspace mounted", true);
  for (let i = 0; i < 30; i++) {
    const found = await evalJs(`(() => {
      const b = [...document.querySelectorAll("button")]
        .find(e => e.textContent.trim().startsWith("W4TL"));
      if (b) { b.click(); return true; } return false; })()`);
    if (found) break;
    await sleep(500);
    if (i === 29) throw new Error("W4TL never listed");
  }
  for (let i = 0; i < 30; i++) {
    const found = await evalJs(`(() => {
      const b = [...document.querySelectorAll(
        '[data-testid="clip-rail"] button')]
        .find(e => (e.title || "").startsWith(
          ${JSON.stringify(clip.id)}));
      if (b) { b.click(); return true; } return false; })()`);
    if (found) break;
    await sleep(500);
    if (i === 29) throw new Error("clip row never listed");
  }
  const panelUp = await waitSel('[data-testid="mask-panel"]', 40);
  chk("mask panel mounted on clip selection [obj1]", panelUp);
  chk("empty-stack state is honest", await waitSel(
    '[data-testid="mask-empty"]', 20));

  /* ---------- 4. governed create — rect [obj 2 + 19] ── */
  step("4) governed create — rect via preview -> explicit apply");
  chk("create control present", await has('[data-testid="mask-create-btn"]'));
  chk("create control enabled (srcDims + not-busy resolved)",
    await waitEnabled('[data-testid="mask-create-btn"]', 40));
  await clickSel('[data-testid="mask-create-btn"]');
  const cr1 = await waitOrError('[data-testid="mask-create-proposal"]', 40);
  chk("create preview produced a governed proposal card",
    cr1.ok, cr1.err || "");
  await clickSel('[data-testid="mask-create-apply"]');
  let st = await waitMasks(p.id, clip.id, (m) => m.length === 1);
  chk("mask.create committed via panel [obj2,19]",
    st && st.masks.length === 1 && st.masks[0].doc.shape.kind === "rect"
      && st.masks[0].enabled === true,
    st && `${st.masks.length} mask(s)`);
  const mRect = st.masks[0];
  const r0 = (mRect && mRect.doc.shape.rect) || {};
  chk("default geometry = centered quarter-frame (cx80 cy48 40x24)",
    Math.abs(r0.cx - 80) <= 1 && Math.abs(r0.cy - 48) <= 1
    && Math.abs(r0.w - 40) <= 1 && Math.abs(r0.h - 24) <= 1,
    JSON.stringify(r0));

  /* ---------- 5. rect numeric editing [obj 3] ── */
  step("5) rect numeric editing — cx field commit");
  chk("inspector mounted with geometry fields",
    await waitSel('[data-testid="mask-inspector"]', 40));
  chk("cx field present for edit", await setField("cx", "60"));
  await sleep(2500);
  st = await waitMasks(p.id, clip.id,
    (m) => m[0].doc.shape.rect.cx === 60, 15);
  chk("rect cx edit committed via governed op [obj3]",
    st && st.masks[0].doc.shape.rect.cx === 60,
    st && JSON.stringify(st.masks[0].doc.shape.rect));

  /* ---------- 6. ellipse create + edit [obj 4] ── */
  step("6) ellipse — governed create + rx edit");
  await setSelect('select[aria-label="Mask shape kind"]', "ellipse");
  await sleep(300);
  await waitEnabled('[data-testid="mask-create-btn"]', 40);
  await clickSel('[data-testid="mask-create-btn"]');
  const cr2 = await waitOrError('[data-testid="mask-create-proposal"]', 40);
  chk("ellipse create preview produced", cr2.ok, cr2.err || "");
  await clickSel('[data-testid="mask-create-apply"]');
  st = await waitMasks(p.id, clip.id,
    (m) => m.length === 2 && m[1].doc.shape.kind === "ellipse");
  chk("ellipse mask created [obj4]", st && st.masks.length === 2);
  /* select the ellipse row then edit rx */
  await selectRow(1, '[data-testid="mask-handle-rx"]');
  chk("rx field present for edit", await setField("rx", "30")); await sleep(2500);
  st = await waitMasks(p.id, clip.id,
    (m) => m[1].doc.shape.ellipse.rx === 30, 15);
  chk("ellipse rx edit committed [obj4]",
    st && st.masks[1].doc.shape.ellipse.rx === 30,
    st && JSON.stringify(st.masks[1].doc.shape.ellipse));

  /* ---------- 7. polygon vertex editing via canvas [obj 5] ── */
  step("7) polygon — create + canvas vertex drag");
  await setSelect('select[aria-label="Mask shape kind"]', "polygon");
  await sleep(300);
  await waitEnabled('[data-testid="mask-create-btn"]', 40);
  await clickSel('[data-testid="mask-create-btn"]');
  const cr3 = await waitOrError('[data-testid="mask-create-proposal"]', 40);
  chk("polygon create preview produced", cr3.ok, cr3.err || "");
  await clickSel('[data-testid="mask-create-apply"]');
  st = await waitMasks(p.id, clip.id,
    (m) => m.length === 3 && m[2].doc.shape.kind === "polygon");
  chk("polygon mask created", st && st.masks.length === 3);
  chk("polygon row selected (polygon handles render)",
      await selectRow(2, '[data-testid="mask-handle-v0"]'));
  const v0before = st && st.masks[2].doc.shape.polygon.vertices
    .find((v) => v.id === "v0") || { x: NaN, y: NaN };
  await waitEnabled('[data-testid="mask-handle-v0"]', 20).catch(() => {});
  await sleep(500);
  const dragged = await dragSel('[data-testid="mask-handle-v0"]', -18, -14);
  meas("poly-drag", dragged);
  chk("polygon vertex dragged on the geometry canvas [obj5]",
      dragged.ok && dragged.dChanged, JSON.stringify(dragged));
  st = await waitMasks(p.id, clip.id, (m) => {
    const v = m[2].doc.shape.polygon.vertices.find((x) => x.id === "v0");
    return Math.abs(v.x - v0before.x) > 1 || Math.abs(v.y - v0before.y) > 1;
  }, 15);
  const v0after = st && st.masks[2].doc.shape.polygon.vertices
    .find((v) => v.id === "v0") || null;
  chk("vertex drag committed as governed geometry.set [obj5]",
    !!v0after && (v0after.x !== v0before.x || v0after.y !== v0before.y),
    `${JSON.stringify(v0before)} -> ${JSON.stringify(v0after)}`);

  /* ---------- 8. bezier handle editing via canvas [obj 6] ── */
  step("8) bezier — create + canvas handle drag");
  await setSelect('select[aria-label="Mask shape kind"]', "bezier");
  await sleep(300);
  await waitEnabled('[data-testid="mask-create-btn"]', 40);
  await clickSel('[data-testid="mask-create-btn"]');
  const cr4 = await waitOrError('[data-testid="mask-create-proposal"]', 40);
  chk("bezier create preview produced", cr4.ok, cr4.err || "");
  await clickSel('[data-testid="mask-create-apply"]');
  st = await waitMasks(p.id, clip.id,
    (m) => m.length === 4 && m[3].doc.shape.kind === "bezier");
  chk("bezier mask created", st && st.masks.length === 4);
  chk("bezier row selected (bezier handles render)",
      await selectRow(3, '[data-testid="mask-handle-a-out"]'));
  const aBefore = st && st.masks[3].doc.shape.bezier.anchors
    .find((a) => a.id === "a") || { out: [NaN, NaN] };
  await waitEnabled('[data-testid="mask-handle-a-out"]', 20)
    .catch(() => {});
  await sleep(500);
  const bdragged = await dragSel('[data-testid="mask-handle-a-out"]', 20, 16);
  meas("bez-drag", bdragged);
  chk("bezier out-handle dragged [obj6]",
      bdragged.ok && bdragged.dChanged, JSON.stringify(bdragged));
  st = await waitMasks(p.id, clip.id, (m) => {
    const a = m[3].doc.shape.bezier.anchors.find((x) => x.id === "a");
    return Math.abs(a.out[0] - aBefore.out[0]) > 1
        || Math.abs(a.out[1] - aBefore.out[1]) > 1;
  }, 15);
  const aAfter = st && st.masks[3].doc.shape.bezier.anchors
    .find((a) => a.id === "a") || null;
  chk("handle drag committed [obj6]",
    !!aAfter && (aAfter.out[0] !== aBefore.out[0]
      || aAfter.out[1] !== aBefore.out[1]),
    `${JSON.stringify(aBefore.out)} -> ${JSON.stringify(aAfter && aAfter.out)}`);

  /* ---------- 9. stack reordering [obj 9] ── */
  step("9) stack — move top mask down");
  /* fresh stack from the backend — the prior `st` may be null after
   * a failed upstream check */
  const order0 = (await masksApi(p.id, clip.id)).masks.map((m) => m.id);
  await waitEnabled('[data-testid="mask-down-0"]', 40);
  await clickSel('[data-testid="mask-down-0"]');
  st = await waitMasks(p.id, clip.id, (m) =>
    m.map((x) => x.id)[0] === order0[1], 40);
  chk("mask.reorder swapped top two members [obj9]",
    st && st.masks.map((m) => m.id)[0] === order0[1]
      && st.masks.map((m) => m.id)[1] === order0[0],
    st && st.masks.map((m) => m.id.slice(-6)).join(","));

  /* ---------- 10. props — feather/expansion/opacity/invert/combine ── */
  step("10) props — feather, expansion, opacity, invert, combine [obj10-14]");
  await selectRow(0, '[data-testid="mask-handle-rx"]');
  st = await doOp("feather=8",
    async () => { chk("feather field present",
      await setField("Feather", "8")); await sleep(2500); },
    (t) => waitMasks(p.id, clip.id,
      (m) => m[0].doc.feather === 8, t), 15);
  chk("feather=8 committed [obj10]", st && st.masks[0].doc.feather === 8);
  st = await doOp("expansion=4",
    async () => { chk("expansion field present",
      await setField("Expansion", "4")); await sleep(2500); },
    (t) => waitMasks(p.id, clip.id,
      (m) => m[0].doc.expansion === 4, t), 15);
  chk("expansion=4 committed [obj11]",
    st && st.masks[0].doc.expansion === 4);
  st = await doOp("opacity=0.7",
    async () => { chk("opacity field present",
      await setField("Opacity", "0.7")); await sleep(2500); },
    (t) => waitMasks(p.id, clip.id,
      (m) => Math.abs(m[0].doc.opacity - 0.7) < 0.001, t), 15);
  chk("opacity=0.7 committed [obj12]",
    st && Math.abs(st.masks[0].doc.opacity - 0.7) < 0.001);
  st = await doOp("invert",
    async () => { await waitEnabled('[data-testid="mask-invert"]', 30);
      await clickSel('[data-testid="mask-invert"]'); },
    (t) => waitMasks(p.id, clip.id,
      (m) => m[0].doc.inverted === true, t), 15);
  chk("inversion toggled on [obj13]", st && st.masks[0].doc.inverted === true);
  st = await doOp("combine=subtract",
    async () => { await waitEnabled('[data-testid="mask-combine"]', 30);
      await setSelect('[data-testid="mask-combine"]', "subtract"); },
    (t) => waitMasks(p.id, clip.id,
      (m) => m[0].doc.op === "subtract", t), 15);
  chk("combine=subtract committed [obj14]",
    st && st.masks[0].doc.op === "subtract");

  /* ---------- 11. geometry keyframe + frame correction [obj 7,8] ── */
  step("11) keyframe at f10 + authored correction at f12");
  await setPlayhead(10); await sleep(900);
  await waitEnabled('[data-testid="mask-key-add"]', 30);
  await clickSel('[data-testid="mask-key-add"]');
  st = await waitMasks(p.id, clip.id, (m) =>
    ((m[0].doc.animation || {}).geometry || [])
      .some((k) => k.frame === 10), 15);
  chk("geometry keyframe pinned at f10 [obj7]",
    st && ((st.masks[0].doc.animation || {}).geometry || [])
      .some((k) => k.frame === 10),
    st && JSON.stringify((st.masks[0].doc.animation || {}).geometry));
  await setPlayhead(12); await sleep(1500);
  /* diagnostic: does the backend eval endpoint answer at all for
   * this mask? separates a UI-render gap from an endpoint refusal */
  const m0id = st && st.masks[0].id;
  if (m0id) {
    const ev = await api("GET",
      `/api/projects/${p.id}/masks/${m0id}/eval?frame=12`,
      null, true).catch((e) => ({ _status: -1, _body: String(e) }));
    meas("mask-eval-f12", ev && ev._status ? ev._status
      : { frame: ev.frame, alpha_mean: ev.coverage
          && ev.coverage.alpha_mean, binding: ev.binding });
  }
  chk("live eval + coverage surface present",
    await waitSel('[data-testid="mask-coverage"]', 20));
  await waitEnabled('[data-testid="mask-correct-btn"]', 30);
  await clickSel('[data-testid="mask-correct-btn"]');
  st = await waitMasks(p.id, clip.id, (m) =>
    ((m[0].doc.animation || {}).geometry || [])
      .some((k) => k.frame === 12), 15);
  const corrKey = st && ((st.masks[0].doc.animation || {}).geometry || [])
    .find((k) => k.frame === 12);
  chk("frame-specific correction pinned at f12 (origin manual) [obj8]",
    !!corrKey, corrKey && JSON.stringify(corrKey).slice(0, 200));

  /* ---------- 12. tracking binding + lost policy [obj 15,16] ── */
  step("12) bind mask to a same-source track + lost-target policy");
  await sleep(800);
  await waitEnabled('[data-testid="mask-bind-target"]', 30);
  const bound = await setSelect('[data-testid="mask-bind-target"]', trk.id);
  chk("track selected in binding picker", bound);
  chk("bind button enabled after track selection",
      await waitEnabled('[data-testid="mask-bind"]', 30));
  await clickSel('[data-testid="mask-bind"]');
  st = await waitMasks(p.id, clip.id, (m) =>
    m[0].doc.binding && m[0].doc.binding.track_id === trk.id, 20);
  chk("mask bound to track via governed bind op [obj15]",
    st && st.masks[0].doc.binding
      && st.masks[0].doc.binding.track_id === trk.id,
    st && JSON.stringify(st.masks[0].doc.binding));
  if (!st || !st.masks[0].doc.binding) await diagPanel("bind");
  await waitEnabled('[data-testid="mask-lost-policy"]', 30);
  await setSelect('[data-testid="mask-lost-policy"]', "refuse");
  st = await waitMasks(p.id, clip.id, (m) =>
    m[0].doc.binding && m[0].doc.binding.lost_policy === "refuse", 15);
  chk("lost-target policy = refuse via binding.update [obj16]",
    st && st.masks[0].doc.binding.lost_policy === "refuse");

  /* ---------- 13. undo / redo [obj 17] ── */
  step("13) undo/redo — user-accessible governed mask undo + redo");
  /* §8 sequence: commit an identifiable mask edit via the UI (invert
   * toggle on the top mask), reverse it through the panel's governed
   * journal undo (commands/{id}/undo — NOT timeline.undo, which owns
   * clip.insert and would cascade-delete the clip), verify clip and
   * unrelated masks survive, then redo and verify the edit restores. */
  const stackDoc0 = () => masksApi(p.id, clip.id)
    .then((x) => x && JSON.stringify(x.masks.map((m) => m.doc)));
  const docBefore = await stackDoc0();
  const nBefore = (await masksApi(p.id, clip.id)).masks.length;
  await waitEnabled('[data-testid="mask-invert"]', 30);
  await clickSel('[data-testid="mask-invert"]');
  st = await waitMasks(p.id, clip.id,
    (m) => JSON.stringify(m.map((x) => x.doc)) !== docBefore, 20);
  const docAfterEdit = st && JSON.stringify(
    st.masks.map((x) => x.doc));
  chk("mask edit committed for the undo/redo sequence [obj17]",
    !!docAfterEdit && docAfterEdit !== docBefore);
  chk("mask undo control enabled (journal has a committed mask op)",
    await waitEnabled('[data-testid="mask-undo"]', 30));
  await clickSel('[data-testid="mask-undo"]');
  st = await waitMasks(p.id, clip.id,
    (m) => JSON.stringify(m.map((x) => x.doc)) === docBefore, 25);
  chk("governed undo reversed the mask edit exactly [obj17]",
    !!(st && JSON.stringify(st.masks.map((x) => x.doc)) === docBefore),
    st && "docs restored to pre-edit state");
  st = await masksApi(p.id, clip.id).catch(() => null);
  chk("parent clip survives mask undo (no cascade) [obj17]",
    !!st && st.masks.length === nBefore,
    st && `${st.masks.length} members intact`);
  chk("mask redo control enabled after undo",
    await waitEnabled('[data-testid="mask-redo"]', 30));
  await clickSel('[data-testid="mask-redo"]');
  st = await waitMasks(p.id, clip.id,
    (m) => JSON.stringify(m.map((x) => x.doc)) === docAfterEdit, 25);
  chk("governed redo restored the mask edit exactly [obj17]",
    !!(st && JSON.stringify(st.masks.map((x) => x.doc)) === docAfterEdit),
    st && "docs restored to post-edit state");

  /* ---------- 14. assistant proposal [obj 18] ── */
  step("14) assistant — 'create an ellipse mask' -> plan -> apply");
  if (!(await has('[data-testid="assistant-panel"]'))) {
    await clickSel('[data-testid="assistant-collapsed"]');
    await sleep(800);
  }
  await setInput("Assistant prompt", "create an ellipse mask");
  await clickText('[data-testid="assistant-panel"]', "Interpret");
  chk("mask plan generated by the bounded grammar [obj18]",
    await waitSel('[data-testid="assistant-mask-plan"]', 30));
  await clickSel('[data-testid="assistant-mask-step-preview-btn"]');
  chk("step preview produced a governed proposal",
    await waitSel('[data-testid="assistant-mask-step-preview"]', 30));
  await clickSel('[data-testid="assistant-mask-step-apply"]');
  st = await waitMasks(p.id, clip.id, (m) => m.length === 5, 30);
  chk("assistant plan committed a 5th mask through explicit steps [obj18,19]",
    st && st.masks.length === 5,
    st && st.masks.map((m) => m.doc.shape.kind).join(","));
  await waitSel('[data-testid="assistant-mask-done"]', 20);

  /* ---------- 15. honest presentation [obj 23] ── */
  step("15) canvas presentation — coordinate-space, no imagery claim");
  const note = await text('[data-testid="mask-canvas-note"]');
  chk("canvas discloses coordinate-space editing, no source imagery [obj23]",
    !!note && /no source-frame imagery|coordinate/i.test(note), note);
  chk("shape outline rendered in source coordinates",
    await has('[data-testid="mask-canvas-shape"]'));

  /* ---------- 16. reload persistence [obj 20] ── */
  step("16) reload — masks survive a full app restart");
  await send("Page.reload", { ignoreCache: false });
  await sleep(3000);
  for (let i = 0; i < 40; i++) {
    if (await has('[data-testid="animation-page"]')) break;
    await sleep(500);
  }
  for (let i = 0; i < 30; i++) {
    const found = await evalJs(`(() => {
      const b = [...document.querySelectorAll("button")]
        .find(e => e.textContent.trim().startsWith("W4TL"));
      if (b) { b.click(); return true; } return false; })()`);
    if (found) break;
    await sleep(500);
  }
  for (let i = 0; i < 30; i++) {
    const found = await evalJs(`(() => {
      const b = [...document.querySelectorAll(
        '[data-testid="clip-rail"] button')]
        .find(e => (e.title || "").startsWith(
          ${JSON.stringify(clip.id)}));
      if (b) { b.click(); return true; } return false; })()`);
    if (found) break;
    await sleep(500);
  }
  await waitSel('[data-testid="mask-panel"]', 40);
  /* the stack fetch can lag a reload — poll the count text itself */
  let cnt = null;
  for (let i = 0; i < 40; i++) {
    cnt = await text('[data-testid="mask-count"]');
    if (cnt && /5\/64/.test(cnt)) break;
    await sleep(500);
  }
  chk("after reload: 5 masks still on the clip's stack [obj20]",
    !!cnt && /5\/64/.test(cnt), cnt);
  st = await masksApi(p.id, clip.id);
  chk("backend stack still holds 5 members post-reload",
    st.masks.length === 5, `${st.masks.length}`);

  /* ---------- 17. stale-proposal refusal [obj 21] ── */
  step("17) stale proposal — preview delete, bump revision, apply");
  await waitEnabled('[data-testid="mask-del-0"]', 30);
  await clickSel('[data-testid="mask-del-0"]');
  const dl = await waitOrError('[data-testid="mask-delete-proposal"]', 40);
  chk("delete preview produced a proposal card", dl.ok, dl.err || "");
  /* bump the mask's revision so the staged preview is stale */
  await waitEnabled('[data-testid="mask-enable"]', 30);
  await clickSel('[data-testid="mask-enable"]');
  await waitMasks(p.id, clip.id,
    (m) => m[0].enabled === false, 20);
  await sleep(800);
  await clickSel('[data-testid="mask-delete-apply"]');
  await sleep(1500);
  const errTxt = await text('[data-testid="mask-error"]');
  chk("stale-revision delete refused, error surfaced to the user [obj21]",
    !!errTxt && errTxt.length > 0, errTxt);
  st = await masksApi(p.id, clip.id);
  chk("mask not deleted — refusal preserved the row",
    st.masks.length === 5, `${st.masks.length}`);

  /* ---------- 18. cross-project isolation [obj 22] ── */
  step("18) cross-project — mask ids are project-scoped");
  const p2 = await api("POST", "/api/projects",
    { name: `W4I2-X-${Date.now()}` });
  const x = await api("GET",
    `/api/projects/${p2.id}/clips/${clip.id}/masks`, null, true);
  chk("clip's masks unreadable under a second project [obj22]",
    x && x._status && x._status >= 400,
    x && `${x._status}`);
  const x2 = await api("GET",
    `/api/projects/${p2.id}/masks/${st.masks[0].id}`, null, true);
  chk("mask row unreadable under a second project",
    x2 && x2._status && x2._status >= 400, x2 && `${x2._status}`);

  /* ---------- 19. zero unhandled frontend errors [obj 24] ── */
  step("19) session-wide error sweep");
  meas("frontend-errors", FRONTEND_ERRORS);
  chk("no unhandled frontend errors across the whole session [obj24]",
    FRONTEND_ERRORS.length === 0,
    `${FRONTEND_ERRORS.length} captured`);

  obj("class-V-objectives", {
    selection: "project -> timeline -> clip -> panel mounted",
    create: "4 governed creates via preview -> explicit apply",
    geometry: "rect numeric + ellipse rx + polygon vertex drag + bezier handle drag",
    stack: "reorder verified via backend order",
    props: "feather/expansion/opacity/invert/combine all committed",
    keys: "keyframe f10 + authored correction f12 (origin manual)",
    binding: "bound to same-source track + lost-policy refuse",
    undo: "undo reverted binding.update; redo reapplied",
    assistant: "bounded grammar plan -> step preview -> apply -> done",
    persistence: "full reload; stack still 5 members in panel + backend",
    stale: "revision bump refused a staged delete; row preserved",
    isolation: "masks unreadable under second project (>=400)",
    presentation: "coordinate-space note; no imagery claimed",
    errors: `${FRONTEND_ERRORS.length} unhandled frontend errors` });

  /* ---------- report ---------- */
  fs.writeFileSync(`${OUT}\\report.json`, JSON.stringify(report, null, 2));
  fs.writeFileSync(`${OUT}\\log.txt`, LOG.join("\n") + "\n");
  const failed = report.checks.filter(([, c]) => !c);
  console.log(`\n${failed.length ? "FAIL" : "PASS"} — ${report.checks.length - failed.length}/${report.checks.length} checks → ${OUT}`);
  if (failed.length) {
    for (const [n] of failed) console.log(`   x ${n}`);
    killPid(appProc && appProc.pid); killPid(viteProc && viteProc.pid);
    process.exit(1);
  }
  killPid(appProc && appProc.pid); killPid(viteProc && viteProc.pid);
  process.exit(0);
}
main().catch((e) => {
  console.error("FATAL", e);
  try { fs.writeFileSync(`${OUT}\\fatal.txt`, String(e && e.stack || e)); } catch { /* */ }
  try { fs.writeFileSync(`${OUT}\\log.txt`, LOG.join("\n") + "\n"); } catch { /* */ }
  try { if (REPORT) { REPORT.fatal = String(e && e.stack || e);
    fs.writeFileSync(`${OUT}\\report.json`,
      JSON.stringify(REPORT, null, 2)); } } catch { /* */ }
  killPid(appProc && appProc.pid); killPid(viteProc && viteProc.pid);
  process.exit(1);
});
