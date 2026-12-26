// AVEP-2-I3 — keyframe operations panel: discoverability, selection-
// aware availability, dialog staging payloads, Escape/cancel and the
// shared clipboard — the governed proposal path itself is mocked at
// stage().
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type {
  AnimChannelRow, TimelineClip,
} from "../../../api/types";
import { AnimOpsPanel } from "./AnimOpsPanel";
import { animClipboard } from "./animOps";

const CHX: AnimChannelRow = {
  id: "ch-x", param: "pos_x", time_domain: "clip_local",
  enabled: true, static_value: null, origin_tl_frames: 0,
  keys: [
    { id: "k0", frame: 0, value: 0, interp: "linear" },
    { id: "k1", frame: 12, value: 12, interp: "linear" },
    { id: "k2", frame: 24, value: 24, interp: "linear" },
    { id: "k3", frame: 36, value: 36, interp: "linear" },
  ],
} as AnimChannelRow;

const CLIP = {
  id: "c1", start_frames: 0, in_frame: 0, src_fps_num: 24,
  src_fps_den: 1,
  animation: { version: 1, channels: [CHX] },
} as unknown as TimelineClip;
const TL = { fps_num: 24, fps_den: 1 };
const REFS = [
  { channelId: "ch-x", keyId: "k0", param: "pos_x" },
  { channelId: "ch-x", keyId: "k1", param: "pos_x" },
  { channelId: "ch-x", keyId: "k2", param: "pos_x" },
];

function mount(over: Partial<Parameters<typeof AnimOpsPanel>[0]> = {}) {
  const stage = vi.fn();
  render(<AnimOpsPanel clip={CLIP} detail={TL} selKeys={REFS}
    clipLocal={40} busy={false} stage={stage} {...over} />);
  return stage;
}

describe("AnimOpsPanel — controls + dialogs", () => {
  beforeEach(() => { cleanup(); animClipboard.set(null); });

  it("disables selection ops with no selection; paste stays offered",
    () => {
      animClipboard.set(null);
      mount({ selKeys: [] });
      const b = (t: string) =>
        screen.getByText(t) as HTMLButtonElement;
      expect(b("scale…").disabled).toBe(true);
      expect(b("reverse").disabled).toBe(true);
      expect(b("distribute").disabled).toBe(true);
      expect(b("copy").disabled).toBe(true);
      expect(b("paste…").disabled).toBe(true);      // empty cb
      expect(b("duplicate…").disabled).toBe(true);
    });

  it("enables ops for an editable multi-key selection", () => {
    mount();
    const b = (t: string) =>
      screen.getByText(t) as HTMLButtonElement;
    for (const t of ["scale…", "reverse", "stagger…", "distribute",
                     "ripple…", "copy", "duplicate…"]) {
      expect(b(t).disabled, t).toBe(false);
    }
  });

  it("one-click reverse stages one anim.transform op", () => {
    const stage = mount();
    fireEvent.click(screen.getByText("reverse"));
    expect(stage).toHaveBeenCalledTimes(1);
    const ops = stage.mock.calls[0][0];
    expect(ops).toHaveLength(1);
    expect(ops[0].op).toBe("anim.transform");
    expect(ops[0].family).toBe("reverse");
    expect(ops[0].targets).toEqual([
      { channel_id: "ch-x", key_ids: ["k0", "k1", "k2"] }]);
  });

  it("scale dialog stages factor + pivot; Escape cancels", () => {
    const stage = mount();
    fireEvent.click(screen.getByText("scale…"));
    fireEvent.change(screen.getByLabelText("Scale factor"),
      { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Scale pivot"),
      { target: { value: "center" } });
    fireEvent.click(screen.getByText("Stage scale…"));
    const ops = stage.mock.calls[0][0];
    expect(ops[0].family).toBe("scale");
    expect(ops[0].factor).toBe(2);
    expect(ops[0].pivot).toEqual({ kind: "center" });
    // Escape closes the dialog
    fireEvent.click(screen.getByText("scale…"));
    fireEvent.keyDown(screen.getByTestId("op-scale"),
      { key: "Escape" });
    expect(screen.queryByTestId("op-scale")).toBeNull();
  });

  it("stagger dialog sends interval + direction + groups", () => {
    const stage = mount();
    fireEvent.click(screen.getByText("stagger…"));
    fireEvent.change(screen.getByLabelText("Stagger interval"),
      { target: { value: "4" } });
    fireEvent.change(screen.getByLabelText("Stagger direction"),
      { target: { value: "backward" } });
    fireEvent.click(screen.getByText("Stage stagger…"));
    const op = stage.mock.calls[0][0][0];
    expect(op.family).toBe("stagger");
    expect(op.interval).toBe(4);
    expect(op.direction).toBe("backward");
  });

  it("ripple dialog sends delta + include_subsequent", () => {
    const stage = mount();
    fireEvent.click(screen.getByText("ripple…"));
    fireEvent.change(screen.getByLabelText("Ripple delta"),
      { target: { value: "-8" } });
    fireEvent.click(screen.getByText("Stage ripple…"));
    const op = stage.mock.calls[0][0][0];
    expect(op.family).toBe("ripple");
    expect(op.delta).toBe(-8);
    expect(op.include_subsequent).toBe(true);
  });

  it("copy → paste stages the clipboard payload at the playhead", () => {
    const stage = mount();
    fireEvent.click(screen.getByText("copy"));
    expect(animClipboard.get()?.key_count).toBe(3);
    fireEvent.click(screen.getByText("paste…"));
    // atFrame defaults to the playhead
    const atF = screen.getByLabelText(
      "Paste at frame") as HTMLInputElement;
    expect(atF.value).toBe("40");
    fireEvent.click(screen.getByText("Stage paste…"));
    const op = stage.mock.calls[0][0][0];
    expect(op.family).toBe("paste");
    expect(op.at_frame).toBe(40);
    expect(op.frame_domain).toBe("clip_local");
    const data = op.data as { version: number; key_count: number };
    expect(data.version).toBe(1);
    expect(data.key_count).toBe(3);
    animClipboard.set(null);
  });

  it("duplicate stages a paste-family op at selection + offset", () => {
    const stage = mount();
    fireEvent.click(screen.getByText("duplicate…"));
    fireEvent.change(screen.getByLabelText("Duplicate offset"),
      { target: { value: "48" } });
    fireEvent.click(screen.getByText("Stage duplicate…"));
    const op = stage.mock.calls[0][0][0];
    expect(op.family).toBe("paste");
    expect(op.at_frame).toBe(48);      // first selected 0 + 48
    const data = op.data as { key_count: number };
    expect(data.key_count).toBe(3);
  });
});
