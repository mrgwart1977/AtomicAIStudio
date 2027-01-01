// W4I3 diag fixture — recreates the Class-U fixture on a running
// backend (:8788, token dev). NOT part of the counted launch path.
const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");

const API = "http://127.0.0.1:8788", TOKEN = "dev";
const FFMPEG_BIN = process.argv[2]
  || path.resolve("../AtomicAIStudio/backend/vendor/ffmpeg/bin");
const MD = "C:/Temp/w4i3-diag-media";
const FW = 160, FH = 96, NF = 48;
const boxAt = (n) => ({ x: 72 + n, y: 40, w: 16, h: 16 });
const heroAt = (n) => [boxAt(n).x + 8, boxAt(n).y + 8];
const VILLAIN = [40, 48];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const api = async (m, p, b) => {
  const r = await fetch(`${API}${p}`, { method: m,
    headers: { "Content-Type": "application/json",
      "X-Atomic-Token": TOKEN },
    body: b ? JSON.stringify(b) : undefined });
  if (!r.ok) throw new Error(`${m} ${p}: ${r.status} ${(await r.text()).slice(0, 200)}`);
  return r.json(); };
const commit = async (pid, type, payload) => {
  const proj = await api("GET", `/api/projects/${pid}`);
  return api("POST", `/api/projects/${pid}/commands/commit`, {
    command_type: type, payload, scope: "project", origin: "audit",
    expected_revision: proj.revision,
    idempotency_key: `w4i3diag-${type}-${Date.now()}-${Math.random()}` }); };
const detail = (pid, tid) => api("GET", `/api/projects/${pid}/timelines/${tid}`);
const waitJob = async (pid, jobId) => {
  for (let i = 0; i < 240; i++) {
    const j = (await api("GET", `/api/projects/${pid}/jobs`))
      .find((x) => x.id === jobId);
    if (j && ["succeeded", "failed", "cancelled"].includes(j.status))
      return j;
    await sleep(500); }
  throw new Error("job never settled"); };
function pgmFrame(n) {
  const px = Buffer.alloc(FW * FH, 0x18); const b = boxAt(n);
  for (let y = b.y; y < b.y + b.h; y++)
    for (let x = b.x; x < b.x + b.w; x++) px[y * FW + x] = 235;
  const nw = Math.max(2, (b.w / 3) | 0), nh = Math.max(2, (b.h / 3) | 0);
  for (let y = b.y + 2; y < b.y + 2 + nh; y++)
    for (let x = b.x + 2; x < b.x + 2 + nw; x++) px[y * FW + x] = 0x60;
  for (let y = VILLAIN[1] - 4; y < VILLAIN[1] + 4; y++)
    for (let x = VILLAIN[0] - 4; x < VILLAIN[0] + 4; x++)
      px[y * FW + x] = 0xC0;
  return Buffer.concat([Buffer.from(`P5\n${FW} ${FH}\n255\n`), px]); }

(async () => {
  const dirF = `${MD}\\src.d`; fs.mkdirSync(dirF, { recursive: true });
  for (let n = 0; n < NF; n++)
    fs.writeFileSync(`${dirF}\\f${String(n).padStart(4, "0")}.pgm`, pgmFrame(n));
  const vid = `${MD}\\w4tcam.mp4`;
  execFileSync(`${FFMPEG_BIN}\\ffmpeg.exe`, ["-y", "-v", "error",
    "-framerate", "24", "-i", `${dirF}\\f%04d.pgm`,
    "-c:v", "libopenh264", "-pix_fmt", "yuv420p", vid],
    { stdio: "inherit" });
  const p = await api("POST", "/api/projects", { name: `W4I3-DIAG-${Date.now()}` });
  const ra = await commit(p.id, "asset.import",
    { source_path: path.resolve(vid), kind: "video" });
  await waitJob(p.id, ra.job_id);
  const aVid = (await api("GET", `/api/projects/${p.id}/assets?limit=50`))
    .items.find((a) => a.name.includes("w4tcam"));
  await commit(p.id, "timeline.create", { name: "W4TL", fps_num: 24, fps_den: 1 });
  const tl = (await api("GET", `/api/projects/${p.id}/timelines`))
    .find((t) => t.name === "W4TL");
  let d = await detail(p.id, tl.id);
  const v1 = d.tracks.find((t) => t.kind === "video");
  await commit(p.id, "timeline.clip.insert", {
    timeline_id: tl.id, track_id: v1.id, asset_id: aVid.id,
    start_frames: 0, in_frame: 0, out_frame: NF, allow_duplicate: true,
    expected_timeline: { id: tl.id, revision: d.revision } });
  d = await detail(p.id, tl.id);
  const clip = d.clips[0];
  await commit(p.id, "camera.create", { name: "W4Cam", enabled: true });
  const cam = (await api("GET", `/api/projects/${p.id}/cameras`))
    .find((c) => c.name === "W4Cam");
  await commit(p.id, "timeline.camera.assign", {
    timeline_id: tl.id, shot_id: null, camera_id: cam.id,
    expected_timeline: { id: tl.id, revision: d.revision } });
  await commit(p.id, "track.create", { kind: "point",
    source_asset_id: aVid.id, clip_id: clip.id,
    anchor: { frame: 0, point: heroAt(0) }, enabled: true, name: "w4hero" });
  await commit(p.id, "track.create", { kind: "point",
    source_asset_id: aVid.id, clip_id: clip.id,
    anchor: { frame: 0, point: VILLAIN }, enabled: true, name: "w4villain" });
  const trks = await api("GET", `/api/projects/${p.id}/tracks`);
  const tHero = trks.find((t) => t.name === "w4hero");
  const tVil = trks.find((t) => t.name === "w4villain");
  for (const f of [12, 24, 36, 47]) {
    await commit(p.id, "track.ops", { track_id: tHero.id,
      operations: [{ op: "trk.correct", frame: f,
        geometry: { point: heroAt(f) } }] });
    await commit(p.id, "track.ops", { track_id: tVil.id,
      operations: [{ op: "trk.correct", frame: f,
        geometry: { point: VILLAIN } }] }); }
  await commit(p.id, "trackcamera.create", {
    camera_id: cam.id, timeline_id: tl.id });
  let binds = await api("GET", `/api/projects/${p.id}/tracking-cameras`);
  let b = binds.find((x) => x.camera_id === cam.id);
  for (const op of [
      { op: "tcam.target.add", track_id: tHero.id },
      { op: "tcam.target.add", track_id: tVil.id }]) {
    await commit(p.id, "trackcamera.ops", {
      binding_id: b.id, expected_binding_revision: b.revision,
      operations: [op] });
    binds = await api("GET", `/api/projects/${p.id}/tracking-cameras`);
    b = binds.find((x) => x.camera_id === cam.id); }
  for (const op of [
      { op: "tcam.target.weight", track_id: tHero.id, weight: 2 },
      { op: "tcam.target.priority", track_id: tHero.id, priority: 1 },
      { op: "tcam.target.required", track_id: tVil.id, required: false }]) {
    await commit(p.id, "trackcamera.ops", {
      binding_id: b.id, expected_binding_revision: b.revision,
      operations: [op] });
    binds = await api("GET", `/api/projects/${p.id}/tracking-cameras`);
    b = binds.find((x) => x.camera_id === cam.id); }
  await commit(p.id, "trackcamera.ops", {
    binding_id: b.id, expected_binding_revision: b.revision,
    operations: [{ op: "tcam.enable" }] });
  binds = await api("GET", `/api/projects/${p.id}/tracking-cameras`);
  b = binds.find((x) => x.camera_id === cam.id);
  console.log(JSON.stringify({ project: p.id, timeline: tl.id,
    camera: cam.id, clip: clip.id, hero: tHero.id, villain: tVil.id,
    binding: b.id, rev: b.revision, enabled: b.enabled,
    targets: b.spec.targets.length }, null, 1));
})().catch((e) => { console.error("FATAL", e); process.exit(1); });
