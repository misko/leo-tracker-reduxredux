import {cleanup, fireEvent, render, screen, within} from "@testing-library/react";
import {afterEach, expect, it} from "vitest";
import {type DecisionAudit, MinuteDecisionAudit} from "./MinuteDecisionAudit";

afterEach(cleanup);
const base = "/api/v1/minute-bursts/s/artifacts";
const files = ["full--xyz-decision-audit.png", "full--xyz-decision-audit.json", "full--clock-01-xyz-decision-audit.json"]
  .map(name => ({name, label:name, kind:name.endsWith("png") ? "png" : "json"}));
const row = {baseline:12, added:4, shadow_added:7, conflicts:0, shadow_conflicts:2, new_clock_sites:1, added_repeated_folds_sites:0};
const summary = {
  status:"evaluated" as const, clocks:1, opportunities:12, accepted_frames:7, eligible_frames:5, scored_frames:4, supported_frames:2,
  fill_frames:2, axes:{X:row, Y:{...row, new_clock_sites:undefined}, Z:{...row, added:0, shadow_added:0, new_clock_sites:0}},
  directories:[{directory_bytes:32,frames:2},{directory_bytes:36,frames:1}],
  placement_blank_readings:{
    target:{X:4,Y:4,Z:0},following:{X:2,Y:3,Z:0},displaced_342us:{X:0,Y:1,Z:0},displaced_620us:{X:1,Y:0,Z:2},
  },
  partial_x_increment_by_placement:{target:3,following:2,displaced_342us:0,displaced_620us:1},
};
function display(audit: DecisionAudit) {
  render(<MinuteDecisionAudit audit={audit} artifactBase={base} artifacts={files}/>);
}

it("separates conditional fills from distinct clock bits, random-fold repeats and extra X-only reads", () => {
  display({status:"available", summary});
  expect(screen.getByText(/frame slots passed/)).toHaveTextContent(/7 of 12 frame slots.*supplied 5 frames, of which 4 qualified/);
  expect(screen.getByText(/Markers supported/)).toHaveTextContent(/2 frames.*D32 · 2, D36 · 1.*different addresses/);
  const table = within(screen.getByRole("table", {name:"Held-frame XYZ readings"}));
  expect(table.getByRole("row", {name:"X 12 4 1 0"})).toBeVisible();
  expect(table.getByRole("row", {name:"Y 12 4 — 0"})).toBeVisible();
  fireEvent.click(screen.getByText("Control placements, experimental X and disagreements"));
  const controls = within(screen.getByRole("table", {name:"D24 blank readings at target and control placements"}));
  expect(controls.getByRole("columnheader", {name:"Extra X, partial Y"})).toBeVisible();
  expect(controls.getByRole("row", {name:"Target symbol 4 4 0 3"})).toBeVisible();
  expect(controls.getByRole("row", {name:"620 µs control 1 0 2 1"})).toBeVisible();
  expect(screen.getByText(/Scoring X on/)).toHaveTextContent(/adds 3 X readings/);
  fireEvent.click(screen.getByText("Frame-level decisions and controls"));
  expect(screen.getByRole("link", {name:"Clock 1 decision ledger (JSON)"})).toHaveAttribute("href",base+"/"+files[2].name);
  expect(screen.getByRole("link", {name:"View decision plot"})).toHaveAttribute("href",base+"/"+files[0].name);
});

it("reports an acquired clock without a supported alternate separately from missing evidence", () => {
  display({status:"available", summary:{...summary, status:"no_supported_alternate", supported_frames:0, fill_frames:0, directories:[]}});
  expect(screen.getByText(/No alternate address passed/)).toBeVisible();
  expect(screen.queryByRole("table", {name:/control placements/})).toBeNull();
  expect(screen.queryByText(/Scoring X on/)).toBeNull();
  cleanup();
  display({status:"available", summary:{...summary, status:"no_supported_alternate", scored_frames:0, supported_frames:0, fill_frames:0, directories:[]}});
  expect(screen.getByText(/marker test had no eligible/)).toBeVisible();
  cleanup();
  display({status:"unavailable"});
  expect(screen.getByText(/could not be verified/)).toBeVisible();
  expect(screen.queryByRole("table")).toBeNull();
});

it("reports no clock without a nonexistent count table", () => {
  display({status:"available", summary:{...summary, status:"no_clock", clocks:0}});
  expect(screen.getByText(/no frames to test/)).toBeVisible();
  expect(screen.queryByRole("table")).toBeNull();
});
