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

it("links the published ADAPTID03 Doppler figure from its scan detail", async () => {
  const name = "adaptid03-doppler.png";
  const run = {...detail, artifacts:[name, ...detail.artifacts]};
  mockApi({[root+"?limit=25"]:{items:[run],next_before:null}, [root+"/"+run.run_id]:run});
  render(<AdaptiveIdScans/>);
  const image = await screen.findByRole("img",{name:/ADAPTID03 Doppler by channel and receiver/});
  const url = root+"/"+run.run_id+"/artifacts/"+name;
  expect(image).toHaveAttribute("src",url);
  expect(image.closest("a")).toHaveAttribute("href",url);
});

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
  expect(screen.queryByRole("heading", {name:"ADAPTID01 bit recovery"})).not.toBeInTheDocument();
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

const counts = {id_agree: 89, id_total: 150, marker_agree: 20, marker_total: 40,
  measured_id_agree: 38, measured_id_total: 60, pooled_id_agree: 9, pooled_id_total: 15};
const shared = {...counts, id_agree: 100, marker_agree: 26, pooled_id_agree: 11};
const phase = {scored_visits: 1, measured_frames: 4, fitted_slots: 10, same_frame: counts, shared_dwell: shared,
  coherent_candidate_visits: 1, coherent_candidate_ids_low15: [5190]};
const plots = ["adaptid01-bits.png", "adaptid01-phase.png"];
const evidence = "adaptid01-evidence.json.gz";

it("identifies simultaneous inputs and preserves separate ID and quality evidence for both receivers", async () => {
  const base = detail.visits[0];
  const run = {...detail, algorithm:"ADAPTID02", adaptid02:phase, receiver_ids:[0,1], different_id_visits:1,
    receiver_totals:{"0":{...scan.totals,ids:[0]},"1":{...scan.totals,ids:[42]}},
    visits:[{...base,id:null,ids:[0,42],selected_receiver:0,
      receivers:{"0":{...base,id:0},"1":{...base,id:42,edge_state:"quiet",edge_power_dbfs:-31.25,id_quality_flags:[]}}}]};
  mockApi({[root+"?limit=25"]:{items:[run],next_before:null},[root+"/"+run.run_id]:run});
  render(<AdaptiveIdScans/>);
  expect(await screen.findByText(/2R · RX0 \+ RX1/)).toBeInTheDocument();
  const totals = screen.getByRole("table",{name:"ID recovery by receiver"});
  expect(totals).toHaveTextContent("RX0 · physical RX1"); expect(totals).toHaveTextContent("RX1 · physical RX2");
  expect(screen.getByText("Different receiver IDs · 0, 42")).toBeInTheDocument();
  fireEvent.click(screen.getByText("RX1 · ID 42"));
  expect(screen.getByText(/Edge quiet · -31.3 dBFS/)).toBeVisible();
});

it("shows matched phase statistics, diagnostic candidates and the sealed ADAPTID01 artifacts", async () => {
  const run = {...detail, algorithm:"ADAPTID01", adaptid01:phase, artifacts: [...detail.artifacts, ...plots], downloads:[evidence],
    visits: [{...detail.visits[0], adaptid01:{status:"scored",same_frame:counts,shared_dwell:shared,coherent_candidate_low15:5190}}]};
  mockApi({[root + "?limit=25"]: {items:[run],next_before:null}, [root + "/" + run.run_id]:run});
  render(<AdaptiveIdScans/>);
  const scores = await screen.findByRole("table", {name:"Scan phase agreement"});
  const markerRow = within(scores).getByRole("row", {name:/Known marker signs/});
  expect(markerRow).toHaveTextContent("50.0% (20 / 40)");
  expect(markerRow).toHaveTextContent("65.0% (26 / 40)");
  expect(scores).toHaveTextContent("66.7% (100 / 150)");
  expect(scores).toHaveTextContent("63.3% (38 / 60)");
  expect(screen.getByText("Shared-phase candidate 5190")).toBeInTheDocument();
  expect(within(screen.getByRole("table",{name:"ID recovery by channel"})).queryByText(/5190/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByText("Phase agreement"));
  expect(screen.getByRole("table",{name:"Phase agreement for pair 1"})).toHaveTextContent("73.3% (11 / 15)");
  const artifacts = root + "/" + run.run_id + "/artifacts/";
  for (const name of plots) expect(screen.getAllByRole("img").some(img => img.getAttribute("src") === artifacts + name)).toBe(true);
  expect(screen.getByRole("link",{name:/Download per-frame/})).toHaveAttribute("href",artifacts + evidence);
});

it("labels a scan with no scored dwells and preserves its reason and evidence download", async () => {
  const run = {...detail, algorithm:"ADAPTID01", adaptid01:{...phase,scored_visits:0,fitted_slots:0,measured_frames:0},
    downloads:[evidence], visits:[{...detail.visits[0], adaptid01:{status:"unavailable",reason:"No frame clock"}}]};
  mockApi({[root + "?limit=25"]: {items:[run],next_before:null}, [root + "/" + run.run_id]:run});
  render(<AdaptiveIdScans/>);
  expect(await screen.findByText("No dwell produced held-out phase measurements.")).toBeInTheDocument();
  expect(screen.queryByRole("table",{name:"Scan phase agreement"})).not.toBeInTheDocument();
  expect(screen.getByText("No frame clock")).toBeInTheDocument();
  expect(screen.getByRole("link",{name:/Download per-frame/})).toBeInTheDocument();
});

it("orders per-bit votes from MSB to LSB and preserves ties, missing signs and measured denominators", async () => {
  const tie = {agree:4, total:6, ones:3, measured_agree:1, measured_total:2, folds_agree:2, folds_total:4};
  const empty = {agree:0, total:0, ones:0, measured_agree:0, measured_total:0, folds_agree:0, folds_total:0};
  const bits = [{bit:0,same_frame:empty,shared_phase:empty}, {bit:1,same_frame:tie,shared_phase:{...tie,ones:5}},
    {bit:14,same_frame:{...tie,ones:1},shared_phase:tie}];
  const run = {...detail,adaptid01:phase,visits:[{...detail.visits[0],adaptid01:{status:"scored",same_frame:counts,shared_dwell:shared,bits}}]};
  mockApi({[root+"?limit=25"]:{items:[run],next_before:null},[root+"/"+run.run_id]:run});
  render(<AdaptiveIdScans/>);
  fireEvent.click(await screen.findByText("Phase agreement"));
  fireEvent.click(screen.getByText("Per-bit votes"));
  const [,msb,one,lsb] = within(screen.getByRole("table",{name:"Per-bit votes for pair 1"})).getAllByRole("row");
  expect(msb).toHaveTextContent("MSB 14"); expect(msb).toHaveTextContent("1 / 6 · favors 0");
  expect(one).toHaveTextContent("3 / 6 · tie"); expect(one).toHaveTextContent("5 / 6 · favors 1");
  expect(one).toHaveTextContent("50.0% (1 / 2)"); expect(one).toHaveTextContent("2 / 4");
  expect(lsb).toHaveTextContent("LSB 0"); expect(lsb).toHaveTextContent("No scored signs"); expect(lsb).toHaveTextContent("No scored folds");
});

it("shows the four training predictions, held frame totals and control vetoes in an ADAPTID02 scan", async () => {
  const folds = Array.from({length:4}, (_,fold) => ({fold, training_slots:12, held_slots:4,
    train_word_low15:0, training_weight:12, held_weight:4}));
  const equal = {folds, supported_bits:15, supported_markers:4};
  const sync = {...equal, supported_bits:14, folds:folds.map(f => ({...f,train_word_low15:f.fold===2?1:0,
    training_weight:2,held_weight:.5}))};
  const data = "adaptid02-evidence.json.gz";
  const run = {...detail,algorithm:"ADAPTID02",adaptid02:phase,
    downloads:[data],artifacts:[...detail.artifacts,"adaptid02-bits.png","adaptid02-phase.png"],
    visits:[{...detail.visits[0],adaptid02:{status:"scored",same_frame:counts,shared_dwell:shared,
      frame_holdout:{scheme:"random_frame_4fold", seed:20261206, weightings:{equal,sync},
        control_count:7,qualified_controls:["wrong_time"]}}}]};
  mockApi({[root+"?limit=25"]:{items:[run],next_before:null},[root+"/"+run.run_id]:run});
  render(<AdaptiveIdScans/>);
  expect(await screen.findByRole("heading",{name:"ADAPTID02 bit recovery"})).toBeInTheDocument();
  fireEvent.click(screen.getByText("Random frame holdout"));
  const rows=within(screen.getByRole("table",{name:"Random frame holdout for pair 1"})).getAllByRole("row");
  expect(rows).toHaveLength(5);
  expect(within(rows[3]).getAllByRole("cell").map(c=>c.textContent)).toEqual(["12 / 4","0","1","2.00 / 0.500"]);
  expect(screen.getByRole("table",{name:"Pooled held-frame checks for pair 1"})).toHaveTextContent("14 / 15");
  expect(screen.getByText(/Passing controls 1 \/ 7/)).toHaveTextContent("wrong_time");
  expect(screen.getAllByRole("img")).toHaveLength(4);
  expect(screen.getByRole("link",{name:/Download per-frame/})).toHaveAttribute("href",root+"/"+run.run_id+"/artifacts/"+data);
});
