import {cleanup, fireEvent, render, screen, within} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {AdaptiveIdScans} from "./AdaptiveIdScans";

const root = "/api/v1/adaptive-id-scans";
const stamp = "2026-12-06T16:12:32.123Z";
const totals = {pairs: 4, complete_pairs: 4, measured_frames: 20, clock_epochs: 55, decoded_visits: 2,
  ids: [0], matched: {decoded: 0, eligible: 1}, quiet: {decoded: 2, eligible: 2}, excluded_pairs: 1};
const scan = {run_id: "adaptive-id-example", started_at: stamp, status: "complete", selection_mode: "balanced",
  bank: "1-4", edge: "lower", sample_rate_hz: 1e7, rf_bandwidth_hz: 8e6, gain_db: 40, edge_ms: 120, id_ms: 240, totals};
const detail = {...scan, channels: [
  {...totals, channel: 1, by_id: [{id: 0, visits: 2, measured_frames: 18}]},
  {...totals, channel: 2, by_id: [], matched: {decoded: 0, eligible: 0}},
], visits: [{pair_index: 0, channel: 1, edge_at: stamp, id_at: stamp, gap_ms: 45, id_state: "id_confirmed_active",
  edge_state: "quiet", id: 0, measured_frames: 1, clock_epochs: 4, status: "complete",
  frames: [{epoch: 2, offset_ms: 0.1234, sample_counter: "9007199254740993"}]}], artifacts: ["timeline.png", "yield.png"]};
function mockApi(pages: Record<string, unknown>) {
  const mock = vi.fn(async (url: string) => new Response(JSON.stringify(pages[url] ?? {}), {status: url in pages ? 200 : 404}));
  vi.stubGlobal("fetch", mock);
  return mock;
}
afterEach(() => {cleanup(); vi.unstubAllGlobals(); history.replaceState({}, "", "/");});

it("shows edge-conditioned ID rates, conditional ID zero, and exact measured frame counters", async () => {
  mockApi({[root + "?limit=25"]: {items: [scan], next_before: null}, [root + "/" + scan.run_id]: detail});
  render(<AdaptiveIdScans/>);
  const channelTable = await screen.findByRole("table", {name: "ID recovery by channel"});
  const [, one, two] = within(channelTable).getAllByRole("row");
  expect(one).toHaveTextContent("0 × 2"); expect(one).toHaveTextContent("0/1 (0%)"); expect(one).toHaveTextContent("2/2 (100%)");
  expect(two).toHaveTextContent("No eligible visits");
  const visits = screen.getByRole("table", {name: "Captured edge and ID visits"});
  expect(visits).toHaveTextContent("ID 0");
  fireEvent.click(within(visits).getByText("1 measured"));
  expect(screen.getByRole("table", {name: "Measured frame starts for pair 1"})).toHaveTextContent("9007199254740993");
  for (const [i, image] of screen.getAllByRole("img").entries()) {
    expect(image).toHaveAttribute("src", root + "/" + scan.run_id + "/artifacts/" + detail.artifacts[i]);
  }
  expect(screen.getAllByRole("img")).toHaveLength(2);
});
it("continues serving a deep-linked older scan and reports its absence separately from history", async () => {
  history.replaceState({}, "", "/?view=adaptive-id-scans&adaptive_id=missing");
  const mock = mockApi({[root + "?limit=25"]: {items: [scan], next_before: null}});
  render(<AdaptiveIdScans/>);
  expect(await screen.findByRole("alert")).toHaveTextContent("404");
  expect((screen.getByRole("combobox") as HTMLSelectElement).value).toBe("missing");
  expect(mock.mock.calls.map(c => c[0])).not.toContain(root + "/" + scan.run_id);
});
it("shows empty history and does not fabricate zero yields", async () => {
  mockApi({[root + "?limit=25"]: {items: [], next_before: null}});
  render(<AdaptiveIdScans/>);
  expect(await screen.findByText("No adaptiveID scans published on this page.")).toBeInTheDocument();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});
it("paginates with the exclusive cursor and opens the selected scan", async () => {
  const oldScan = {...scan, run_id: "older-example"};
  mockApi({[root + "?limit=25"]: {items: [scan], next_before: scan.run_id},
    [root + "?limit=25&before=" + scan.run_id]: {items: [oldScan], next_before: null},
    [root + "/" + scan.run_id]: detail, [root + "/" + oldScan.run_id]: {...detail, ...oldScan}});
  render(<AdaptiveIdScans/>);
  fireEvent.click(await screen.findByRole("button", {name: "Older"}));
  const latest = await screen.findByRole("option", {name: "Follow newest on this page"});
  fireEvent.change(latest.closest("select")!, {target: {value: oldScan.run_id}});
  expect(window.location.search).toContain("adaptive_id=older-example");
  expect(await screen.findByRole("link", {name: "Link to scan"})).toHaveAttribute("href", "?view=adaptive-id-scans&adaptive_id=older-example");
});
