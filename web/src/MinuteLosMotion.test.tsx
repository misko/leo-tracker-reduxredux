import {cleanup, fireEvent, render, screen} from "@testing-library/react";
import {afterEach, expect, it} from "vitest";
import {MinuteLosMotion} from "./MinuteLosMotion";

afterEach(cleanup);
const path = "/api/v1/minute-bursts/20261205T000039Z-01/artifacts";

it("renders zero, missing, and paired motion estimates and all four sealed plots", () => {
  render(<MinuteLosMotion artifactBase={path} metrics={{status:"analyzed",clocks:[{
    clock:1, name:"STARLINK-1234", norad:1234, association:"position_candidate",
    acceleration:{frame_stretch_mps2:0}, change:{preamble_mps:502.5, consensus_mps:504.6, spread_mps:15,
      method:"median_three"}, absolute:{reason:"no_prior_calibration"},
  }]}}/>);
  expect(screen.getByRole("cell",{name:"0.0"})).toBeVisible();
  expect(screen.getByText("504.6")).toBeVisible();
  expect(screen.getByText("no prior calibration")).toBeVisible();
  expect(screen.getByRole("link",{name:"Clock metrics (CSV)"})).toHaveAttribute("href",path+"/full--los-metrics.csv");
  for (const [label, name] of [["Carrier offsets","carrier"], ["Acceleration","acceleration"],
    ["Velocity change","velocity-change"], ["Estimator disagreement","disagreement"]]) {
    fireEvent.click(screen.getByRole("button",{name:label}));
    expect(screen.getByRole("img",{name:label+" · line-of-sight motion"})).toHaveAttribute("src",path+"/full--los-"+name+".png");
  }
});

it("offers diagnostic plots and the empty-scan row when no clock qualified", () => {
  render(<MinuteLosMotion artifactBase={path} metrics={{status:"no_clock",clocks:[]}}/>);
  expect(screen.getByText("No frame clock qualified for a motion measurement.")).toBeVisible();
  expect(screen.getByRole("link",{name:"Measurement details (JSON)"})).toHaveAttribute("href",path+"/full--los-metrics.json");
  expect(screen.getByRole("button",{name:"Estimator disagreement"})).toBeVisible();
});

it("withholds links for an invalid supplemental bundle",()=>{
  render(<MinuteLosMotion artifactBase={path} metrics={{status:"unavailable",clocks:[]}}/>);
  expect(screen.getByText("The motion metrics could not be verified.")).toBeVisible();
  expect(screen.queryByRole("img")).toBeNull();
});

it.each([["pending","Earlier scans are still processing."], ["partial","Partial scan history."],
  ["archive_unavailable","Earlier scan measurements were unavailable for this analysis."]])(
  "explains %s history beside the available diagnostics", (history_status, notice)=>{
    render(<MinuteLosMotion artifactBase={path} metrics={{status:"analyzed",history_status,clocks:[]}}/>);
    expect(screen.getByRole("status")).toHaveTextContent(notice);
    expect(screen.getByRole("link",{name:"Clock metrics (CSV)"})).toBeVisible();
  });
