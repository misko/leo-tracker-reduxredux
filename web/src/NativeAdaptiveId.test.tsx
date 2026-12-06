import {cleanup, fireEvent, render, screen, within} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {AdaptiveIdScans} from "./AdaptiveIdScans";

const base = "/api/v1/adaptive-id-scans";
const run = "adaptive-id-20261206T204500Z-abcde123";
const summary = {
  run_id: run, started_at:"2026-12-06T20:45:00Z", algorithm:"ADAPTID04", status:"complete",
  bank:"1–4", edge:"lower", selection_mode:"balanced", receiver_ids:[0,1],
  sample_rate_hz:10000000, rf_bandwidth_hz:8000000, gain_db:32, edge_ms:20, id_ms:20,
  totals:{pairs:18, complete_pairs:18, ids:[], decoded_visits:0, measured_frames:56},
  native_summary:{repeated_candidate_count:2, heldout_candidate_count:1},
};
const edge = {visits:5, passing_physical_visits:2, valid_receiver_windows:10, passing_receiver_windows:3};
const primary = {ch:1, word:0, visits:3, discovery_visits:2, heldout_visits:1, heldout_visit_numbers:[17], peak_measured:7};
const report = {...summary, artifacts:["edge-doppler.png","candidate-timing.png","cadence.png","edge-id-doppler.png"],
  downloads:["candidate-witnesses.csv"], native:{
    edge:{total:edge,channels:{"1":edge}},
    edge_id_yield:[{channel:1,edge:"matched",usable_pairs:9,measured:3,four_starts:1},
      {channel:1,edge:"quiet",usable_pairs:0,measured:0,four_starts:0}],
    id:{n_id_visits:5,n_id_receiver_windows:10,measured_starts:56,strict_id_count:0,repeated_candidate_count:2,
      heldout_candidate_count:1,wrong_heldout_candidate_count:0,by_channel:{"1":{id_visits:5, measured_starts:56}},
      candidates:[primary, {...primary,word:234,heldout_visits:0,heldout_visit_numbers:[]}]},
    timing:{span_s:1.25,retained_science_duty:.45,same_target_revisit_ms:{id:{median:352.1}},
      all_adjacent_end_to_start_gap_ms:{median:24.05},terminal:{planned:11,delivered:11,skipped:0,invalid:0,cancelled:0},
      per_target:[{channel:1, role:"edge",applied_hz:[959687498],clipped_physical:0},
        {channel:1,role:"id",applied_hz:[1058476562],clipped_physical:0}]}},
};

afterEach(() => {cleanup(); vi.unstubAllGlobals(); history.replaceState({}, "", "/");});

it("shows native evidence, separate held-out and standard counts, settings and sealed figures", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => ({ok:true, json: async () =>
    url.includes("?") ? {items:[summary], next_before:null} : report})));
  render(<AdaptiveIdScans/>);
  const chan = await screen.findByRole("table", {name:"Native scan by channel"});
  expect(chan).toHaveTextContent("959.687498");
  expect(chan).toHaveTextContent("1058.476562");
  expect(chan).toHaveTextContent("2 / 5");
  expect(chan).toHaveTextContent("3 / 10");
  expect(chan).toHaveTextContent("56");
  expect(chan).not.toHaveTextContent("234");
  expect(screen.getByRole("option",{name:/1 held-out low-15/})).toBeInTheDocument();
  expect(screen.getByText("Standard ID reader acceptances").nextSibling).toHaveTextContent("0");
  const candidates = screen.getByRole("table",{name:"Low-15 candidate evidence"});
  expect(within(candidates).getByRole("row",{name:/234/})).toHaveTextContent("Repeat only");
  fireEvent.click(within(candidates).getByText("Held-out match"));
  expect(within(candidates).getByText("Visit numbers 17")).toBeVisible();
  expect(screen.getByText(/20 ms edge \/ 20 ms ID/)).toHaveTextContent("32 dB");
  expect(screen.getByText(/retained IQ/)).toHaveTextContent("352.10 ms");
  const pairs = screen.getByRole("table",{name:"ID frame starts after matched and quiet edges"});
  expect(within(pairs).getByRole("row",{name:/matched/})).toHaveTextContent("1 (11.11%)");
  expect(pairs).not.toHaveTextContent("NaN");
  for (const name of report.artifacts) {
    expect(screen.getAllByRole("img").some(image => image.getAttribute("src") === `${base}/${run}/artifacts/${name}`)).toBe(true);
  }
  const plot = screen.getByRole("img",{name:"Edge Doppler and ID-read CFO"});
  expect(plot.closest("a")).toHaveAttribute("href",`${base}/${run}/artifacts/edge-id-doppler.png`);
  expect(screen.getByRole("link",{name:/Candidate witness pairs/})).toHaveAttribute("href",`${base}/${run}/artifacts/candidate-witnesses.csv`);
  expect(screen.queryByRole("table",{name:"Captured edge and ID visits"})).not.toBeInTheDocument();
});

it("shows the failed capture attempt and its reason without requiring an analysis", async () => {
  const failed = {...summary, native_summary:undefined, status:"failed", error:"Native scanner stopped after a DMA overflow",
    native:null, artifacts:[], totals:{pairs:0,complete_pairs:0,measured_frames:0,ids:[],decoded_visits:0}};
  vi.stubGlobal("fetch", vi.fn(async (url: string) => ({ok:true, json:async () =>
    url.includes("?") ? {items:[failed], next_before:null} : failed})));
  render(<AdaptiveIdScans/>);
  expect(await screen.findByRole("alert")).toHaveTextContent("DMA overflow");
  expect(screen.getByRole("option",{name:/Failed/})).toBeInTheDocument();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});
