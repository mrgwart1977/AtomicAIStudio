import type { BackendInfo, WsEvent } from "./types";

// Resolution order:
//  1. Inside the Tauri shell → ask Rust for the sidecar's port + session token.
//  2. Plain browser dev → connect to a backend started manually on :8788
//     with the "dev" token.
let cached: BackendInfo | null = null;

declare global {
  interface Window {
    __TAURI_INTERNALS__?: unknown;
  }
}

export async function getBackendInfo(): Promise<BackendInfo> {
  if (cached) return cached;
  if (window.__TAURI_INTERNALS__) {
    const { invoke } = await import("@tauri-apps/api/core");
    const info = await invoke<{ port: number; token: string }>("get_backend_info");
    cached = { baseUrl: `http://127.0.0.1:${info.port}`, token: info.token };
  } else {
    cached = { baseUrl: "http://127.0.0.1:8788", token: "dev" };
  }
  return cached;
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const { baseUrl, token } = await getBackendInfo();
  const res = await fetch(`${baseUrl}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      "X-Atomic-Token": token,
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    const detail = await res.text().catch(() => res.statusText);
    throw new Error(`${res.status}: ${detail}`);
  }
  return (await res.json()) as T;
}

/** C4-A — named reference sets for a character (or the whole project
 * when no character filter is given). */
export async function listReferenceSets(
  projectId: string, characterId?: string,
): Promise<import("./types").ReferenceSet[]> {
  const q = characterId ? `?character_id=${characterId}` : "";
  return apiFetch(`/api/projects/${projectId}/reference-sets${q}`);
}

/** AVEP-3-I1 — the project's spatial path library (spatialpath/v1
 * rows). Mutations go through the governed spatial.path.* commands. */
export async function listSpatialPaths(
  projectId: string,
): Promise<import("./types").SpatialPathRow[]> {
  return apiFetch(`/api/projects/${projectId}/spatial-paths`);
}

/** AVEP-3-I2 — the durable user spatial-template library
 * (spatialtemplate/v1 rows; project + shared scope). Mutations ride
 * the governed spatial.template.* commands. */
export async function listSpatialTemplates(
  projectId: string,
): Promise<import("./types").SpatialTemplateRow[]> {
  return apiFetch(`/api/projects/${projectId}/spatial-templates`);
}

/** AVEP-3-I3 — the project's camera library (cameraspec/v1 rows).
 * Mutations go through the governed camera.* commands. */
export async function listCameras(
  projectId: string,
): Promise<import("./types").CameraRow[]> {
  return apiFetch(`/api/projects/${projectId}/cameras`);
}

export async function getCamera(
  projectId: string, cameraId: string,
): Promise<import("./types").CameraRow> {
  return apiFetch(`/api/projects/${projectId}/cameras/${cameraId}`);
}

/** Deterministic active-camera resolution for one timeline frame. */
export async function activeCamera(
  projectId: string, timelineId: string, frame: number,
): Promise<import("./types").ActiveCameraResolution> {
  return apiFetch(
    `/api/projects/${projectId}/timelines/${timelineId}` +
    `/active-camera?frame=${frame}`);
}

/** AVEP-3-I4 — the project's camera-follow library
 * (camerafollow/v1 rows). Mutations go through the governed
 * camerafollow.* commands. */
export async function listCameraFollows(
  projectId: string,
): Promise<import("./types").CameraFollowRow[]> {
  return apiFetch(`/api/projects/${projectId}/camera-follows`);
}

export async function getCameraFollow(
  projectId: string, followId: string,
): Promise<import("./types").CameraFollowRow> {
  return apiFetch(`/api/projects/${projectId}/camera-follows/${followId}`);
}

/** Deterministic follow evaluation for one timeline frame — the
 * active camera's bound follow resolves its authored clip targets
 * and composes the canonical camerafollow/v1 result (authoring
 * evaluation, never rendered output). */
export async function followEvalAt(
  projectId: string, timelineId: string, frame: number,
): Promise<import("./types").FollowEvalOut> {
  return apiFetch(
    `/api/projects/${projectId}/timelines/${timelineId}` +
    `/follow-eval?frame=${frame}`);
}

/** AVEP-4-I3 — the project's tracking-camera binding library
 * (trackcamera/v1 rows, bounded per project). Mutations go through
 * the governed trackcamera.* commands only. */
export async function listTrackingCameras(
  projectId: string,
): Promise<import("./types").TrackCameraBindingRow[]> {
  return apiFetch(`/api/projects/${projectId}/tracking-cameras`);
}

export async function getTrackingCamera(
  projectId: string, bindingId: string,
): Promise<import("./types").TrackCameraBindingRow> {
  return apiFetch(
    `/api/projects/${projectId}/tracking-cameras/${bindingId}`);
}

/** Deterministic tracking-camera evaluation for one timeline frame —
 * the active camera's bound trackcamera/v1 binding resolves its
 * atomic-track/v1 observation targets and composes the canonical
 * result (authoring evaluation, never rendered output). */
export async function trackcameraEvalAt(
  projectId: string, timelineId: string, frame: number,
): Promise<import("./types").TrackCameraEvalOut> {
  return apiFetch(
    `/api/projects/${projectId}/timelines/${timelineId}` +
    `/trackcamera-eval?frame=${frame}`);
}

/** AVEP-4-I1 — an asset's version rows; the current version's
 * media_json.probe carries source dims/fps tracking binds against. */
export async function listAssetVersions(
  projectId: string, assetId: string,
): Promise<import("./types").AssetVersion[]> {
  return apiFetch(
    `/api/projects/${projectId}/assets/${assetId}/versions`);
}

/** AVEP-4-I1 — the project's tracked-target library
 * (atomic-track/v1 rows, bounded per project). Mutations go through
 * the governed track.* commands only. */
export async function listTracks(
  projectId: string,
): Promise<import("./types").TrackingTrackRow[]> {
  return apiFetch(`/api/projects/${projectId}/tracks`);
}

export async function getTrack(
  projectId: string, trackId: string,
): Promise<import("./types").TrackingTrackRow> {
  return apiFetch(`/api/projects/${projectId}/tracks/${trackId}`);
}

/** Read-only evaluation at one SOURCE frame — the authoritative
 * stored row, else policy-derived interpolation, else an explicit
 * unavailable answer. Never a fabricated measurement. */
export async function trackEvalAt(
  projectId: string, trackId: string, frame: number,
): Promise<import("./types").TrackEvalOut> {
  return apiFetch(
    `/api/projects/${projectId}/tracks/${trackId}/eval?frame=${frame}`);
}

/** Bounded read-only evaluation over [from, to) source frames
 * (≤1440 rows per call). */
export async function trackEvalRange(
  projectId: string, trackId: string,
  fromFrame: number, toFrame: number,
): Promise<import("./types").TrackEvalRangeOut> {
  return apiFetch(
    `/api/projects/${projectId}/tracks/${trackId}/eval-range` +
    `?from=${fromFrame}&to=${toFrame}`);
}

/** AVEP-4-I2 — a clip's ordered maskstack/v1 (≤64 rows). Mutations
 * go through the governed mask.* commands only. */
export async function listClipMasks(
  projectId: string, clipId: string,
): Promise<import("./types").MaskStackOut> {
  return apiFetch(
    `/api/projects/${projectId}/clips/${clipId}/masks`);
}

/** Read-only mask evaluation at one SOURCE frame — resolved shape,
 * binding status and alpha-plane statistics. Refusals carry explicit
 * status, never a fabricated coverage claim. */
export async function maskEvalAt(
  projectId: string, maskId: string, frame: number,
): Promise<import("./types").MaskEvalOut> {
  return apiFetch(
    `/api/projects/${projectId}/masks/${maskId}/eval?frame=${frame}`);
}

/** AVEP-4-I2-Q1 — the project's recent governed command log (newest
 * first). Read-only journal surface used by the mask undo/redo
 * controls to locate the applicable command for this clip. */
export async function listProjectCommands(
  projectId: string,
): Promise<import("./types").CommandJournalEntry[]> {
  return apiFetch(`/api/projects/${projectId}/commands`);
}

/** Governed entity-command undo — reverses one committed command
 * from its bounded before-snapshot. */
export async function undoCommand(
  projectId: string, commandId: string,
): Promise<import("./types").CommandJournalEntry> {
  return apiFetch(
    `/api/projects/${projectId}/commands/${commandId}/undo`,
    { method: "POST" });
}

/** Governed entity-command redo — re-applies an undone command's
 * committed after-state (canonical for governed mask operations). */
export async function redoCommand(
  projectId: string, commandId: string,
): Promise<import("./types").CommandJournalEntry> {
  return apiFetch(
    `/api/projects/${projectId}/commands/${commandId}/redo`,
    { method: "POST" });
}

/** Source→timeline→canvas mapping for one source frame on a
 * clip-bound track — exact Fraction mapping + letterbox fit; null
 * answers for ungoverned cases, never approximate coordinates. */
export async function trackMapAt(
  projectId: string, trackId: string, frame: number,
  canvasW?: number, canvasH?: number,
): Promise<import("./types").TrackMapOut> {
  const c = canvasW != null && canvasH != null
    ? `&canvas_w=${canvasW}&canvas_h=${canvasH}` : "";
  return apiFetch(
    `/api/projects/${projectId}/tracks/${trackId}/map?frame=${frame}${c}`);
}

/** B-3c — backend-authoritative LoRA resolution preview. Read-only:
 * nothing is queued, written, staged, or executed; the result is
 * advisory and a real generation re-validates against current state. */
export async function loraPreview(
  projectId: string, req: import("./types").LoraPreviewRequest,
): Promise<import("./types").LoraPreview> {
  return apiFetch(`/api/projects/${projectId}/loras/preview`, {
    method: "POST",
    body: JSON.stringify(req),
  });
}

// SEC-A1: `assetFileUrl` (token-in-query URLs) was removed — asset bytes
// must be fetched with the X-Atomic-Token header via fetchAssetObjectUrl.

/** Identify the media container from leading bytes so blob URLs carry
 * a truthful Content-Type. The backend serves `application/octet-stream`
 * for every asset, and Chromium's media pipeline will not engage on an
 * octet-stream blob (the element stalls in NETWORK_LOADING). */
function sniffMediaType(buf: ArrayBuffer): string | null {
  const b = new Uint8Array(buf.slice(0, 32));
  const ascii = (o: number, n: number) =>
    String.fromCharCode(...b.slice(o, o + n));
  if (b.length < 8) return null;
  if (ascii(4, 4) === "ftyp") {
    const brand = ascii(8, 4);
    if (brand === "qt  ") return "video/quicktime";
    if (brand.startsWith("3gp")) return "video/3gpp";
    if (brand === "M4A ") return "audio/mp4";
    return "video/mp4";
  }
  if (b[0] === 0x1a && b[1] === 0x45 && b[2] === 0xdf && b[3] === 0xa3)
    return "video/webm";
  if (ascii(0, 4) === "OggS") return "video/ogg";
  if (ascii(0, 4) === "RIFF" && ascii(8, 4) === "WAVE") return "audio/wav";
  if (ascii(0, 4) === "fLaC") return "audio/flac";
  if (b[0] === 0x89 && b[1] === 0x50) return "image/png";
  if (b[0] === 0xff && b[1] === 0xd8) return "image/jpeg";
  if (ascii(0, 3) === "GIF") return "image/gif";
  return null;
}

/** Authenticated binary fetch for an asset file — the session token
 * travels in the request header, never in a URL, so nothing lands in
 * server access logs, browser history, or caches. Returns an object
 * URL the caller must revoke. */
export async function fetchAssetObjectUrl(
  projectId: string, assetId: string,
): Promise<string> {
  const { baseUrl, token } = await getBackendInfo();
  const res = await fetch(
    `${baseUrl}/api/projects/${projectId}/assets/${assetId}/file`,
    { headers: { "X-Atomic-Token": token } },
  );
  if (!res.ok) throw new Error(`${res.status}`);
  const buf = await res.arrayBuffer();
  const mime = sniffMediaType(buf);
  return URL.createObjectURL(
    mime ? new Blob([buf], { type: mime }) : new Blob([buf]));
}

/** P-3 — proxy lifecycle rows for a project (or one asset when
 * `assetId` is given, which also returns the admission verdict). */
export async function listMediaProxies(
  projectId: string, assetId?: string,
): Promise<import("./types").ProxyListResponse> {
  const q = assetId ? `?asset_id=${assetId}` : "";
  return apiFetch(`/api/projects/${projectId}/proxies${q}`);
}

/** P-3 — authenticated fetch of one ready proxy's blob; same
 * token-in-header convention as asset bytes. The route refuses
 * non-ready/stale proxies, so a fetched URL is always a servable,
 * source-bound proxy. */
export async function fetchProxyObjectUrl(
  projectId: string, proxyId: string,
): Promise<string> {
  const { baseUrl, token } = await getBackendInfo();
  const res = await fetch(
    `${baseUrl}/api/projects/${projectId}/proxies/${proxyId}/file`,
    { headers: { "X-Atomic-Token": token } },
  );
  if (!res.ok) throw new Error(`${res.status}`);
  const buf = await res.arrayBuffer();
  const mime = sniffMediaType(buf);
  return URL.createObjectURL(
    mime ? new Blob([buf], { type: mime }) : new Blob([buf]));
}

/** P-4 — preview-segment lifecycle rows for one timeline, with the
 * profile menu + cache usage + the canonical preview-doc sha. */
export async function listPreviewSegments(
  projectId: string, timelineId: string,
): Promise<import("./types").PreviewSegmentListResponse> {
  return apiFetch(
    `/api/projects/${projectId}/timelines/${timelineId}/preview-segments`);
}

/** P-4 — authenticated fetch of one ready segment's blob; same
 * token-in-header convention as asset/proxy bytes. The route refuses
 * non-ready/stale segments, so a fetched URL is always servable and
 * bound to the pinned timeline state. */
export async function fetchSegmentObjectUrl(
  projectId: string, timelineId: string, segmentId: string,
): Promise<string> {
  const { baseUrl, token } = await getBackendInfo();
  const res = await fetch(
    `${baseUrl}/api/projects/${projectId}/timelines/${timelineId}`
    + `/preview-segments/${segmentId}/file`,
    { headers: { "X-Atomic-Token": token } },
  );
  if (!res.ok) throw new Error(`${res.status}`);
  const buf = await res.arrayBuffer();
  const mime = sniffMediaType(buf);
  return URL.createObjectURL(
    mime ? new Blob([buf], { type: mime }) : new Blob([buf]));
}

/** P-5 — the canonical `atomic-hybrid-preview/v1` coverage map for
 * one timeline at a quality profile: per-interval source eligibility
 * + honest states + the finite prefetch limits. */
export async function getPreviewCoverage(
  projectId: string, timelineId: string, profile?: string,
): Promise<import("./types").PreviewCoverageDoc> {
  return apiFetch(
    `/api/projects/${projectId}/timelines/${timelineId}`
    + `/preview-coverage${profile ? `?profile=${profile}` : ""}`);
}

/** Same authenticated fetch, returning raw bytes — for consumers that
 * decode rather than display (N2-F audio preview). Avoids the
 * blob-URL → fetch round-trip, which WebView2's custom scheme cannot
 * complete. */
export async function fetchAssetBytes(
  projectId: string, assetId: string,
): Promise<ArrayBuffer> {
  const { baseUrl, token } = await getBackendInfo();
  const res = await fetch(
    `${baseUrl}/api/projects/${projectId}/assets/${assetId}/file`,
    { headers: { "X-Atomic-Token": token } },
  );
  if (!res.ok) throw new Error(`${res.status}`);
  return res.arrayBuffer();
}

/** Drop the cached backend info so the next connect re-asks the shell
 * for the sidecar's port + session token. Used after an authentication
 * refusal — a sidecar restart or token rotation mints a new token that
 * only the fresh invoke can see. */
export function invalidateBackendInfo(): void {
  cached = null;
}

/** A2.2 — WebSocket first-frame authentication.
 *
 * The session token travels in an in-band auth frame, never in the URL.
 * The socket is AUTHENTICATED only after the server's `auth_ok`;
 * anything arriving before that (including event-shaped messages) is
 * dropped. Close code 1008 = auth refusal → non-retryable until
 * credentials change: the cached token is invalidated and the next
 * attempt re-asks the shell — a sidecar restart/token rotation yields
 * a new token and resumes; the same token stops the loop so we never
 * resubmit known-bad credentials. Network failures retry with bounded
 * backoff and re-authenticate on every attempt. */
export function connectWs(onEvent: (e: WsEvent) => void, onState: (open: boolean) => void): () => void {
  let ws: WebSocket | null = null;
  let closed = false;
  let retry = 0;
  // The last token the server refused — never resubmit it; a retry is
  // only attempted after re-fetching credentials from the shell.
  let authFailedToken: string | null = null;

  async function open() {
    const { baseUrl, token } = await getBackendInfo();
    if (closed || token === authFailedToken) return;
    const sock = new WebSocket(`${baseUrl.replace(/^http/, "ws")}/api/ws`);
    ws = sock;
    let authed = false;
    let ping: ReturnType<typeof setInterval> | null = null;

    sock.onopen = () => {
      // First frame is authentication — nothing else may precede it.
      sock.send(JSON.stringify({ type: "auth", token }));
    };

    sock.onmessage = (m) => {
      if (ws !== sock) return;              // stale socket — drop
      if (!authed) {
        // Pre-auth: only auth_ok is meaningful; events or malformed
        // frames arriving before it are dropped, never delivered.
        try {
          const frame = JSON.parse(m.data) as { type?: unknown };
          if (frame?.type === "auth_ok") {
            authed = true;
            retry = 0;
            onState(true);
            ping = setInterval(
              () => sock.readyState === WebSocket.OPEN && sock.send("ping"),
              15000);
          }
        } catch { /* malformed handshake frame — ignore */ }
        return;
      }
      try {
        onEvent(JSON.parse(m.data) as WsEvent);
      } catch { /* non-JSON keepalive */ }
    };

    sock.onclose = (e) => {
      if (ws !== sock) return;
      if (ping !== null) clearInterval(ping);
      if (authed) onState(false);
      if (closed) return;
      if (e.code === 1008) {
        // Auth refusal — remember this token as known-bad. Drop the
        // cached backend info so the retry re-asks the shell: a
        // sidecar restart/rotation yields a new token and we resume;
        // the same token short-circuits in open() — no resubmission.
        authFailedToken = token;
        invalidateBackendInfo();
        onState(false);
        setTimeout(open, 2000);
        return;
      }
      // Network failure or post-auth drop — bounded backoff; every
      // attempt authenticates from scratch.
      setTimeout(open, Math.min(5000, 500 * ++retry));
    };
  }
  void open();
  return () => {
    closed = true;
    ws?.close();
  };
}
