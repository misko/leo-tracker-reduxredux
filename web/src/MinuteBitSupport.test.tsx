import {cleanup, render, screen} from "@testing-library/react";
import {afterEach, expect, it} from "vitest";
import {MinuteBitSupport} from "./MinuteBitSupport";
import type {Profile} from "./MinuteProfile";

afterEach(cleanup);

const fit = {supported_bits:1, supported_mask_hex:"8000000000000000", changing_bits:0, midpoint_m:0, velocity_mps:0, quality_passes:true};
const clocks = [1,2].map(clock => ({
  clock, identity:{id_mask:clock===1?"0x8001":"0x8000", id_bits:clock===1?2:1, id_word:null, id_ones:"0x0000", conflict:false},
  motion:{status:"analyzed", axes:{X:fit}}, z_signs:clock===1?1:0, same_frame_xyz:0,
}));
const full = {status:"measured" as const, bits_png:"full--fullsamp-bits.png",clocks,confirmed_ids:[],clock_count:2,
  coarse_peaks:2,seed_pairs:1,accepted_frames:100,eligible_frames:96,rf_dbfs:-20,preamble_sinr_db:0,
  wrong_spacing_pairs:0,best_coarse:1};
const empty = {...full,clocks:[],clock_count:0};
const profile:Profile = {algorithm_name:"FULLSAMP02",tuning:"id",views:{first_half:empty, full, second_half:empty}};
it("uses every acquired clock as the denominator, preserves LSB0 and shades measured Z coverage",() => {
  render(<MinuteBitSupport burst="burst" profile={profile} zMasks={{full:{
    1:{supported:"0000000000000010",in_band:"000000000000003f"}, 2:{supported:"0000000000000000",in_band:"000000000000001f"}
  }}}/>);
  expect(screen.getAllByText("No frame clock")).toHaveLength(8);
  expect(screen.getByText("Full 400 ms · ID0 · 1/2 clocks supported")).toBeInTheDocument();
  expect(screen.getByText("Full 400 ms · X63 · 2/2 clocks supported")).toBeInTheDocument();
  expect(screen.getByText("Full 400 ms · Y0 · 0/2 clocks supported")).toBeInTheDocument();
  expect(screen.getByText("Full 400 ms · Z4 · 1/2 clocks supported")).toBeInTheDocument();
  expect(screen.getByText("Full 400 ms · Z5 · 0/2 clocks supported")).toBeInTheDocument();
  expect(screen.getByText("Full 400 ms · Z6 · Outside the guarded band in every measured clean frame")).toBeInTheDocument();
  expect(screen.getByText("MSB 15")).toBeInTheDocument();
  expect(screen.getAllByText("MSB 63")).toHaveLength(3);
  expect(screen.getAllByText("LSB 0")).toHaveLength(4);
  expect(screen.getByRole("button",{name:"Download bit support PNG"})).toBeEnabled();
});

it("uses one row for a historical recording and labels the unavailable Z test",()=>{
  render(<MinuteBitSupport burst="old" primary={{...full,algorithm_name:"FULLSAMP02"}}/>);
  expect(screen.getByText("Comparable Z test unavailable")).toBeInTheDocument();
  expect(screen.getAllByText("Full 200 ms  (n=2)",{normalizer:t=>t})).toHaveLength(4);
  expect(screen.queryByText("First 200 ms",{exact:false})).toBeNull();
});
