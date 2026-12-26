/** AVEP-2-I3 — advanced keyframe operation controls (package G).
 *
 * One discoverable toolbar for the six governed families — temporal
 * scale, reversal, stagger, distribute, ripple, clipboard
 * copy/paste/duplicate — sharing the canonical multi-key selection,
 * playhead and staging path (stage() → preview → approval → commit;
 * nothing here mutates). Dialogs are keyboard-accessible real form
 * controls with Escape/cancel, strong defaults and conflict
 * explanations supplied by the authoritative preview — the panel
 * itself performs no planning. */

import { useEffect, useRef, useState } from "react";
import type {
  TimelineClip, TimelineDetail,
} from "../../../api/types";
import type { AnimOp } from "./animBridge";
import { opAnimTransform, EDITABLE_DOMAINS } from "./animBridge";
import type { KeyRef } from "./AnimLanes";
import {
  animClipboard, buildClipboard, duplicateOp, groupTargets,
  selectionSpan, useAnimClipboard,
} from "./animOps";

type Dialog = "scale" | "stagger" | "ripple" | "paste" | "duplicate";

const INPUT = "ml-1 w-20 rounded border border-line bg-card px-2 py-0.5";
const BTN = "rounded border border-line px-1.5 py-0.5 text-[10px] " +
  "text-muted hover:text-teal disabled:opacity-40";
const DLG = "mt-1.5 flex flex-wrap items-end gap-2 rounded border " +
  "border-teal/40 bg-panel p-2 text-[11px]";

export function AnimOpsPanel({ clip, detail, selKeys, clipLocal, busy,
                               stage }: {
  clip: TimelineClip;
  detail: Pick<TimelineDetail, "fps_num" | "fps_den">;
  selKeys: KeyRef[];
  clipLocal: number;
  busy: boolean;
  stage: (ops: AnimOp[]) => void;
}) {
  const [dlg, setDlg] = useState<Dialog | null>(null);
  const [issue, setIssue] = useState<string | null>(null);
  const [replace, setReplace] = useState(false);
  const clipboard = useAnimClipboard();
  const dlgRef = useRef<HTMLDivElement>(null);

  const [factor, setFactor] = useState("0.5");
  const [pivot, setPivot] = useState<
    "first" | "last" | "center" | "frame" | "playhead">("first");
  const [pivotFrame, setPivotFrame] = useState("0");
  const [round, setRound] = useState(false);
  const [interval, setInterval_] = useState("4");
  const [direction, setDirection] = useState<"forward" | "backward">(
    "forward");
  const [start, setStart] = useState("0");
  const [delta, setDelta] = useState("8");
  const [subsequent, setSubsequent] = useState(true);
  const [atFrame, setAtFrame] = useState("0");
  const [offset, setOffset] = useState("24");

  const targets = groupTargets(clip, selKeys);
  const nSel = selKeys.length;
  const editable = nSel > 0 && targets.some((t) => {
    const ch = clip.animation?.channels.find(
      (c) => c.id === t.channelId);
    return !!ch && EDITABLE_DOMAINS.has(ch.time_domain);
  });

  const close = () => setDlg(null);
  const esc = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.stopPropagation(); close(); }
  };
  const stageOne = (op: AnimOp | string) => {
    if (typeof op === "string") { setIssue(op); return; }
    setIssue(null);
    stage([op]);
    close();
  };

  useEffect(() => {
    if (!dlg) return;
    dlgRef.current?.querySelector<HTMLElement>(
      "input,select,button")?.focus();
    if (dlg === "paste") setAtFrame(String(clipLocal));
    if (dlg === "duplicate") {
      const span = selectionSpan(clip, selKeys);
      if (span) setOffset(String(Math.max(1, span.last - span.first)));
    }
    if (dlg === "scale") setPivotFrame(String(clipLocal));
  }, [dlg]); // eslint-disable-line react-hooks/exhaustive-deps

  const renderPaste = () => (
    <div ref={dlgRef} onKeyDown={esc} className={DLG}
      data-testid="op-paste">
      <span className="text-teal">
        paste {clipboard?.key_count ?? 0} key(s)
        {clipboard ? ` (${clipboard.channels.length} channel(s))` : ""}
      </span>
      <label className="text-muted">at clip-local frame
        <input type="number" value={atFrame} aria-label="Paste at frame"
          onChange={(e) => setAtFrame(e.target.value)}
          className={INPUT} />
      </label>
      <label className="flex items-center gap-1 text-faint">
        <input type="checkbox" checked={round}
          onChange={(e) => setRound(e.target.checked)} />
        nearest-frame on rate mismatch
      </label>
      <label className="flex items-center gap-1 text-faint">
        <input type="checkbox" checked={replace}
          onChange={(e) => setReplace(e.target.checked)} />
        displace on collision
      </label>
      <button disabled={busy || !clipboard
        || !Number.isInteger(Number(atFrame))}
        onClick={() => {
          const f = Number(atFrame);
          stageOne(opAnimTransform(clip.id, {
            family: "paste",
            data: clipboard as unknown as Record<string, unknown>,
            atFrame: f, frameDomain: "clip_local",
            ...(round ? { rounding: "round" as const } : {}),
            ...(replace ? { replace } : {}),
          }));
        }}
        className="rounded bg-action px-2 py-0.5 text-[11px] text-ink disabled:opacity-40">
        Stage paste…
      </button>
      <button onClick={close} className={BTN}>cancel</button>
    </div>
  );

  return (
    <div className="mt-2" data-testid="anim-ops">
      <div className="flex flex-wrap items-center gap-1">
        <span className="text-[10px] text-faint">
          keyframe ops{nSel ? ` (${nSel} selected)` : ""}:
        </span>
        <button disabled={busy || !editable} className={BTN}
          title="stretch/compress selected keys around a pivot"
          onClick={() => setDlg("scale")}>
          scale…
        </button>
        <button disabled={busy || !editable} className={BTN}
          title="reverse the selected key order in place"
          onClick={() => stageOne(opAnimTransform(clip.id, {
            family: "reverse", targets,
          }))}>
          reverse
        </button>
        <button disabled={busy || !editable} className={BTN}
          title="offset whole channel groups by a fixed interval"
          onClick={() => setDlg("stagger")}>
          stagger…
        </button>
        <button disabled={busy || !editable || nSel < 3} className={BTN}
          title="space selected keys evenly between the first and last"
          onClick={() => stageOne(opAnimTransform(clip.id, {
            family: "distribute", targets,
          }))}>
          distribute
        </button>
        <button disabled={busy || !editable} className={BTN}
          title="shift selected keys (and keys after them) in time"
          onClick={() => setDlg("ripple")}>
          ripple…
        </button>
        <span className="mx-1 border-l border-line" />
        <button disabled={busy || !nSel} className={BTN}
          title="copy selected keys to the animation clipboard"
          onClick={() => {
            const data = buildClipboard(clip, detail, selKeys);
            if (typeof data === "string") setIssue(data);
            else { setIssue(null); animClipboard.set(data); }
          }}>
          copy
        </button>
        <button disabled={busy || !clipboard} className={BTN}
          title={clipboard
            ? `${clipboard.key_count} copied key(s)`
            : "nothing copied yet"}
          onClick={() => setDlg("paste")}>
          paste…
        </button>
        <button disabled={busy || !nSel} className={BTN}
          title="duplicate the selection at an offset"
          onClick={() => setDlg("duplicate")}>
          duplicate…
        </button>
      </div>
      {issue && (
        <div className="mt-1 text-[10px] text-amber-300"
          data-testid="ops-issue">{issue}</div>
      )}

      {dlg === "scale" && (
        <div ref={dlgRef} onKeyDown={esc} className={DLG}
          data-testid="op-scale">
          <label className="text-muted">factor
            <input type="number" step="any" value={factor}
              aria-label="Scale factor"
              onChange={(e) => setFactor(e.target.value)}
              className={INPUT} />
          </label>
          <label className="text-muted">pivot
            <select value={pivot} aria-label="Scale pivot"
              onChange={(e) => setPivot(e.target.value as typeof pivot)}
              className="ml-1 rounded border border-line bg-card px-1 py-0.5">
              <option value="first">first selected key</option>
              <option value="last">last selected key</option>
              <option value="center">selection center</option>
              <option value="playhead">playhead</option>
              <option value="frame">frame…</option>
            </select>
          </label>
          {pivot === "frame" && (
            <label className="text-muted">frame
              <input type="number" value={pivotFrame}
                aria-label="Pivot frame"
                onChange={(e) => setPivotFrame(e.target.value)}
                className={INPUT} />
            </label>
          )}
          <label className="flex items-center gap-1 text-faint">
            <input type="checkbox" checked={round}
              onChange={(e) => setRound(e.target.checked)} />
            nearest-frame placement
          </label>
          <label className="flex items-center gap-1 text-faint">
            <input type="checkbox" checked={replace}
              onChange={(e) => setReplace(e.target.checked)} />
            displace on collision
          </label>
          <button disabled={busy}
            onClick={() => {
              const k = Number(factor);
              if (!(k > 0) || !Number.isFinite(k)) return;
              stageOne(opAnimTransform(clip.id, {
                family: "scale", targets, factor: k,
                pivot: pivot === "playhead"
                  ? { kind: "frame", frame: Math.round(clipLocal) }
                  : pivot === "frame"
                    ? { kind: "frame", frame: Number(pivotFrame) }
                    : { kind: pivot },
                ...(pivot === "playhead" || pivot === "frame"
                  ? { frameDomain: "clip_local" as const } : {}),
                ...(round ? { rounding: "round" as const } : {}),
                ...(replace ? { replace } : {}),
              }));
            }}
            className="rounded bg-action px-2 py-0.5 text-[11px] text-ink disabled:opacity-40">
            Stage scale…
          </button>
          <button onClick={close} className={BTN}>cancel</button>
        </div>
      )}

      {dlg === "stagger" && (
        <div ref={dlgRef} onKeyDown={esc} className={DLG}
          data-testid="op-stagger">
          <label className="text-muted">interval (frames)
            <input type="number" value={interval}
              aria-label="Stagger interval"
              onChange={(e) => setInterval_(e.target.value)}
              className={INPUT} />
          </label>
          <label className="text-muted">direction
            <select value={direction} aria-label="Stagger direction"
              onChange={(e) => setDirection(
                e.target.value as typeof direction)}
              className="ml-1 rounded border border-line bg-card px-1 py-0.5">
              <option value="forward">forward (later)</option>
              <option value="backward">backward (earlier)</option>
            </select>
          </label>
          <label className="text-muted">start offset
            <input type="number" value={start}
              aria-label="Stagger start offset"
              onChange={(e) => setStart(e.target.value)}
              className={INPUT} />
          </label>
          <span className="text-[9px] text-faint">
            {targets.length} channel group(s), canonical lane order
          </span>
          <button disabled={busy || !Number.isInteger(Number(interval))
            || Number(interval) === 0}
            onClick={() => stageOne(opAnimTransform(clip.id, {
              family: "stagger", targets, interval: Number(interval),
              direction, start: Number(start) || 0,
              ...(replace ? { replace } : {}),
            }))}
            className="rounded bg-action px-2 py-0.5 text-[11px] text-ink disabled:opacity-40">
            Stage stagger…
          </button>
          <button onClick={close} className={BTN}>cancel</button>
        </div>
      )}

      {dlg === "ripple" && (
        <div ref={dlgRef} onKeyDown={esc} className={DLG}
          data-testid="op-ripple">
          <label className="text-muted">delta (frames)
            <input type="number" value={delta} aria-label="Ripple delta"
              onChange={(e) => setDelta(e.target.value)}
              className={INPUT} />
          </label>
          <label className="flex items-center gap-1 text-faint"
            title="when on, keys after the selected boundary shift too">
            <input type="checkbox" checked={subsequent}
              onChange={(e) => setSubsequent(e.target.checked)} />
            include subsequent keys
          </label>
          <label className="flex items-center gap-1 text-faint">
            <input type="checkbox" checked={replace}
              onChange={(e) => setReplace(e.target.checked)} />
            displace on collision
          </label>
          <button disabled={busy || Number(delta) === 0
            || !Number.isInteger(Number(delta))}
            onClick={() => stageOne(opAnimTransform(clip.id, {
              family: "ripple", targets, delta: Number(delta),
              includeSubsequent: subsequent,
              ...(replace ? { replace } : {}),
            }))}
            className="rounded bg-action px-2 py-0.5 text-[11px] text-ink disabled:opacity-40">
            Stage ripple…
          </button>
          <button onClick={close} className={BTN}>cancel</button>
        </div>
      )}

      {dlg === "duplicate" && (
        <div ref={dlgRef} onKeyDown={esc} className={DLG}
          data-testid="op-duplicate">
          <label className="text-muted">offset (frames)
            <input type="number" value={offset}
              aria-label="Duplicate offset"
              onChange={(e) => setOffset(e.target.value)}
              className={INPUT} />
          </label>
          <label className="flex items-center gap-1 text-faint">
            <input type="checkbox" checked={replace}
              onChange={(e) => setReplace(e.target.checked)} />
            displace on collision
          </label>
          <button disabled={busy || !Number.isInteger(Number(offset))
            || Number(offset) === 0}
            onClick={() => {
              const op = duplicateOp(clip, detail, selKeys,
                Number(offset), replace);
              stageOne(op);
            }}
            className="rounded bg-action px-2 py-0.5 text-[11px] text-ink disabled:opacity-40">
            Stage duplicate…
          </button>
          <button onClick={close} className={BTN}>cancel</button>
        </div>
      )}

      {dlg === "paste" && renderPaste()}
    </div>
  );
}
