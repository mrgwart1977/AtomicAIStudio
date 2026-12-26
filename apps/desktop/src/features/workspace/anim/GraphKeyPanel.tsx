import { useEffect, useState } from "react";
import clsx from "clsx";
import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";
import {
  TANGENT_MODES, curveSide, type Keyframe, type TangentSide,
} from "./animEval";
import {
  keyDisplayFrame, opAnimCurve, opAnimInterp, opAnimMove, opAnimSet,
  type AnimOp,
} from "./animBridge";
import {
  EASING_NAMES, fmtValue, handleInfo, unitOfParam, valueBoundIssue,
} from "./graphModel";

/** AVEP-2-I2 — keyframe inspector + tangent editing for the curve
 *  graph. One focused key: identity, domain/origin, numeric frame +
 *  value, interpolation, per-side tangent mode/slope/weight (authored
 *  vs resolved shown separately), unified/broken link, named easings,
 *  reset — plus a guided row of plain-language motions. Every control
 *  stages the same governed AnimOps through the same preview/approval
 *  path; guided and professional levels share canonical state — there
 *  is no simplified parallel representation. */

const DOMAIN_LABEL: Record<string, string> = {
  clip_local: "clip-local", source_content: "source-content",
  composition: "composition", normalized: "normalized",
};

const SIDE_LABEL: Record<TangentSide, string> = {
  in: "incoming", out: "outgoing",
};

export function GraphKeyPanel({
  clip, detail, channel, keyRow, pending, busy, edit, stage, onIssue,
}: {
  clip: TimelineClip; detail: TimelineDetail;
  channel: AnimChannelRow; keyRow: AnimChannelRow["keys"][number];
  /** key_ids covered by the pinned pending proposal. */
  pending: boolean;
  busy: boolean;
  edit: (op: AnimOp, opts?: { stage?: boolean }) => Promise<void>;
  stage: (ops: AnimOp[], label: string) => void;
  onIssue: (msg: string) => void;
}) {
  const cks: Keyframe[] = channel.keys.map((k) => ({
    frame: k.frame, value: k.value,
    interp: k.interp as Keyframe["interp"],
    curve: (k.curve ?? undefined) as Keyframe["curve"],
  }));
  const idx = channel.keys.findIndex((k) => k.id === keyRow.id);
  const disp = keyDisplayFrame(channel, keyRow.frame, clip, detail);
  const kf: Keyframe = {
    frame: keyRow.frame, value: keyRow.value,
    interp: keyRow.interp as Keyframe["interp"],
    curve: (keyRow.curve ?? undefined) as Keyframe["curve"],
  };
  const unified = curveSide(kf, "in").mode === "unified"
    || curveSide(kf, "out").mode === "unified";

  const [frameD, setFrameD] = useState("");
  const [valueD, setValueD] = useState("");
  useEffect(() => {
    setFrameD(String(keyRow.frame));
    setValueD(String(keyRow.value));
  }, [keyRow.id, keyRow.frame, keyRow.value]);

  const sideState = (side: TangentSide) => ({
    authored: curveSide(kf, side),
    info: idx >= 0 ? handleInfo(cks, idx, side) : null,
  });

  const stageFrameValue = () => {
    const f = Number(frameD), v = Number(valueD);
    if (!Number.isInteger(f)) {
      onIssue("frame must be an integer");
      return;
    }
    if (!Number.isFinite(v)) {
      onIssue("value must be finite");
      return;
    }
    const bad = valueBoundIssue(channel.param, v);
    if (bad) { onIssue(bad); return; }
    if (f !== keyRow.frame) {
      void edit(opAnimMove(clip.id, {
        channelId: channel.id, keyId: keyRow.id,
        frame: f, frameDomain: "channel", value: v }));
    } else if (v !== keyRow.value) {
      void edit(opAnimSet(clip.id, {
        channelId: channel.id, keyId: keyRow.id, value: v }),
        { stage: true });
    }
  };

  /** Side edit — for a derived→manual/unified transition the op carries
   *  the resolved (s,w) so the curve keeps its current shape at
   *  preview time (the same bake the backend performs). */
  const setSideMode = (side: TangentSide, mode: string) => {
    const { info } = sideState(side);
    const f: Record<string, unknown> = { mode };
    if (mode === "manual" || mode === "unified") {
      f.s = info?.s ?? 0;
      f.w = info?.w ?? 1 / 3;
    }
    void edit(opAnimCurve(clip.id, {
      channelId: channel.id, keyId: keyRow.id, [side]: f }),
      { stage: true });
  };

  const setSideSW = (side: TangentSide, s: number, w: number) => {
    if (!Number.isFinite(s) || !Number.isFinite(w)) {
      onIssue(`${SIDE_LABEL[side]} tangent needs finite slope/weight`);
      return;
    }
    if (w < 0 || w > 1) {
      onIssue(`${SIDE_LABEL[side]} weight ${w} outside [0,1] — the ` +
        "handle would cross a segment endpoint");
      return;
    }
    void edit(opAnimCurve(clip.id, {
      channelId: channel.id, keyId: keyRow.id,
      [side]: { mode: "manual", s, w } }), { stage: true });
  };

  const guided = (_label: string, op: AnimOp) =>
    void edit(op, { stage: true });

  return (
    <div className="mt-2 rounded border border-teal/40 bg-panel p-2"
      data-testid="graph-key-panel">
      <div className="flex flex-wrap items-center gap-2">
        <h5 className="text-[11px] font-semibold text-teal">
          {channel.param} · key {keyRow.id}
        </h5>
        <span className="rounded border border-line px-1 text-[9px] text-faint"
          title={`time domain: ${channel.time_domain}`}>
          {DOMAIN_LABEL[channel.time_domain] ?? channel.time_domain}
        </span>
        {channel.origin_tl_frames !== 0 && (
          <span className="rounded border border-line px-1 text-[9px] text-faint"
            title="origin_tl_frames — nonzero channel origin">
            origin +{channel.origin_tl_frames}f
          </span>
        )}
        {!channel.enabled && (
          <span className="rounded border border-amber/40 px-1 text-[9px] text-amber-300">
            channel disabled — keys retained, static fallback applies
          </span>
        )}
        {pending && (
          <span className="rounded border border-amber/50 px-1 text-[9px] text-amber-300"
            title="a governed proposal covers this key — the committed values shown below are unchanged until approval">
            pending proposal
          </span>
        )}
      </div>

      {/* frame / value / interp — numerical editing */}
      <div className="mt-1.5 flex flex-wrap items-end gap-2 text-[11px]">
        <label className="text-muted">
          {channel.time_domain === "source_content"
            ? "Source frame" : "Channel frame"}
          <input type="number" value={frameD}
            onChange={(e) => setFrameD(e.target.value)}
            aria-label="Graph keyframe frame"
            className="ml-1 w-20 rounded border border-line bg-card px-2 py-0.5" />
        </label>
        <label className="text-muted">
          Value ({unitOfParam(channel.param) || "unitless"})
          <input type="number" step="any" value={valueD}
            onChange={(e) => setValueD(e.target.value)}
            aria-label="Graph keyframe value"
            className="ml-1 w-24 rounded border border-line bg-card px-2 py-0.5" />
        </label>
        <label className="text-muted">Interp
          <select value={keyRow.interp}
            onChange={(e) => void edit(opAnimInterp(clip.id, {
              channelId: channel.id, keyId: keyRow.id,
              interp: e.target.value }), { stage: true })}
            aria-label="Graph keyframe interpolation"
            className="ml-1 rounded border border-line bg-card px-2 py-0.5">
            {["hold", "linear", "ease_in_out", "bezier"].map((m) =>
              <option key={m} value={m}>{m}</option>)}
          </select>
        </label>
        <button disabled={busy} onClick={stageFrameValue}
          className="rounded bg-action px-2 py-0.5 text-ink disabled:opacity-40">
          Apply…
        </button>
        <span className="text-[9px] text-faint">
          stored f{keyRow.frame}
          {disp !== null && ` · clip-local ${disp.toFixed(2)}f`}
          {` · ${fmtValue(channel.param, keyRow.value)}` +
            ` ${unitOfParam(channel.param)}`}
        </span>
      </div>

      {/* guided controls — same governed ops, plain language */}
      <div className="mt-2 flex flex-wrap items-center gap-1"
        data-testid="guided-row">
        <span className="text-[9px] uppercase tracking-wide text-faint">
          Guided:
        </span>
        {([
          ["Smooth motion",
            "auto tangents both sides — the evaluator smooths the " +
            "curve through this key",
            [opAnimCurve(clip.id, { channelId: channel.id,
              keyId: keyRow.id, in: { mode: "auto" } }),
             opAnimCurve(clip.id, { channelId: channel.id,
               keyId: keyRow.id, out: { mode: "auto" } })],
            "smooth tangents"] as const,
          ["Constant speed",
            "linear interpolation — steady value change to the next " +
            "key",
            [opAnimInterp(clip.id, { channelId: channel.id,
              keyId: keyRow.id, interp: "linear" })],
            "linear"] as const,
          ["Hold",
            "value jumps instantly at the next key — no transition",
            [opAnimInterp(clip.id, { channelId: channel.id,
              keyId: keyRow.id, interp: "hold" })],
            "hold"] as const,
          ...EASING_NAMES.map((name) => [
            name.replace(/_/g, " "),
            `${name.replace(/_/g, " ")} easing on the outgoing ` +
              "segment — sets bezier with the built-in tangent pair " +
              "(the next key's incoming tangent changes too)",
            [opAnimCurve(clip.id, { channelId: channel.id,
              keyId: keyRow.id, easing: name })],
            `easing ${name}`] as const),
        ] as const).map(([label, title, ops, stageLabel]) => (
          <button key={label} disabled={busy}
            title={title}
            onClick={() =>
              stage([...(ops as readonly AnimOp[])],
                `${stageLabel} on ${channel.param} key ${keyRow.id}`)}
            className="rounded border border-line px-1.5 py-0.5 text-[10px] text-muted hover:text-teal disabled:opacity-40">
            {label}
          </button>
        ))}
        {keyRow.interp === "bezier" && (
          <button disabled={busy}
            title={"convert this key to ease_in_out — a supported " +
              "export interpolation; the curve shape may change (the " +
              "preview shows the resolved result before anything " +
              "commits)"}
            onClick={() => void edit(opAnimInterp(clip.id, {
              channelId: channel.id, keyId: keyRow.id,
              interp: "ease_in_out" }), { stage: true })}
            className="rounded border border-amber/40 px-1.5 py-0.5 text-[10px] text-amber-300 disabled:opacity-40"
            data-testid="convert-export">
            convert for export…
          </button>
        )}
      </div>

      {/* professional tangent controls — per side */}
      <div className="mt-2 space-y-1.5" data-testid="tangent-rows">
        {(["in", "out"] as const).map((side) => {
          const { authored, info } = sideState(side);
          const shapes = info !== null;
          return (
            <div key={side}
              className={clsx(
                "flex flex-wrap items-center gap-2 rounded border border-line/60 px-2 py-1 text-[11px]",
                !shapes && "opacity-60")}
              data-testid={`tangent-${side}`}>
              <span className="w-16 text-muted">
                {SIDE_LABEL[side]}
              </span>
              {!shapes ? (
                <span className="text-[9px] text-faint">
                  no bezier segment on this side — tangent has no curve
                  to shape
                </span>
              ) : (
                <>
                  <label className="text-muted">mode
                    <select value={authored.mode ?? "auto"}
                      onChange={(e) => setSideMode(side, e.target.value)}
                      disabled={busy}
                      aria-label={`${SIDE_LABEL[side]} tangent mode`}
                      className="ml-1 rounded border border-line bg-card px-1.5 py-0.5">
                      {TANGENT_MODES.map((m) =>
                        <option key={m} value={m}>{m}</option>)}
                    </select>
                  </label>
                  <SideSW side={side} info={info}
                    authored={authored.mode ?? "auto"} busy={busy}
                    onApply={setSideSW} />
                  <span className="text-[9px] text-faint"
                    title="resolved = what the evaluator actually uses; authored = what the key stores">
                    resolved s={info.s.toFixed(4)} w=
                    {info.w.toFixed(4)}
                    {authored.mode === "manual"
                      || authored.mode === "unified"
                      ? " (authored)"
                      : ` (${authored.mode ?? "auto"} — derived)`}
                  </span>
                </>
              )}
            </div>
          );
        })}
        {/* unified / broken relationship + easing + reset */}
        <div className="flex flex-wrap items-center gap-2 px-2 text-[10px]">
          <button disabled={busy}
            onClick={() => void edit(opAnimCurve(clip.id, {
              channelId: channel.id, keyId: keyRow.id,
              link: !unified }), { stage: true })}
            aria-pressed={unified}
            title={unified
              ? "break the unified tangent pair — both sides keep " +
                "their resolved slope/weight as independent manual " +
                "tangents"
              : "unify in+out tangents — one shared resolved slope; " +
                "editing either side moves both"}
            className="rounded border border-line px-1.5 py-0.5 text-muted hover:text-fg disabled:opacity-40"
            data-testid="link-toggle">
            {unified ? "⊟ unified — break" : "⊞ broken — unify"}
          </button>
          <label className="flex items-center gap-1 text-muted">
            easing
            <select value=""
              onChange={(e) => {
                if (e.target.value) {
                  guided(`easing ${e.target.value}`, opAnimCurve(clip.id, {
                    channelId: channel.id, keyId: keyRow.id,
                    easing: e.target.value }));
                }
                e.target.value = "";
              }}
              disabled={busy}
              aria-label="Apply easing to outgoing segment"
              className="rounded border border-line bg-card px-1.5 py-0.5">
              <option value="">apply…</option>
              {EASING_NAMES.map((n) => (
                <option key={n} value={n}>{n}</option>))}
            </select>
          </label>
          <button disabled={busy}
            onClick={() => void edit(opAnimCurve(clip.id, {
              channelId: channel.id, keyId: keyRow.id, reset: true }),
              { stage: true })}
            title="remove the key's curve metadata — both sides return to automatic tangents"
            className="rounded border border-line px-1.5 py-0.5 text-muted hover:text-amber-300 disabled:opacity-40">
            reset tangents…
          </button>
          <span className="text-[9px] text-faint">
            easings: {EASING_NAMES.join(", ")}
          </span>
        </div>
      </div>
      <p className="mt-1 px-1 text-[9px] text-faint">
        Committed values shown; every control stages a governed proposal
        — nothing persists until you approve the preview.
      </p>
    </div>
  );
}

/** Slope + weight numeric pair for one tangent side. Editing either
 *  stages a manual side spec carrying the shown values — for derived
 *  modes the resolved values are prefilled so the transition keeps
 *  the current shape pending approval. */
function SideSW({ side, info, authored, busy, onApply }: {
  side: TangentSide;
  info: { s: number; w: number };
  authored: string;
  busy: boolean;
  onApply: (side: TangentSide, s: number, w: number) => void;
}) {
  const [sD, setSD] = useState(String(info.s));
  const [wD, setWD] = useState(String(info.w));
  useEffect(() => {
    setSD(String(info.s));
    setWD(String(info.w));
  }, [info.s, info.w, authored]);
  return (
    <>
      <label className="text-muted">slope
        <input type="number" step="any" value={sD}
          onChange={(e) => setSD(e.target.value)}
          aria-label={`${SIDE_LABEL[side]} tangent slope`}
          className="ml-1 w-20 rounded border border-line bg-card px-1.5 py-0.5" />
      </label>
      <label className="text-muted">weight
        <input type="number" step="any" min={0} max={1} value={wD}
          onChange={(e) => setWD(e.target.value)}
          aria-label={`${SIDE_LABEL[side]} tangent weight`}
          className="ml-1 w-16 rounded border border-line bg-card px-1.5 py-0.5" />
      </label>
      <button disabled={busy}
        onClick={() => onApply(side, Number(sD), Number(wD))}
        aria-label={`Set ${SIDE_LABEL[side]} tangent`}
        title={authored === "manual" || authored === "unified"
          ? "set manual slope/weight"
          : `convert ${authored} → manual with these slope/weight ` +
            "values (transition is explicit in the preview)"}
        className="rounded border border-line px-1.5 py-0.5 text-muted hover:text-teal disabled:opacity-40">
        set…
      </button>
    </>
  );
}
