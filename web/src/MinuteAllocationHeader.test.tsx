import {cleanup, render, screen, within} from "@testing-library/react";
import {afterEach, expect, it} from "vitest";
import {MinuteRecovery} from "./MinuteRecovery";
import {AllocationHeaderResult} from "./MinuteAllocationHeader";

afterEach(cleanup);
it.each([true,false])("links additional masks and only published plots (positive %s)",positive=>{
  const header={strict:9,eligible:9,tested:9,structural_only:3,supported_words:0,ambiguous:0,vetoed:0,control_hits:{},artifact:"base.json"};
  const fragments={tested_frames:3,frames_with_bits:positive?1:0,bits:positive?14:0,complete_bytes:positive?1:0,vetoed_blocks:0,artifact:"extra.json",plot:"extra.png"};
  render(<AllocationHeaderResult header={header} fragments={fragments} clock={2} artifactBase="/files"
    artifacts={(positive?["extra.json","extra.png"]:["extra.json"]).map(name=>({name}))}/>);
  const section=within(screen.getByRole("region",{name:"Additional later-header bits for clock 2"}));
  expect(section.getByText(`${positive?14:0} additional bit observations`)).toBeTruthy();
  expect(section.getByRole("link",{name:/masks and byte offsets/}).getAttribute("href")).toBe("/files/extra.json");
  expect(Boolean(section.queryByRole("link",{name:/bit plot/}))).toBe(positive);
});
it.each(["word","structural","archive"] as const)("shows the later-header evidence available for %s", mode=>{
  const json="clock-01-allocation-header.json", png="clock-01-allocation-header.png";
  const allocation_header = mode === "archive" ? undefined : {
    strict:150, eligible:149, tested:148, structural_only:8, supported_words:mode==="word"?2:0,
    ambiguous:0, vetoed:1, control_hits:{"target/plus2":1}, artifact:json, plot:mode==="word"?png:undefined,
  };
  const clock={clock:1,origin:"strict",nominal_slots:150,strict_slots:150,candidate_slots:0,direct_records:0,axes:{},fields:{},allocation_header};
  render(<MinuteRecovery recovery={{status:"strict_clock",strict_clocks:1,additional_clocks:0,clocks:[clock]}} artifactBase="/artifacts" artifacts={[{name:json},{name:png}]}/>);
  const region=screen.queryByRole("region",{name:"Later allocation header for clock 1"});
  if (mode==="archive") {
    expect(region).toBeNull();
    return;
  }
  const section=within(region!);
  expect(section.getByText(`${mode==="word"?2:0} supported four-byte words`)).toBeTruthy();
  expect(section.getByText(/8 other frames showed header structure/)).toBeTruthy();
  expect(section.getByText(/no full-header CRC/)).toBeTruthy();
  expect(section.getByRole("link",{name:/masks and generator/}).getAttribute("href")).toBe("/artifacts/"+json);
  expect(Boolean(section.queryByRole("link",{name:/supported header bits/}))).toBe(mode==="word");
});
