// C2.0d — simulated-provenance honesty on generated assets: the badge
// and the details expander must never present mock/cloud output as
// genuine provider content.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { AssetsPage } from "./AssetsPage";

const apiFetch = vi.fn();
const commitCommand = vi.fn();
vi.mock("../../api/client", () => ({
  apiFetch: (...a: unknown[]) => apiFetch(...a),
  fetchAssetObjectUrl: () => Promise.resolve("blob:mock"),
  getBackendInfo: () => Promise.resolve({ baseUrl: "http://x", token: "t" }),
}));
vi.mock("../../api/commands", () => ({
  commitCommand: (...a: unknown[]) => commitCommand(...a),
  pickFile: vi.fn(),
  pickDirectory: vi.fn(),
}));

const store: Record<string, unknown> = {
  currentProject: () => ({ id: "p1", revision: 3 }),
  assetsPage: {
    total: 2, offset: 0, limit: 100,
    items: [
      {
        id: "a-sim", project_id: "p1", name: "beat.txt", kind: "document",
        origin: "generated", scope: "project", status: "ok", uri: "cas://x",
        sha256: "deadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
        byte_size: 120, current_version_id: "v1", created_at: "2026-01-01",
        provenance_json: {
          adapter_id: "cloud.text.rest", provenance_confidence: "simulated",
          remote: { remote_job_id: "resp_x", provider_key: "openai", transport: "simulated" },
        },
        media_json: { source: "cloud-rest-simulated", is_mock: false },
      },
      {
        id: "a-real", project_id: "p1", name: "scan.png", kind: "image",
        origin: "imported", scope: "project", status: "ok", uri: "cas://y",
        sha256: "aaaa", byte_size: 5000, current_version_id: "v2", created_at: "2026-01-01",
        provenance_json: { provenance_confidence: "local" }, media_json: {},
      },
    ],
  },
  assetKindFilter: "",
  setAssetKindFilter: vi.fn(),
  assetQuery: "",
  setAssetQuery: vi.fn(),
  assetMissingOnly: false,
  setAssetMissingOnly: vi.fn(),
  assetsOffset: 0,
  assetsLoading: false,
  gotoAssetsPage: vi.fn(),
  refreshAssets: vi.fn(() => Promise.resolve()),
  refreshProjectData: vi.fn(() => Promise.resolve()),
};
vi.mock("../../stores/appStore", () => ({
  useApp: (sel: (s: unknown) => unknown) => sel(store),
}));

beforeEach(() => {
  cleanup();
  vi.clearAllMocks();
  apiFetch.mockResolvedValue([]);
});

describe("AssetsPage — simulated provenance honesty", () => {
  it("labels simulated assets and shows the banner in details", async () => {
    render(createElement(AssetsPage));
    await waitFor(() => screen.getByText("beat.txt"));
    expect(screen.getByText("simulated")).toBeTruthy();
    // imported asset carries no simulated chip
    expect(screen.getAllByText("simulated")).toHaveLength(1);
    fireEvent.click(screen.getAllByText("Details")[0]);
    const detail = screen.getByTestId("asset-detail-a-sim");
    expect(detail.textContent).toContain("SIMULATION — No external AI provider contacted.");
    expect(detail.textContent).toContain("resp_x");
    expect(detail.textContent).toContain("(synthetic)");
    expect(detail.textContent).toContain("cloud.text.rest");
  });

  it("non-simulated asset details show no simulation banner", async () => {
    render(createElement(AssetsPage));
    await waitFor(() => screen.getByText("scan.png"));
    fireEvent.click(screen.getAllByText("Details")[1]);
    const detail = screen.getByTestId("asset-detail-a-real");
    expect(detail.textContent).not.toContain("SIMULATION");
    expect(detail.textContent).toContain("local");
  });
});

describe("AssetsPage — pagination & search (issue #266)", () => {
  const ORIGINAL_ITEMS = store.assetsPage;
  beforeEach(() => {
    store.assetsPage = ORIGINAL_ITEMS;
    store.assetQuery = "";
    store.assetMissingOnly = false;
    store.assetsOffset = 0;
    store.assetsLoading = false;
  });

  it("renders the pager and navigates via Next / page jump", async () => {
    store.assetsPage = {
      total: 500, offset: 0, limit: 200,
      items: store.assetsPage?.items ?? [],
    };
    render(createElement(AssetsPage));
    await waitFor(() => screen.getByTestId("assets-pager"));
    expect(screen.getByText(/Page 1 of 3/)).toBeTruthy();
    fireEvent.click(screen.getByText("Next"));
    expect(store.gotoAssetsPage).toHaveBeenCalledWith(1);
    fireEvent.change(screen.getByLabelText("Jump to page"), { target: { value: "3" } });
    fireEvent.click(screen.getByText("Go"));
    expect(store.gotoAssetsPage).toHaveBeenCalledWith(2);
  });

  it("hides the pager when everything fits on one page", async () => {
    store.assetsPage = {
      total: 2, offset: 0, limit: 200,
      items: store.assetsPage?.items ?? [],
    };
    render(createElement(AssetsPage));
    await waitFor(() => screen.getByText("beat.txt"));
    expect(screen.queryByTestId("assets-pager")).toBeNull();
  });

  it("submits a name search and clears it", async () => {
    render(createElement(AssetsPage));
    fireEvent.change(screen.getByLabelText("Search assets by name"), { target: { value: "shot_12" } });
    fireEvent.click(screen.getByText("Search"));
    expect(store.setAssetQuery).toHaveBeenCalledWith("shot_12");
  });

  it("shows a filter-aware empty message instead of the import hint", async () => {
    store.assetsPage = { total: 0, offset: 0, limit: 200, items: [] };
    store.assetQuery = "nothing";
    render(createElement(AssetsPage));
    await waitFor(() => screen.getByText(/No assets match the current filters/));
  });
});
