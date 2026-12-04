import {cleanup, fireEvent, render, screen, within} from "@testing-library/react";
import {afterEach, expect, it} from "vitest";
import {MinuteByteOffsets, type ByteOffsets} from "./MinuteByteOffsets";

afterEach(cleanup);

const assumed = {
  reference_directory_bytes: 24, nominal_axis_start_bytes: {X: 31, Y: 39, Z: 47},
  field_start_bit_in_byte: 4,
};
const empty: ByteOffsets = {
  ...assumed, accepted_clock_frames: 0, marker_supported_frames: 0, unresolved_frames: 0,
  layouts: [], clocks: [],
};

it("identifies the assumed payload address when the scan has no clock", () => {
  render(<MinuteByteOffsets offsets={empty}/>);
  expect(screen.getByText(/first byte of the Code 5 directory/)).toHaveTextContent(
    /assumed 24-byte directory, X starts in byte 31, Y in 39, and Z in 47.*bit 4/
  );
  expect(screen.getByText(/observed offsets are unknown/)).toBeVisible();
  expect(screen.queryByRole("table")).toBeNull();
});

it("reports unresolved clock frames when no marker passed", () => {
  render(<MinuteByteOffsets offsets={{...empty, accepted_clock_frames: 126, unresolved_frames: 126,
    clocks: [{clock: 1, accepted_frames: 126, unresolved_frames: 126, marker_supported_frames: 0,
      layouts: [], frames: []}]}}/>);
  expect(screen.getByText(/0 of 126 accepted clock frames/)).toHaveTextContent(/unknown offsets · 126/);
  expect(screen.queryByRole("table")).toBeNull();
});

it("displays measured zero and alternate offsets on the same clock and preserves unresolved frames", () => {
  const d24 = {directory_bytes: 24, delta_bytes: 0, frames: 1, axis_start_bytes: assumed.nominal_axis_start_bytes};
  const d40 = {directory_bytes: 40, delta_bytes: 16, frames: 1, axis_start_bytes: {X: 47, Y: 55, Z: 63}};
  render(<MinuteByteOffsets offsets={{...assumed, accepted_clock_frames: 8, marker_supported_frames: 2,
    unresolved_frames: 6, layouts: [d24, d40], clocks: [
      {clock: 1, accepted_frames: 7, marker_supported_frames: 2, unresolved_frames: 5,
       layouts: [d24, d40], frames: [{slot: 2, directory_bytes: 40}, {slot: 5, directory_bytes: 24}]},
      {clock: 2, accepted_frames: 1, marker_supported_frames: 0, unresolved_frames: 1, layouts: [], frames: []},
    ]}}/>);
  const observations = within(screen.getByRole("table", {name: "Marker-supported XYZ start bytes"}));
  expect(observations.getByRole("row", {name: "24 0 31 39 47 1"})).toBeVisible();
  expect(observations.getByRole("row", {name: "40 +16 47 55 63 1"})).toBeVisible();
  fireEvent.click(screen.getByText("Marker-supported frame slots by clock"));
  const frames = within(screen.getByRole("table", {name: "Frame slots on clock 1"}));
  expect(frames.getByRole("row", {name: "2 40"})).toBeVisible();
  expect(frames.getByRole("row", {name: "5 24"})).toBeVisible();
  expect(screen.getByRole("region", {name: "Byte offsets on clock 2"})).toHaveTextContent(/0 of 1 frames/);
});

it("shows held-carrier candidates and conflicts independently of the full record-marker check", () => {
  const d32 = {directory_bytes: 32, delta_bytes: 8, frames: 1, axis_start_bytes: {X: 39, Y: 47, Z: 55}};
  render(<MinuteByteOffsets offsets={{...empty, accepted_clock_frames: 4, unresolved_frames: 4,
    clocks: [{clock: 1, accepted_frames: 4, marker_supported_frames: 0, unresolved_frames: 4, frames: [], layouts: []}],
    held_marker_candidates: {eligible_frames: 3, supported_frames: 1, conflicting_frames: 1, layouts: [d32],
      clocks: [{clock: 1, eligible_frames: 3, supported_frames: 1,
        frames: [{slot: 21, directory_bytes: 32, parities: [1], marker_signs: [5]}]}]},
  }}/>);
  expect(screen.queryByRole("table", {name: "Marker-supported XYZ start bytes"})).toBeNull();
  const candidates = within(screen.getByRole("region", {name: "Conditional alternate offsets"}));
  expect(candidates.getByText(/held-out carriers/)).toHaveTextContent(/1 of 3 eligible clock frames.*conflicting candidates · 1/);
  expect(candidates.getByRole("row", {name: "32 +8 39 47 55 1"})).toBeVisible();
  fireEvent.click(candidates.getByText("Conditional frame slots and supporting carriers"));
  expect(candidates.getByRole("row", {name: "1 21 32 Odd (5)"})).toBeVisible();
});

it("labels missing marker evidence without assigning any measurements", () => {
  render(<MinuteByteOffsets offsets={{...empty, status: "unavailable", marker_supported_frames: null,
    unresolved_frames: null, held_marker_candidates: {status: "unavailable", eligible_frames: null,
      supported_frames: null, conflicting_frames: null, clocks: [], layouts: []},
  }}/>);
  expect(screen.getByText(/full record-marker observations are unavailable/)).toBeVisible();
  expect(screen.getByText(/held-carrier marker observations are unavailable/)).toBeVisible();
  expect(screen.queryByText(/0 of 0/)).toBeNull();
});
