import {cleanup,render,screen} from "@testing-library/react";
import {afterEach,expect,it} from "vitest";
import {JointIdAbstention,JointIdClock,LayoutIdClock,LayoutPair,type JointId,type LayoutId,type LayoutIdPair} from "./MinuteLayoutId";

afterEach(cleanup);
const controls={following_symbol:null,displaced_342us:null,displaced_620us:null};
const value:LayoutId={method:"opposite-parity-layout-id-v1",frames:150,halves:6,tested_mask:"0xffff",ones:"0x8011",
  consistent_bits:16,word:32785,control_veto:false,controls,orbit:{status:"unique_visible",norad:12345},artifact:"clock-01-layout-id.json",plot:"clock-01-layout-id.png"};

it.each(["complete","partial","veto"])("displays individual pooled evidence for %s words",state=>{
  const v=state==="complete"?value:state==="veto"?{...value,word:null,control_veto:true,controls:{...controls,following_symbol:32785},orbit:null}:
    {...value,consistent_bits:12,tested_mask:"0xff0f",ones:"0x8001",word:null,orbit:null};
  render(<LayoutIdClock value={v} number={1} conflict={state==="complete"} artifactBase="/art"
    artifacts={[{name:v.artifact},...(state==="complete"?[{name:value.plot!}]:[])]}/>);
  expect(screen.getByRole("region",{name:"Clock 1 pooled layout ID"})).toBeInTheDocument();
  expect(Boolean(screen.queryByText("Conditional RF candidate 32785."))).toBe(state==="complete");
  expect(Boolean(screen.queryByText(/partial signs do not identify/))).toBe(state==="partial");
  expect(Boolean(screen.queryByText(/word, so the candidate was withheld/))).toBe(state==="veto");
  expect(Boolean(screen.queryByText(/gated clock identification conflicts/))).toBe(state==="complete");
  expect(screen.getByRole("link",{name:/halves and carrier evidence/})).toHaveAttribute("href","/art/"+v.artifact);
  expect(Boolean(screen.queryByRole("link",{name:/pooled layout ID bit support/}))).toBe(state==="complete");
});

const end={burst:"20261201T214107Z-02",clock:1,frames:150,half_sizes:[75,75,75,75,75,75],controls,artifact:value.artifact};
it.each([
  ["orbit_corroborated_pair",/Both pre-capture orbit/],["rf_only_pair",/receipt is unavailable/],
  ["clock_conflict",/gated clock identity conflicts/],["cohort_conflict",/third recording leaves/],
  ["control_veto",/control reproduced/],["orbit_conflict",/orbit checks disagree/]
] as const)("separates a %s from standalone and donor-guided IDs",(status,message)=>{
  const p:LayoutIdPair={word:32785,channel:1,local:end,peer:{...end,burst:"20261201T214107Z-03"},
    status,orbit_match:status==="orbit_corroborated_pair",norad:status==="orbit_corroborated_pair"?12345:null,third_window_ids:[1128]};
  render(<LayoutPair pair={p}/>);
  expect(screen.getByText(message)).toBeInTheDocument();
  expect(screen.getByRole("link",{name:p.peer.burst})).toHaveAttribute("href","?view=minute-bursts&burst="+p.peer.burst);
});

it("shows the added sign, its control margin and supplemental evidence source",()=>{
  const v:JointId={...value,method:"full-word-layout-id-v1",word:32785,previous_mask:"0xffef",added_mask:"0x10",min_added_margin:0.25,
    artifact:"clock-01-joint-id.json",plot:"clock-01-joint-id.png"};
  render(<JointIdClock value={v} number={1} conflict={false} artifactBase="/data" artifacts={[{name:v.artifact},{name:v.plot!}]}/>);
  expect(screen.getByRole("region",{name:"Supplemental whole-word ID for clock 1"})).toBeInTheDocument();
  expect(screen.getByText(/retained 15 earlier signs and supported 1 additional bit/)).toBeInTheDocument();
  expect(screen.getByText(/Added bit index · 4 \(MSB 15, LSB 0\)/)).toBeInTheDocument();
  expect(screen.getByRole("link",{name:/half votes and direct sign/})).toHaveAttribute("href","/data/"+v.artifact);
});

it("identifies both sources in an independently repeated mixed-method pair",()=>{
  const p:LayoutIdPair={word:32785,channel:1,local:{...end,method:"full-word-layout-id-v1"},peer:{...end,burst:"20261201T214107Z-03"},
    status:"rf_only_pair",orbit_match:null,norad:null,third_window_ids:[]};
  render(<LayoutPair pair={p}/>);
  expect(screen.getByRole("heading",{name:"Repeated ID with supplemental whole-word evidence · 32785"})).toBeInTheDocument();
  expect(screen.getByRole("cell",{name:"Supplemental whole-word fit"})).toBeInTheDocument();
  expect(screen.getByRole("cell",{name:"Opposite-parity pooled ID"})).toBeInTheDocument();
});

it("distinguishes agreement within the model from signs passing placement controls",()=>{
  render(<JointIdAbstention value={{status:"added_sign_at_control",joint_consistent_bits:16,required_added_bits:3,measured_added_bits:2}}/>);
  expect(screen.getByText("Whole-word ID fit · candidate withheld")).toBeInTheDocument();
  expect(screen.getByText(/16\/16 signs agreed across all six halves.*3 missing signs, 2 beat all placement controls/)).toBeInTheDocument();
});
