import {cleanup, render, screen} from "@testing-library/react";
import {afterEach, expect, it} from "vitest";
import {MinuteGroundTracks, type GroundTracks} from "./MinuteGroundTracks";

afterEach(cleanup);
const base = "/api/v1/minute-bursts/burst/artifacts";
const track = {
  elevation:{verified_height:false,height_m:0,station_revision:"roof",tle_deg:[30,31,32],rf_conditional_deg:[32,33,34]},
  rf_observed_span_s:[0.075,0.6] as const,
  rf_axes:{elapsed_s:[0,.5,1], source:"held RF", frame:"rotating ECEF",axes:{X:{values_m:[1000,1100,1200]}}},
  tle_agreement: {radius_m:317, peer_n:211, p50_m:135},
  positions: [0,0.5,1].map(t=>({utc_ns:1e12+t*1e9,latitude_deg:37+t,longitude_deg:-120,altitude_m:530000})),
  clock: 1, status: "position_candidate" as const, name: "STARLINK-TEST", norad: 12345,
  global_png: "full--clock-01-ground-track-global.png", local_png: "full--clock-01-ground-track-local.png",
  data: "full--clock-01-ground-track.json", midpoint_bounds_ms: 2.3, rf_status: "conditional_xy" as const,
  tle: {line1:"1 12345U first line", line2:"2 12345 second line",provider:"roof", element_epoch_utc_ns:1e9,
        collected_utc_ns:2e9,catalog_sha256:"a".repeat(64)},
};

it("exposes both full-sized figures, causal elements and conditional RF geometry for each candidate", () => {
  render(<MinuteGroundTracks artifactBase={base} tracks={{status:"analyzed",clocks:[track]}}/>);
  expect(screen.getByText("Candidate matched by position")).toBeVisible();
  expect(screen.getByText(/altitude and hemisphere/)).toBeVisible();
  expect(screen.getByText(/0.317 km/)).toBeVisible();
  expect(screen.getByRole("table",{name:"Geometric elevation at station coordinates"})).toHaveTextContent("33.000°");
  expect(screen.getByText(/Roof height is unknown/)).toBeVisible();
  expect(screen.getByText("0.0750–0.6000 s")).toBeVisible();
  expect(screen.getByText(/model extrapolation outside that span/)).toBeVisible();
  expect(screen.getByText("33.000°").closest("td")).not.toHaveTextContent("extrapolated");
  expect(screen.getByText("34.000°").closest("td")).toHaveTextContent("extrapolated");
  expect(screen.getByRole("table",{name:"TLE positions during the science interval"})).toHaveTextContent("37.5000°");
  for(const [title,path] of [["Global",track.global_png],["Local",track.local_png]]){
    const img=screen.getByRole("img",{name:title+" ground track of STARLINK-TEST, clock 1"});
    expect(img.closest("a")).toHaveAttribute("href",base+"/"+path);
    expect(img).toHaveAttribute("src",base+"/"+path);
  }
  expect(screen.getByText("Causal two-line elements (TLE)").closest("details")).toHaveAttribute("open");
  expect(screen.getByLabelText("Two-line elements for clock 1")).toHaveTextContent("1 12345U first line 2 12345 second line");
  const tle=screen.getByRole("link",{name:/Download these orbital elements/});
  expect(tle).toHaveAttribute("download","clock-1-norad-12345.tle");
  expect(decodeURIComponent(tle.getAttribute("href")!.split(",")[1])).toBe("STARLINK-TEST\n1 12345U first line\n2 12345 second line\n");
  expect(screen.getByRole("link",{name:/ground-track data/})).toHaveAttribute("href",base+"/"+track.data);
});

it("shows the cause when a clock has no defensible map and when there is no acquired clock", () => {
  const unavailable: GroundTracks = {status:"analyzed",clocks:[{
    clock:2,status:"unavailable",data:"full--clock-02-ground-track.json",reason:"ambiguous_catalog_match",rf_axes:track.rf_axes,
  }]};
  const panel=render(<MinuteGroundTracks artifactBase={base} tracks={unavailable}/>);
  expect(screen.getByText(/ambiguous catalog match/)).toBeVisible();
  expect(screen.queryByRole("img")).toBeNull();
  expect(screen.getByRole("table",{name:"RF-fitted rotating ECEF coordinates"})).toHaveTextContent("1,100");
  panel.rerender(<MinuteGroundTracks artifactBase={base} tracks={{status:"no_clock",clocks:[]}}/>);
  expect(screen.getByText(/No frame clock/)).toBeVisible();
  panel.rerender(<MinuteGroundTracks artifactBase={base} tracks={{status:"unavailable",clocks:[]}}/>);
  expect(screen.getByText(/could not be verified/)).toBeVisible();
});
