import {fireEvent, render, screen, within} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {MinuteFallback} from "./MinuteFallback";

const recording="one-second", artifactBase="/scan/artifacts";
const counts=()=>Array.from({length:4},()=>Array.from({length:3},()=>Array<number>(64).fill(0)));

function show(clocks:unknown[], tag=recording) {
  vi.stubGlobal("fetch",vi.fn(async()=>({ok:true,json:async()=>({schema:"leo.rooftop-fullsamp06-fallback-evidence/v1",recording:tag,clocks})})));
  render(<MinuteFallback recording={recording} artifactBase={artifactBase}/>);
}

afterEach(()=>vi.unstubAllGlobals());

it("inspects qualified, matched, and missing signs of an exact fallback frame",async()=>{
  const qualified_counts=counts(), matched_counts=counts(), zero="0000000000000000";
  qualified_counts[0][0][63]=1;matched_counts[0][0][63]=1;qualified_counts[0][2][0]=1;
  show([{clock:2,native_frames:4,original_frames:1,fallback_frames:2,unavailable_frames:1,
    qualified_counts, matched_counts, fallback:[
      {slot:12,held_fold:0,time_s:.11,qualified_hex:["8000000000000000",zero,zero],matched_hex:["8000000000000000",zero,zero],matched_ones_hex:["8000000000000000",zero,zero]},
      {slot:80,held_fold:1,time_s:.23,qualified_hex:[zero,zero,"0000000000000001"],matched_hex:[zero,zero,zero],matched_ones_hex:[zero,zero,zero]}]}]);
  const section=within(await screen.findByRole("region",{name:"Trajectory evidence for clock 2"}));
  expect(section.getByText("2 fallback")).toBeVisible();
  expect(section.getByRole("table",{name:"Added RF evidence for clock 2"})).toHaveTextContent("63");
  fireEvent.click(section.getByText("Inspect an added frame"));
  fireEvent.change(section.getByRole("combobox"),{target:{value:"1"}});
  const z=within(section.getByRole("table",{name:"Held RF signs for frame 80"})).getAllByRole("row")[3];
  expect([...z.querySelectorAll("td")].map(x=>x.textContent)).toEqual(["None","None","0","1–63"]);
  expect(screen.getByText("Original and selected XYZ trajectories (JSON)")).toHaveAttribute("href",artifactBase+"/full--fullsamp06.json");
});

it("shows zero additions separately from missing or failed evidence",async()=>{
  show([{clock:1,native_frames:2,original_frames:2,fallback_frames:0,unavailable_frames:0,fallback:[],qualified_counts:counts(),matched_counts:counts()}]);
  expect(await screen.findByText("0 fallback")).toBeVisible();
  expect(screen.queryByText("Inspect an added frame")).toBeNull();
});

it("shows no acquired clock for an empty published result",async()=>{
  show([]); expect(await screen.findByText("No acquired frame clock.")).toBeVisible();
});

it("rejects another recording's evidence",async()=>{
  show([],"other"); expect(await screen.findByText("Fallback evidence could not be loaded for this recording.")).toBeVisible();
});
