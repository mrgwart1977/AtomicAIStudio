// Issue #266 — store-level guarantees for asset-browser paging:
// exact query-param construction, offset resets on filter change, page
// clamping, stale-response discard and bounded item counts.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useApp } from "./appStore";
import type { AssetPage } from "../api/types";

const apiFetch = vi.fn();
vi.mock("../api/client", () => ({
  apiFetch: (...a: unknown[]) => apiFetch(...a),
}));

const PAGE = (over: Partial<AssetPage> = {}): AssetPage => ({
  items: [], total: 500, offset: 0, limit: 200, ...over,
});

describe("refreshAssets paging params (#266)", () => {
  beforeEach(() => {
    apiFetch.mockReset().mockResolvedValue(PAGE());
    useApp.setState({
      currentProjectId: "p1",
      assetsPage: null,
      assetKindFilter: "",
      assetQuery: "",
      assetMissingOnly: false,
      assetsOffset: 0,
      assetsLoading: false,
    });
  });

  it("sends limit+offset only by default", async () => {
    await useApp.getState().refreshAssets();
    expect(apiFetch).toHaveBeenCalledWith("/api/projects/p1/assets?limit=200&offset=0");
  });

  it("combines kind, q and missing-status server-side", async () => {
    useApp.setState({ assetKindFilter: "image", assetQuery: "shot", assetMissingOnly: true, assetsOffset: 400 });
    await useApp.getState().refreshAssets();
    const url = apiFetch.mock.calls[0][0] as string;
    expect(url).toContain("offset=400");
    expect(url).toContain("kind=image");
    expect(url).toContain("q=shot");
    expect(url).toContain("status=missing");
  });

  it("filter setters reset the offset to page 0", () => {
    useApp.setState({ assetsPage: PAGE(), assetsOffset: 400 });
    useApp.getState().setAssetQuery("abc");
    expect(useApp.getState().assetsOffset).toBe(0);
    useApp.setState({ assetsOffset: 400 });
    useApp.getState().setAssetMissingOnly(true);
    expect(useApp.getState().assetsOffset).toBe(0);
    useApp.setState({ assetsOffset: 400 });
    useApp.getState().setAssetKindFilter("video");
    expect(useApp.getState().assetsOffset).toBe(0);
  });

  it("gotoAssetsPage clamps to [0, last page]", () => {
    useApp.setState({ assetsPage: PAGE() }); // total 500, size 200 → 3 pages
    useApp.getState().gotoAssetsPage(99);
    expect(useApp.getState().assetsOffset).toBe(400);
    useApp.getState().gotoAssetsPage(-7);
    expect(useApp.getState().assetsOffset).toBe(0);
  });

  it("discards stale responses — latest request wins", async () => {
    let resolveOld!: (p: AssetPage) => void;
    apiFetch
      .mockImplementationOnce(() => new Promise((r) => { resolveOld = r; }))
      .mockResolvedValueOnce(PAGE({ offset: 200 }));
    const s = useApp.getState();
    const old = s.refreshAssets();           // slow request (page 0)
    const fresh = s.refreshAssets();         // newer request wins
    await fresh;
    resolveOld(PAGE({ total: 1, items: [{ id: "stale" } as never] }));
    await old;
    expect(useApp.getState().assetsPage?.total).toBe(500);
    expect(useApp.getState().assetsPage?.items).toHaveLength(0);
    expect(useApp.getState().assetsLoading).toBe(false);
  });

  it("replaces (never accumulates) items across page flips", async () => {
    apiFetch.mockResolvedValueOnce(PAGE({ items: [{ id: "a" } as never], total: 500 }));
    await useApp.getState().refreshAssets();
    apiFetch.mockResolvedValueOnce(PAGE({ items: [{ id: "b" } as never], offset: 200, total: 500 }));
    useApp.setState({ assetsOffset: 200 });
    await useApp.getState().refreshAssets();
    const items = useApp.getState().assetsPage?.items ?? [];
    expect(items.map((a) => a.id)).toEqual(["b"]); // bounded: one page only
  });
});
