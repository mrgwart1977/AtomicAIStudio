// W4-I3 Class-U actual-WebView2 tracking-camera integration harness
// (AVEP-4-I3 §24.1). Real runtime: Tauri WebView2 debug exe
// (CDP :9227) + vite dev (:1420, THIS worktree's frontend) + THIS
// worktree's backend sidecar (ATOMIC_* env overrides) + isolated
// data dir.
//
// Deterministic fixture: 160x96 @24fps, 48 frames, textured moving
// box — a trackable target so the binding objectives ride a real
// same-source track (two point tracks: w4hero follows the box,
// w4villain is a static secondary subject).
//
// Class-U coverage (implementation + integration verification):
//   1 runtime healthy + correct worktree
//   2 fixture + project/timeline/clip/camera/track setup
//   3 trackcamera panel mounts on camera selection; honest empty state
//   4 governed binding create via panel (disabled by convention)
//   5 multi-target add / weight / priority / required / remove
//   6 composition — preset + anchor/offset/headroom/leadroom/margins
//   7 pursuit tuning — tau/dead-zone/damping/speed/accel/axes
//   8 adaptive zoom enable + bounds
//   9 confidence + loss policy + reacquire + revision-drift policy
//  10 window + manual override + contribution gate
//  11 enable toggle + honest badge state
//  12 live deterministic eval (resolved + point-only disclosure)
//  13 governed undo/redo through the command journal
//  14 assistant bounded-grammar plan -> step preview -> apply
//  15 stale-proposal refusal
//  16 reload persistence
//  17 cross-project isolation
//  18 zero unhandled frontend errors
//
// Env admission: W4I3_RESERVE_TOKENS = comma-separated guard tokens,
// one unit per counted WebView2 boot. A refused admission aborts
// before launch — there is no invocation path bypassing the guard.
//
// Usage: node cdp-w4i3-trackcam.cjs [PORT] [OUT] [FFMPEG_BIN] [EXE]
const fs = require("fs");
const path = require("path");
const { execFileSync, spawn } = require("child_process");

const PORT = process.argv[2] || "9227";
const RUN = `w4i3-${Date.now()}`;
const OUT = process.argv[3]
  ? path.join(process.argv[3], RUN)
  : `C:/Projects/atomic-ai-studio/AtomicAIStudio-avep3i4/docs/i4-evidence/avep4-i3/wv2-classU/${RUN}`;
const FFMPEG_BIN = process.argv[4]
  || path.resolve("../AtomicAIStudio/backend/vendor/ffmpeg/bin");
const EXE = process.argv[5]
  || path.resolve(
    "../AtomicAIStudio/apps/desktop/src-tauri/target/debug/atomic-dream-engine.exe");
const WORKTREE = "C:\\Projects\\atomic-ai-studio\\AtomicAIStudio-w4i3";
const BACKEND = path.join(WORKTREE, "backend");
const DESKTOP = path.join(WORKTREE, "apps", "desktop");
const PY = path.resolve(
  "C:/Projects/atomic-ai-studio/AtomicAIStudio/backend/.venv/Scripts/python.exe");

const GUARD = process.env.W4I3_GUARD || path.resolve(
  "C:/Projects/atomic-ai-studio/AtomicAIStudio-avep3i4/docs/i4-evidence/avep4-i3/w4i3_guard.py");
const RESERVE_TOKENS = (process.env.W4I3_RESERVE_TOKENS || "")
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
  process.env.TEMP || "C:/Temp", `atomic-w4i3-cdp-${Date.now()}`);
const SIDE_TOKEN = `w4i3cdp-${Date.now()}`;
let API = "http://127.0.0.1:8788", TOKEN = "dev";

/* Declared fixture geometry — 160x96, 48 frames @24fps. The hero box
 * drifts 1px/frame rightward; the villain marker sits still. */
const FW = 160, FH = 96, NF = 48;
const boxAt = (n) => ({ x: 72 + n, y: 40, w: 16, h: 16 });
const heroAt = (n) => [boxAt(n).x + 8, boxAt(n).y + 8];
const VILLAIN = [40, 48];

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
    idempotency_key: `w4i3-${type}-${Date.now()}-${Math.random()}` });
};
const detail = (pid, tid) => api("GET", `/api/projects/${pid}/timelines/${tid}`);
const tcApi = (pid) => api("GET", `/api/projects/${pid}/tracking-cameras`);
const tcEval = (pid, tid, frame) => api("GET",
  `/api/projects/${pid}/timelines/${tid}/trackcamera-eval?frame=${frame}`);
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
/* A click on a still-disabled (or not-yet-mounted) control is a
 * browser no-op — wait for the enabled state first. localBusy clears
 * AFTER the API row lands, so waitBindings alone is not proof the
 * DOM is interactive; e.g. target-add stays disabled until React
 * flushes addTrackId AND the prior commit's busy state clears. */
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
/* Setting a <select>.value to an option that does not exist yet
 * (library lists load async) silently leaves it at "" — wait for
 * the option node before dispatching the change. */
const waitOpt = async (sel, value, tries = 40, ms = 500) => {
  const opt = `${sel} option[value="${value}"]`;
  for (let i = 0; i < tries; i++) {
    if (await has(opt)) return true;
    await sleep(ms);
  }
  return false;
};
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
/* A click on a still-disabled control is a browser no-op — wait for
 * the enabled state first (localBusy clears AFTER the API row lands,
 * so waitBindings alone is not proof the DOM is interactive). */
const clickInput = async (label, tries = 30) => {
  const sel = `input[aria-label="${label}"]`;
  if (!(await waitEnabled(sel, tries))) return false;
  return evalJs(`(() => {
    const e = document.querySelector(${JSON.stringify(sel)});
    if (!e) return false; e.click(); return true; })()`);
};
/* Panel state text lags the API row (the panel's own refresh lands
 * after the commit) — poll the DOM text until the phrase appears. */
const waitText = async (sel, re, tries = 30) => {
  let t = null;
  for (let i = 0; i < tries; i++) {
    t = await text(sel);
    if (t && re.test(t)) return t;
    await sleep(400);
  }
  return t;
};
/* Panel ops pin binding.revision captured from the panel prop — the
 * API row landing (waitBindings) does NOT prove the panel's own
 * refresh flushed. Sync on the panel's `rev N` state text before the
 * next panel-driven commit or it 409s on a stale expected_revision.
 * If the panel's post-commit refresh never flushes (its async
 * refresh() can lag or fail under load), force a remount via camera
 * re-select — remount re-fetches the binding library, so the next
 * commit pins the live revision either way. */
const syncRev = async (rows, camId, tries = 30) => {
  const b = bindingFor(rows, camId);
  if (!b) return false;
  const re = new RegExp(`rev ${b.revision}[^0-9]`);
  let t = await waitText('[data-testid="trackcamera-state"]', re, tries);
  if (t && re.test(t)) return true;
  await setSelect('select[aria-label="Camera"]', "");
  await waitOpt('select[aria-label="Camera"]', camId);
  await setSelect('select[aria-label="Camera"]', camId);
  await waitSel('[data-testid="trackcamera-panel"]', 40);
  t = await waitText('[data-testid="trackcamera-state"]', re, tries);
  return !!t && re.test(t);
};
const setField = async (label, value) => {
  await waitEnabled(`input[aria-label="${label}"]`, 40);
  return setInput(label, value);
};
const setPlayhead = (frame) => evalJs(`(async () => {
  const { useApp } = await import("/src/stores/appStore.ts");
  useApp.setState({ editFrame: ${frame} });
  return true; })()`);

/* Wait until the backend binding library matches a predicate —
 * returns null on timeout (callers treat null as FAIL). */
const waitBindings = async (pid, pred, tries = 40) => {
  let out = null;
  for (let i = 0; i < tries; i++) {
    out = await tcApi(pid).catch(() => null);
    if (out && pred(out)) return out;
    await sleep(400);
  }
  const err = await text('[data-testid="trackcamera-error"]')
    .catch(() => null);
  if (err) LOG.push(`   diag trackcamera-error=${err}`);
  LOG.push(`   diag last-bindings=${JSON.stringify(
    out && out.map((b) => ({ id: b.id.slice(-6), rev: b.revision,
      en: b.enabled, tgts: b.spec.targets.length }))).slice(0, 500)}`);
  return null;
};
const bindingFor = (rows, camId) =>
  (rows || []).find((b) => b.camera_id === camId) || null;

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
  step("0) runtime — vite dev :1420 + WebView2 debug exe + w4i3 sidecar");
  killApp(); freePort(1420); await sleep(2000);
  await launchVite();
  ok("vite dev serving :1420");
  /* fail closed: the served worktree MUST contain the W4-I3 code —
   * a foreign build answers :1420 identically. */
  const mod = await fetch(
    "http://localhost:1420/src/features/workspace/anim/TrackCameraPanel.tsx")
    .then((r) => r.text()).catch(() => "");
  if (!mod.includes("trackcamera-panel")) {
    console.log("REFUSED: :1420 serves a build without "
      + "TrackCameraPanel — wrong worktree; aborting before "
      + "counted launch");
    killPid(viteProc && viteProc.pid); process.exit(2);
  }
  ok("served TrackCameraPanel contains trackcamera-panel (correct worktree)");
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
  chk("runtime — vite + WebView2 + w4i3 sidecar healthy",
    !!health, `${API} v${health.version || "?"}`);

  /* ---------- 1. fixture ---------- */
  step("1) fixture — textured moving box + static marker");
  const MD = `${OUT}\\media`; fs.mkdirSync(MD, { recursive: true });
  const dirF = `${MD}\\src.d`; fs.mkdirSync(dirF, { recursive: true });
  for (let n = 0; n < NF; n++)
    fs.writeFileSync(`${dirF}\\f${String(n).padStart(4, "0")}.pgm`,
      pgmFrame(n));
  const vid = `${MD}\\w4tcam.mp4`;
  ffmpeg(["-y", "-v", "error", "-framerate", "24",
    "-i", `${dirF}\\f%04d.pgm`,
    "-c:v", "libopenh264", "-pix_fmt", "yuv420p", vid]);
  const pr = ffprobe(vid);
  const vstr = pr.streams.find((s) => s.codec_type === "video");
  chk("fixture — h264 160x96 48f @24fps",
    vstr.width === FW && vstr.height === FH
    && Number(vstr.nb_frames) === NF,
    `${vstr.codec_name} ${vstr.width}x${vstr.height} ${vstr.nb_frames}f`);

  /* ---------- 2. project + import + timeline + clip + camera + tracks ── */
  step("2) project + import + timeline + clip + camera + tracks (API setup)");
  const p = await api("POST", "/api/projects",
    { name: `W4I3-${Date.now()}` });
  const ra = await commit(p.id, "asset.import",
    { source_path: path.resolve(vid), kind: "video" });
  await waitJob(p.id, ra.job_id);
  const assets = (await api("GET",
    `/api/projects/${p.id}/assets?limit=50`)).items;
  const aVid = assets.find((a) => a.name.includes("w4tcam"));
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
  await commit(p.id, "camera.create",
    { name: "W4Cam", enabled: true });
  const cam = (await api("GET", `/api/projects/${p.id}/cameras`))
    .find((c) => c.name === "W4Cam");
  chk("enabled camera created for the fallback assignment",
    !!cam && cam.enabled === true, cam && cam.id.slice(-8));
  await commit(p.id, "timeline.camera.assign", {
    timeline_id: tl.id, shot_id: null, camera_id: cam.id,
    expected_timeline: { id: tl.id, revision: d.revision } });
  d = await detail(p.id, tl.id);
  const fb = (d.camera_assignments || [])
    .find((a) => a.shot_id === null);
  chk("timeline fallback camera assigned",
    !!fb && fb.camera_id === cam.id,
    JSON.stringify(d.camera_assignments).slice(0, 160));
  /* two same-source point tracks — the hero follows the box, the
   * villain rides the static marker. Corrections pin real source
   * positions so eval has eligible interpolated observations. */
  await commit(p.id, "track.create", {
    kind: "point", source_asset_id: aVid.id, clip_id: clip.id,
    anchor: { frame: 0, point: heroAt(0) },
    enabled: true, name: "w4hero" });
  await commit(p.id, "track.create", {
    kind: "point", source_asset_id: aVid.id, clip_id: clip.id,
    anchor: { frame: 0, point: VILLAIN },
    enabled: true, name: "w4villain" });
  const trks = await api("GET", `/api/projects/${p.id}/tracks`);
  const tHero = trks.find((t) => t.name === "w4hero");
  const tVil = trks.find((t) => t.name === "w4villain");
  chk("two same-source tracks created", !!tHero && !!tVil,
    `${tHero && tHero.id.slice(-6)} / ${tVil && tVil.id.slice(-6)}`);
  for (const f of [12, 24, 36, 47])
    await commit(p.id, "track.ops", { track_id: tHero.id,
      operations: [{ op: "trk.correct", frame: f,
        geometry: { point: heroAt(f) } }] });
  for (const f of [12, 24, 36, 47])
    await commit(p.id, "track.ops", { track_id: tVil.id,
      operations: [{ op: "trk.correct", frame: f,
        geometry: { point: VILLAIN } }] });
  ok("tracked observations pinned at f0/12/24/36/47 for both tracks");

  /* ---------- 3. UI — animation page -> clip -> camera -> panel ── */
  step("3) UI — animation workspace + clip + camera selection");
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
  /* select the W4Cam camera in the camera library — the tracking
   * panel renders inside the selected camera's inspector */
  await waitSel('select[aria-label="Camera"]', 30);
  chk("camera option listed in the library select",
    await waitOpt('select[aria-label="Camera"]', cam.id));
  await setSelect('select[aria-label="Camera"]', cam.id);
  const panelUp = await waitSel('[data-testid="trackcamera-panel"]', 40);
  chk("tracking-camera panel mounted on camera selection", panelUp);
  chk("honest no-binding state (create control + note)",
    await waitSel('[data-testid="trackcamera-create"]', 20));

  /* ---------- 4. governed create ── */
  step("4) governed create — binding committed DISABLED");
  chk("create control enabled",
    await waitEnabled('[data-testid="trackcamera-create"]', 40));
  await clickSel('[data-testid="trackcamera-create"]');
  let rows = await waitBindings(p.id,
    (r) => r.some((b) => b.camera_id === cam.id), 30);
  const b0 = bindingFor(rows, cam.id);
  chk("trackcamera.create committed via panel",
    !!b0 && b0.enabled === false && b0.contract === "trackcamera/v1",
    b0 && `rev${b0.revision} en=${b0.enabled}`);
  const stTxt0 = await waitText(
    '[data-testid="trackcamera-state"]', /disabled/i, 30);
  chk("panel state shows the disabled binding",
    !!stTxt0 && /disabled/i.test(stTxt0), stTxt0 && stTxt0.slice(0, 80));

  /* ---------- 5. targets ── */
  step("5) targets — add both tracks, weight, priority, required, remove");
  await waitEnabled('select[aria-label="Add target track"]', 30);
  chk("hero track option listed for targeting",
    await waitOpt('select[aria-label="Add target track"]', tHero.id));
  await setSelect('select[aria-label="Add target track"]', tHero.id);
  await clickSel('[data-testid="trackcamera-target-add"]');
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.targets.length === 1; }, 30);
  chk("hero target added via governed tcam.target.add",
    !!rows && bindingFor(rows, cam.id).spec.targets[0]
      .track_id === tHero.id);
  await syncRev(rows, cam.id);
  chk("villain track option listed for targeting",
    await waitOpt('select[aria-label="Add target track"]', tVil.id));
  await setSelect('select[aria-label="Add target track"]', tVil.id);
  await clickSel('[data-testid="trackcamera-target-add"]');
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.targets.length === 2; }, 30);
  chk("villain target added (two-target group)",
    !!rows && bindingFor(rows, cam.id).spec.targets.length === 2);
  chk("weight field present for edit",
    await setField("w", "2")); await sleep(2000);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && Math.abs(b.spec.targets[0].weight - 2) < 0.001; }, 20);
  chk("target weight=2 committed via governed op",
    !!rows, rows && bindingFor(rows, cam.id).spec.targets[0].weight);
  chk("priority field present for edit",
    await setField("pri", "1")); await sleep(2000);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.targets[0].priority === 1; }, 20);
  chk("target priority=1 committed via governed op",
    !!rows, rows && bindingFor(rows, cam.id).spec.targets[0].priority);
  await clickInput(`required for ${tVil.id}`);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    const t = b && b.spec.targets.find((x) => x.track_id === tVil.id);
    return t && t.required === false; }, 20);
  chk("villain marked optional (required=false)",
    !!rows, rows && JSON.stringify(
      bindingFor(rows, cam.id).spec.targets.map(
        (t) => ({ id: t.track_id.slice(-6), r: t.required }))));

  /* ---------- 6. composition ── */
  step("6) composition — preset, anchor, offsets, margins, strength");
  await syncRev(rows, cam.id);
  await waitEnabled('select[aria-label="Composition preset"]', 30);
  /* D05 — center composition actually selected and committed. */
  await setSelect('select[aria-label="Composition preset"]',
    "center");
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.composition.preset === "center"; }, 20);
  chk("composition preset=center committed",
    !!rows, rows && bindingFor(rows, cam.id).spec.composition.preset);
  /* D06 — left/right-third selection; the final preset stays
   * right_third so the step-12 canonical eval exercises
   * right-third framing. */
  await syncRev(rows, cam.id);
  await waitEnabled('select[aria-label="Composition preset"]', 30);
  await setSelect('select[aria-label="Composition preset"]',
    "left_third");
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.composition.preset === "left_third"; }, 20);
  chk("composition preset=left_third committed",
    !!rows, rows && bindingFor(rows, cam.id).spec.composition.preset);
  await syncRev(rows, cam.id);
  await waitEnabled('select[aria-label="Composition preset"]', 30);
  await setSelect('select[aria-label="Composition preset"]',
    "right_third");
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.composition.preset === "right_third"; }, 20);
  chk("composition preset=right_third committed",
    !!rows, rows && bindingFor(rows, cam.id).spec.composition.preset);
  await syncRev(rows, cam.id);
  chk("offset-x field present for edit",
    await setField("off x", "8")); await sleep(2000);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && Math.abs(b.spec.composition.offset_x - 8) < 0.001; }, 20);
  chk("custom offset x=8 committed",
    !!rows, rows && bindingFor(rows, cam.id).spec.composition.offset_x);
  await waitEnabled('select[aria-label="Headroom mode"]', 30);
  await setSelect('select[aria-label="Headroom mode"]', "fraction");
  chk("headroom fraction field present",
    await setField("hr frac", "0.15")); await sleep(2000);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    const h = b && b.spec.composition.headroom;
    return h && h.mode === "fraction"
      && Math.abs(h.fraction - 0.15) < 0.001; }, 20);
  chk("headroom=fraction 0.15 committed",
    !!rows, rows && JSON.stringify(
      bindingFor(rows, cam.id).spec.composition.headroom));
  await waitEnabled('select[aria-label="Lead-room mode"]', 30);
  await setSelect('select[aria-label="Lead-room mode"]', "auto");
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.composition.lead_room.mode === "auto"; }, 20);
  chk("lead-room mode=auto committed",
    !!rows, rows && bindingFor(rows, cam.id).spec.composition
      .lead_room.mode);
  chk("safe-margin x field present",
    await setField("margin x", "0.06")); await sleep(2000);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && Math.abs(b.spec.composition.safe_margin_x - 0.06)
      < 0.001; }, 20);
  chk("safe margin x=0.06 committed",
    !!rows, rows && bindingFor(rows, cam.id).spec.composition
      .safe_margin_x);
  chk("strength field present",
    await setField("strength", "0.8")); await sleep(2000);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && Math.abs(b.spec.composition.strength - 0.8) < 0.001; }, 20);
  chk("pursuit strength=0.8 committed",
    !!rows, rows && bindingFor(rows, cam.id).spec.composition.strength);

  /* ---------- 7. pursuit tuning ── */
  step("7) tuning — tau, dead zone, damping, speed, accel, axes");
  chk("tau field present", await setField("tau s", "0.4"));
  await sleep(2000);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && Math.abs(b.spec.smoothing.tau_seconds - 0.4) < 0.001; }, 20);
  chk("tau_seconds=0.4 committed",
    !!rows, rows && bindingFor(rows, cam.id).spec.smoothing.tau_seconds);
  chk("dead-zone w field present", await setField("dz w", "0.1"));
  await sleep(2000);
  chk("damping field present", await setField("damping", "0.2"));
  await sleep(2000);
  chk("max-speed field present", await setField("max v", "300"));
  await sleep(2000);
  chk("max-accel field present", await setField("max a", "1500"));
  await sleep(2000);
  await waitEnabled('select[aria-label="Pursuit axes"]', 30);
  await setSelect('select[aria-label="Pursuit axes"]', "x");
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    const s = b && b.spec.smoothing;
    return s && s.axes === "x"
      && Math.abs(s.dead_zone_w - 0.1) < 0.001
      && Math.abs(s.damping - 0.2) < 0.001
      && s.max_speed === 300 && s.max_accel === 1500; }, 25);
  chk("dead-zone/damping/speed/accel/axes=x all committed",
    !!rows, rows && JSON.stringify(
      bindingFor(rows, cam.id).spec.smoothing));

  /* ---------- 8. adaptive zoom ── */
  step("8) adaptive zoom — enable + bounds");
  chk("adaptive zoom checkbox enabled", await clickInput("Adaptive zoom"));
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.zoom.enabled === true; }, 20);
  chk("adaptive zoom enabled via governed tcam.zoom",
    !!rows && bindingFor(rows, cam.id).spec.zoom.enabled === true);
  chk("max-zoom field present", await setField("max z", "1.8"));
  await sleep(2000);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && Math.abs(b.spec.zoom.max_zoom - 1.8) < 0.001; }, 20);
  chk("max_zoom=1.8 committed",
    !!rows, rows && bindingFor(rows, cam.id).spec.zoom.max_zoom);

  /* ---------- 9. confidence + loss ── */
  step("9) confidence + loss policy + reacquire + revision drift");
  chk("confidence field present", await setField("conf ≥", "0.3"));
  await sleep(2000);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && Math.abs(b.spec.confidence.min - 0.3) < 0.001; }, 20);
  chk("confidence.min=0.3 committed",
    !!rows, rows && bindingFor(rows, cam.id).spec.confidence.min);
  await waitEnabled('select[aria-label="Tracking-loss policy"]', 30);
  await setSelect('select[aria-label="Tracking-loss policy"]',
    "refuse");
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.loss.policy === "refuse"; }, 20);
  chk("loss policy=refuse committed",
    !!rows, rows && bindingFor(rows, cam.id).spec.loss.policy);
  /* D20 — authored fallback policy exercised too: hold_last,
   * authored and refuse are all actually selected/committed. */
  await syncRev(rows, cam.id);
  await waitEnabled('select[aria-label="Tracking-loss policy"]', 30);
  await setSelect('select[aria-label="Tracking-loss policy"]',
    "authored");
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.loss.policy === "authored"; }, 20);
  chk("loss policy=authored committed (camera fallback)",
    !!rows, rows && bindingFor(rows, cam.id).spec.loss.policy);
  await syncRev(rows, cam.id);
  await waitEnabled('select[aria-label="Tracking-loss policy"]', 30);
  await setSelect('select[aria-label="Tracking-loss policy"]',
    "hold_last");
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.loss.policy === "hold_last"; }, 20);
  chk("loss policy back to hold_last",
    !!rows, rows && bindingFor(rows, cam.id).spec.loss.policy);
  chk("reacquire field present", await setField("reacq f", "8"));
  await sleep(2000);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.loss.reacquire_frames === 8; }, 20);
  chk("reacquire_frames=8 committed",
    !!rows, rows && bindingFor(rows, cam.id).spec.loss.reacquire_frames);
  await waitEnabled('select[aria-label="Track revision-drift policy"]',
    30);
  await setSelect('select[aria-label="Track revision-drift policy"]',
    "strict");
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.loss.revision_policy === "strict"; }, 20);
  chk("revision-drift policy=strict committed",
    !!rows, rows && bindingFor(rows, cam.id).spec.loss.revision_policy);

  /* ---------- 10. window + override ── */
  step("10) window + manual override + contribution gate");
  chk("window-from field present", await setField("from f", "0"));
  await sleep(1500);
  chk("window-to field present", await setField("to f", "47"));
  await sleep(2000);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.window.from_frame === 0
      && b.spec.window.to_frame === 47; }, 20);
  chk("window [0,47] committed",
    !!rows, rows && JSON.stringify(
      bindingFor(rows, cam.id).spec.window));
  chk("override checkbox enabled",
    await clickInput("Tracking-camera override"));
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.override.enabled === true; }, 20);
  chk("manual override enabled", !!rows);
  chk("override dx field present", await setField("dx", "5"));
  await sleep(1500);
  chk("override dy field present", await setField("dy", "-3"));
  await sleep(2000);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    const o = b && b.spec.override;
    return o && o.dx === 5 && o.dy === -3
      && o.contribution_enabled === true; }, 20);
  chk("override dx=5 dy=-3 committed (contribution stays enabled)",
    !!rows, rows && JSON.stringify(
      bindingFor(rows, cam.id).spec.override));
  /* D23 — applicable override reset: unchecking commits enabled:false
   * without touching spec.targets or the track observations. */
  await syncRev(rows, cam.id);
  chk("override reset control interactive",
    await clickInput("Tracking-camera override"));
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.override.enabled === false; }, 20);
  chk("override reset committed — targets unmutated",
    !!rows && bindingFor(rows, cam.id).spec.targets.length === 2);

  /* ---------- 11. enable + badge ── */
  step("11) enable toggle — binding live on an enabled camera");
  await syncRev(rows, cam.id);
  await clickSel('[data-testid="trackcamera-enable-toggle"]');
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.enabled === true; }, 25);
  chk("binding enabled via governed tcam.enable", !!rows);
  const stTxt = await waitText(
    '[data-testid="trackcamera-state"]', /enabled/, 30);
  chk("panel state announces enabled",
    !!stTxt && /enabled/.test(stTxt), stTxt);

  /* ---------- 12. live eval ── */
  step("12) live deterministic eval at the playhead");
  await setPlayhead(6); await sleep(1200);
  let evTxt = null;
  for (let i = 0; i < 30; i++) {
    evTxt = await text('[data-testid="trackcamera-eval-status"]');
    if (evTxt && /resolved|held/.test(evTxt)) break;
    await sleep(400);
  }
  chk("panel eval shows resolved/held at tl f6",
    !!evTxt && /resolved|held/.test(evTxt), evTxt);
  chk("point-only limitation honestly disclosed",
    !!evTxt && /point-only/.test(evTxt), evTxt);
  const evApi = await tcEval(p.id, tl.id, 6);
  chk("backend eval endpoint agrees — resolved, 2/2 targets",
    evApi && evApi.evaluated
      && (evApi.evaluated.status === "resolved"
        || evApi.evaluated.status === "held")
      && evApi.evaluated.targets.length === 2
      && evApi.evaluated.targets.every((t) => t.valid),
    evApi && `${evApi.evaluated && evApi.evaluated.status} ` +
      `${evApi.evaluated && evApi.evaluated.targets
        .filter((t) => t.valid).length} valid`);
  meas("eval-f6", evApi && {
    status: evApi.evaluated.status,
    offset: evApi.evaluated.offset,
    zoom: evApi.evaluated.zoom,
    look_at: evApi.evaluated.look_at,
    flags: evApi.evaluated.flags });
  const evOut = await tcEval(p.id, tl.id, 47 + 60);
  chk("out-of-window eval reports out_of_scope honestly",
    evOut && evOut.evaluated
      && evOut.evaluated.status === "out_of_scope",
    evOut && evOut.evaluated && evOut.evaluated.status);

  /* ---------- 13. governed undo/redo ── */
  step("13) governed undo/redo via the command journal");
  /* the journal lists newest-first — the first committed ops row IS
   * the latest trackcamera.ops commit. */
  const cmds = await api("GET",
    `/api/projects/${p.id}/commands?limit=50`);
  const lastOps = (cmds.items || cmds)
    .find((c) => c.command_type === "trackcamera.ops"
      && c.status === "committed");
  chk("a committed trackcamera.ops exists in the journal",
    !!lastOps, `${lastOps && lastOps.id.slice(-8)} ` +
      `${lastOps && JSON.stringify(lastOps.payload_json.operations)}`);
  /* the newest ops commit is the enable toggle — its undo flips
   * enabled back off; redo re-applies it forward. */
  const opJson = JSON.stringify(
    (lastOps.payload_json.operations || []));
  chk("the targeted commit is the enable op (deterministic undo)",
    /tcam\.enable/.test(opJson), opJson);
  await api("POST",
    `/api/projects/${p.id}/commands/${lastOps.id}/undo`);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.enabled === false; }, 25);
  chk("undo reversed the enable exactly — binding inert again",
    !!rows, rows && `en=${bindingFor(rows, cam.id).enabled}`);
  rows = await tcApi(p.id);
  chk("parent binding survives the undo (no cascade)",
    !!bindingFor(rows, cam.id));
  await api("POST",
    `/api/projects/${p.id}/commands/${lastOps.id}/redo`);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.enabled === true; }, 25);
  chk("redo restored the enable — coherent journal state",
    !!rows, rows && `en=${bindingFor(rows, cam.id).enabled} ` +
      `rev${bindingFor(rows, cam.id).revision}`);

  /* ---------- 13b. single-subject follow (D04) ──
   * API undo/redo left the panel's binding row stale — remount it
   * via camera re-select (the step-15 resync convention), then
   * governed-remove the villain, canonically eval the lone hero,
   * and restore the group spec. */
  step("13b) single-subject — governed target.remove, eval, restore");
  await setSelect('select[aria-label="Camera"]', "");
  await waitOpt('select[aria-label="Camera"]', cam.id);
  await setSelect('select[aria-label="Camera"]', cam.id);
  chk("panel remounted for the single-subject pass",
    await waitSel('[data-testid="trackcamera-panel"]', 40));
  await waitText('[data-testid="trackcamera-state"]', /rev/, 30);
  const rmOk = await evalJs(`(() => {
    const req = document.querySelector(
      'input[aria-label="required for ${tVil.id}"]');
    const row = req && req.closest('div');
    const b = row && row.querySelector(
      'button[title="Remove this target"]');
    if (b && !b.disabled) { b.click(); return true; }
    return false; })()`);
  chk("villain remove control interactive", !!rmOk);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.targets.length === 1
      && b.spec.targets[0].track_id === tHero.id; }, 20);
  chk("villain removed via governed tcam.target.remove",
    !!rows, rows && JSON.stringify(
      bindingFor(rows, cam.id).spec.targets
        .map((t) => t.track_id.slice(-6))));
  await syncRev(rows, cam.id);
  const ev1 = await tcEval(p.id, tl.id, 6);
  chk("single-subject eval resolves the lone hero target",
    ev1 && ev1.evaluated
      && (ev1.evaluated.status === "resolved"
        || ev1.evaluated.status === "held")
      && ev1.evaluated.targets.length === 1
      && ev1.evaluated.targets[0].valid,
    ev1 && `${ev1.evaluated && ev1.evaluated.status} ` +
      `${ev1.evaluated && ev1.evaluated.targets
          .filter((t) => t.valid).length}/1 valid`);
  meas("eval-f6-single", ev1 && ev1.evaluated && {
    status: ev1.evaluated.status,
    offset: ev1.evaluated.offset,
    zoom: ev1.evaluated.zoom,
    look_at: ev1.evaluated.look_at,
    flags: ev1.evaluated.flags });
  await syncRev(rows, cam.id);
  chk("villain track re-listed for targeting",
    await waitOpt('select[aria-label="Add target track"]', tVil.id));
  await setSelect('select[aria-label="Add target track"]', tVil.id);
  await clickSel('[data-testid="trackcamera-target-add"]');
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.targets.length === 2; }, 20);
  chk("villain re-added — two-target group restored",
    !!rows && bindingFor(rows, cam.id).spec.targets.length === 2);
  await syncRev(rows, cam.id);
  await clickInput(`required for ${tVil.id}`);
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    const t = b && b.spec.targets.find(
      (x) => x.track_id === tVil.id);
    return t && t.required === false; }, 20);
  chk("villain restored optional (required=false)",
    !!rows, rows && JSON.stringify(
      bindingFor(rows, cam.id).spec.targets.map(
        (t) => ({ id: t.track_id.slice(-6), r: t.required }))));

  /* ---------- 14. assistant bounded plan ── */
  step("14) assistant — bounded tracking-camera plan -> preview -> apply");
  if (!(await has('[data-testid="assistant-panel"]'))) {
    await clickSel('[data-testid="assistant-collapsed"]');
    await sleep(800);
  }
  /* 'frame the group' → group recipe + every clip track — an
   * ops-only reconfigure on the already-bound camera (no create). */
  await setInput("Assistant prompt", "frame the group");
  await clickText('[data-testid="assistant-panel"]', "Interpret");
  chk("trackcam plan generated by the bounded grammar",
    await waitSel('[data-testid="assistant-trackcam-plan"]', 30));
  chk("plan is ops-only (camera already bound — no re-create)",
    await waitSel('[data-testid="assistant-trackcam-step-0"]', 20)
      && !(await has('[data-testid="assistant-trackcam-step-1"]')));
  await clickSel('[data-testid="assistant-trackcam-step-preview-btn"]');
  chk("step preview produced a governed proposal",
    await waitSel('[data-testid="assistant-trackcam-step-preview"]', 30));
  await clickSel('[data-testid="assistant-trackcam-step-apply"]');
  rows = await waitBindings(p.id, (r) => {
    const b = bindingFor(r, cam.id);
    return b && b.spec.targets.length === 2
      && b.spec.composition.preset === "group_center"; }, 30);
  chk("assistant ops committed — group framing on both tracks",
    !!rows, rows && `${bindingFor(rows, cam.id).spec.targets.length}` +
      ` targets preset=${bindingFor(rows, cam.id).spec.composition.preset}`);

  /* ---------- 15. stale-proposal refusal ── */
  step("15) stale delete — preview, bump revision, apply refuses");
  /* The panel mirrors bindings on mount + its own commits — journal
   * undo/redo and the assistant apply are external, so its row is
   * stale now. Re-select the camera: the inspector remounts the
   * panel, which re-fetches the binding library. */
  await setSelect('select[aria-label="Camera"]', "");
  await waitOpt('select[aria-label="Camera"]', cam.id);
  await setSelect('select[aria-label="Camera"]', cam.id);
  chk("panel remounted after camera re-select",
    await waitSel('[data-testid="trackcamera-panel"]', 40));
  await waitText('[data-testid="trackcamera-state"]', /rev/, 30);
  await clickText('[data-testid="trackcamera-panel"]', "Delete…");
  chk("delete preview produced a proposal card",
    await waitSel('[data-testid="trackcamera-delete-proposal"]', 30));
  /* bump the binding revision so the staged preview is stale */
  const bNow = bindingFor(await tcApi(p.id), cam.id);
  await commit(p.id, "trackcamera.ops", {
    binding_id: bNow.id,
    expected_binding_revision: bNow.revision,
    operations: [{ op: "tcam.damping", damping: 0.25 }] });
  await sleep(800);
  await clickText('[data-testid="trackcamera-delete-proposal"]',
    "Apply delete");
  await sleep(1800);
  const errTxt = await text('[data-testid="trackcamera-error"]');
  chk("stale-revision delete refused, error surfaced",
    !!errTxt && errTxt.length > 0, errTxt);
  rows = await tcApi(p.id);
  chk("binding row preserved after the refusal",
    !!bindingFor(rows, cam.id));

  /* ---------- 16. reload persistence ── */
  step("16) reload — binding survives a full app restart");
  const specJson = JSON.stringify(
    bindingFor(rows, cam.id).spec);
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
  await waitSel('select[aria-label="Camera"]', 30);
  chk("camera option listed after reload",
    await waitOpt('select[aria-label="Camera"]', cam.id));
  await setSelect('select[aria-label="Camera"]', cam.id);
  chk("trackcamera panel remounted after reload",
    await waitSel('[data-testid="trackcamera-panel"]', 40));
  const stTxt2 = await waitText(
    '[data-testid="trackcamera-state"]', /enabled/, 30);
  chk("after reload: enabled binding still mounted [rev+state]",
    !!stTxt2 && /enabled/.test(stTxt2), stTxt2);
  rows = await tcApi(p.id);
  const bPost = bindingFor(rows, cam.id);
  chk("backend binding + spec survive the reload",
    !!bPost && bPost.enabled === true
      && bPost.spec.targets.length === 2
      && JSON.stringify(bPost.spec) === specJson,
    bPost && `${bPost.spec.targets.length} targets rev${bPost.revision}`);

  /* ---------- 16b. shared badge on the professional surface ── */
  step("16b) shared badge — preview-off disclosure on the timeline clip");
  /* The TrackCamBadge renders on the Professional/Guided clip
   * surfaces (same row as FollowBadge) — never on the Animation
   * inspector. App.tsx reads location.hash once at mount (no
   * hashchange listener), so the real gesture is the nav tab. */
  for (let i = 0; i < 30; i++) {
    const found = await evalJs(`(() => {
      const b = [...document.querySelectorAll(
        'nav[aria-label="Workspace"] button')]
        .find(e => e.textContent.trim() === "Professional");
      if (b) { b.click(); return true; } return false; })()`);
    if (found) break;
    await sleep(500);
    if (i === 29) throw new Error("Professional tab never found");
  }
  for (let i = 0; i < 40; i++) {
    if (await has('[data-testid="timeline-page"]')) break;
    await sleep(500);
    if (i === 39) throw new Error("timeline page never mounted");
  }
  chk("professional timeline surface mounted", true);
  for (let i = 0; i < 30; i++) {
    const found = await evalJs(`(() => {
      const b = [...document.querySelectorAll("button")]
        .find(e => e.textContent.trim().startsWith("W4TL"));
      if (b) { b.click(); return true; } return false; })()`);
    if (found) break;
    await sleep(500);
    if (i === 29) throw new Error("W4TL never listed on timeline page");
  }
  for (let i = 0; i < 30; i++) {
    const found = await evalJs(`(() => {
      const b = [...document.querySelectorAll(
        '[data-testid="lane-clip"]')].find(e => !e.closest(
          '[data-testid="drag-ghost"],[data-testid="trim-ghost"]'));
      if (b) { b.click(); return true; } return false; })()`);
    if (found) break;
    await sleep(500);
    if (i === 29) throw new Error("lane clip never listed");
  }
  const badge = await waitSel('[data-testid="trackcamera-badge"]', 30);
  const badgeTxt = badge
    ? await text('[data-testid="trackcamera-badge"]') : null;
  chk("shared badge announces preview-off on the enabled binding",
    !!badgeTxt && /preview-off/.test(badgeTxt), badgeTxt);

  /* ---------- 16c. shared surface — Guided Edit continuity ── */
  step("16c) shared badge — Guided Edit preserves the binding");
  for (let i = 0; i < 30; i++) {
    const found = await evalJs(`(() => {
      const b = [...document.querySelectorAll(
        'nav[aria-label="Workspace"] button')]
        .find(e => e.textContent.trim() === "Guided Edit");
      if (b) { b.click(); return true; } return false; })()`);
    if (found) break;
    await sleep(500);
    if (i === 29) throw new Error("Guided Edit tab never found");
  }
  for (let i = 0; i < 40; i++) {
    if (await has('[data-testid="guided-edit-page"]')) break;
    await sleep(500);
    if (i === 39) throw new Error("guided edit page never mounted");
  }
  chk("guided edit surface mounted", true);
  for (let i = 0; i < 30; i++) {
    const found = await evalJs(`(() => {
      const b = [...document.querySelectorAll("button")]
        .find(e => e.textContent.trim().startsWith("W4TL"));
      if (b) { b.click(); return true; } return false; })()`);
    if (found) break;
    await sleep(500);
    if (i === 29) throw new Error("W4TL never listed on guided edit");
  }
  chk("guided edit timeline selection preserved", true);
  const gBadge = await waitSel('[data-testid="trackcamera-badge"]', 30);
  const gBadgeTxt = gBadge
    ? await text('[data-testid="trackcamera-badge"]') : null;
  chk("guided edit badge preserves preview-off disclosure",
    !!gBadgeTxt && /preview-off/.test(gBadgeTxt), gBadgeTxt);

  /* ---------- 17. cross-project isolation ── */
  step("17) cross-project — binding rows are project-scoped");
  const p2 = await api("POST", "/api/projects",
    { name: `W4I3-X-${Date.now()}` });
  const x1 = await api("GET",
    `/api/projects/${p2.id}/tracking-cameras/${bPost.id}`, null, true);
  chk("binding row unreadable under a second project",
    x1 && x1._status && x1._status >= 400, x1 && `${x1._status}`);
  const x2 = await api("GET",
    `/api/projects/${p2.id}/tracking-cameras`, null, true);
  chk("second project's binding library cannot see this binding",
    x2 && Array.isArray(x2) && !x2.some((b) => b.id === bPost.id),
    x2 && `${Array.isArray(x2) ? x2.length : "?"} rows visible`);

  /* ---------- 18. zero unhandled frontend errors ── */
  step("18) session-wide error sweep");
  meas("frontend-errors", FRONTEND_ERRORS);
  chk("no unhandled frontend errors across the whole session",
    FRONTEND_ERRORS.length === 0,
    `${FRONTEND_ERRORS.length} captured`);

  obj("desktop-objectives", {
    "W4I3-D01": "project -> timeline W4TL -> clip -> camera selected via UI",
    "W4I3-D02": "canonical track targets chosen through the panel's track select",
    "W4I3-D03": "governed trackcamera.create committed via panel (disabled convention)",
    "W4I3-D04": "single-subject follow — villain removed, f6 eval resolved 1/1 hero",
    "W4I3-D05": "composition preset=center selected and committed",
    "W4I3-D06": "left_third + right_third selected/committed; f6 eval on right_third",
    "W4I3-D07": "custom composition offset x=8 committed",
    "W4I3-D08": "headroom fraction 0.15 + lead-room auto committed",
    "W4I3-D09": "safe margin x=0.06 committed; eval flags honestly reported",
    "W4I3-D10": "two canonical targets bound on one camera",
    "W4I3-D11": "weight=2 + priority=1 committed via governed ops",
    "W4I3-D12": "villain required=false committed; restored after re-add",
    "W4I3-D13": "group framing — assistant 'frame the group' + 2-target eval",
    "W4I3-D14": "smoothing tau=0.4 committed",
    "W4I3-D15": "dead-zone 0.1 + damping 0.2 committed",
    "W4I3-D16": "max speed 300 + accel 1500 + axes=x committed",
    "W4I3-D17": "adaptive zoom enabled, max_zoom=1.8 committed; zoom field evaluated",
    "W4I3-D18": "point-only limitation honestly disclosed in panel + eval status",
    "W4I3-D19": "confidence.min=0.3 committed; canonical eval state",
    "W4I3-D20": "loss policy refuse + authored + hold_last all committed",
    "W4I3-D21": "reacquire_frames=8 committed; held/resolved states presented",
    "W4I3-D22": "manual override dx=5 dy=-3 committed (contribution gate intact)",
    "W4I3-D23": "override reset committed enabled:false — targets unmutated",
    "W4I3-D24": "journal undo reversed the enable op exactly",
    "W4I3-D25": "journal redo restored enable — coherent revision",
    "W4I3-D26": "assistant bounded-grammar trackcam plan generated",
    "W4I3-D27": "explicit prompt 'frame the group' -> reviewable proposal -> approval -> commit",
    "W4I3-D28": "Animation + Professional + Guided Edit surfaces share binding state",
    "W4I3-D29": "full app reload — binding enabled, spec identical",
    "W4I3-D30": "staged delete refused on stale revision; row preserved",
    "W4I3-D31": "binding unreadable under second project (>=400)",
    "W4I3-D32": `point-only/out-of-scope honest presentation; ${FRONTEND_ERRORS.length} unhandled errors` });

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
