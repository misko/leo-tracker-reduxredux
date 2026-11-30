import {cleanup, fireEvent, render, screen, within} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {MinuteBursts} from "./MinuteBursts";

const id="20261129T180103Z-02", older="20261129T180103Z-01", base="/api/v1/minute-bursts";
const row={id, scheduled_utc_ns:1_000_000_000, status:"analyzed", attempts:1, window_index:2, capture_mode:"independent",
  clock_count:1, accepted_frames:45, eligible_frames:40, confirmed_ids:[31334], stable_x_bits:1};
const report={clocks:[{clock:1,accepted_frames:45,eligible_frames:40,stable_bits:[{bit:59,value:0}]}],
  artifacts:[{name:"overview.png",label:"Frame search",kind:"png"},{name:"clock-01-bits.png",label:"ID and X bits",kind:"png"}]};
const recording={samples_per_rx:12_000_000,iq_bytes:48_000_000,actual_if_hz:1_328_046_872,sample_rate_hz:60_000_000,
  gain_mode:"manual",science_files:["frame-0000.ci16"],witness_file:"frame-0008.ci16"};
afterEach(()=>{cleanup(); vi.unstubAllGlobals(); window.history.replaceState({},"","/");});

it("opens the published random-frame frequency PNG and keeps the synchronization plot available",async()=>{
  const fit={name:"random-linear-fits.png",label:"Random-frame and full-window frequency fits",kind:"png"};
  const withFits={...report,artifacts:[...report.artifacts,fit]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row],schedule:null} : {...row,recording,report:withFits}})));
  render(<MinuteBursts/>);
  const image=await screen.findByRole("img",{name:fit.label});
  const url=base+"/"+id+"/artifacts/"+fit.name;
  expect(image).toHaveAttribute("src",url);
  expect(image.closest("a")).toHaveAttribute("href",url);
  expect(screen.getByLabelText("Plot")).toHaveValue(fit.name);
  fireEvent.change(screen.getByLabelText("Plot"),{target:{value:"overview.png"}});
  expect(screen.getByRole("img",{name:"Frame search"})).toHaveAttribute("src",base+"/"+id+"/artifacts/overview.png");
});

it("labels verified manual and slow AGC receipts, planned attempts and endpoint readbacks",async()=>{
  const slow={...row,channel:3,planned_channel:2,gain_mode:"slow_attack",planned_gain_mode:"slow_attack"};
  const manual={...row,id:older,channel:2,gain_mode:"manual",manual_gain_db:30};
  const pending={...row,id:id.slice(0,-1)+"3",status:"capturing",planned_channel:4,planned_gain_mode:"slow_attack"};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[slow,manual,pending],schedule:null}
    : {...slow,recording:{...recording,gain_mode:"slow_attack"},report,
      capture_state:{gain_before_db:28,gain_after_db:39}}})));
  render(<MinuteBursts/>);
  expect(await screen.findByText("Verified gain · Slow AGC · RFIC readback 28 dB before capture, 39 dB after capture")).toBeInTheDocument();
  expect(screen.getByText("Verified channel 3 · planned channel 2")).toBeInTheDocument();
  const table=within(screen.getByRole("table"));
  expect(table.getByRole("columnheader",{name:"Channel"})).toBeInTheDocument();
  expect(table.getByRole("cell",{name:"2"})).toBeInTheDocument();
  expect(table.getByRole("cell",{name:"3"})).toBeInTheDocument();
  expect(table.getByRole("cell",{name:"4 Planned"})).toBeInTheDocument();
  expect(table.getByRole("cell",{name:"Manual 30 dB"})).toBeInTheDocument();
  expect(table.getByRole("cell",{name:"Slow AGC"})).toBeInTheDocument();
  expect(table.getByRole("cell",{name:"Slow AGC Planned"})).toBeInTheDocument();
});

it("opens a deep-linked burst, switches plots, exposes real IQ and follows history",async()=>{
  window.history.replaceState({},"","/?view=minute-bursts&burst="+id);
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:url.includes("before=")?[{...row,id:older,status:"analysis_failed"}]:[row],schedule:{active:true,expires_utc_ns:null},
       next_before:url.includes("before=")?null:id}
    : url.endsWith(id)?{...row,report,recording,capture_state:{attempts:3,rejected_overflows:2}}
      :{...row,id:older,status:"analysis_failed",message:"Failed aperture",report:null,recording}})));
  render(<MinuteBursts/>);
  expect(await screen.findByRole("img",{name:"Frame search"})).toHaveAttribute("src",base+"/"+id+"/artifacts/overview.png");
  expect(screen.getByText("Running until paused")).toBeInTheDocument();
  expect(screen.getByText(/Burst 2 of 3/)).toBeInTheDocument();
  expect(screen.getByText("3 capture attempts · 2 dropped for receiver overflow")).toBeInTheDocument();
  expect(screen.getByText(/X59=0/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Plot"),{target:{value:"clock-01-bits.png"}});
  expect(screen.getByRole("img",{name:"ID and X bits"})).toHaveAttribute("src",base+"/"+id+"/artifacts/clock-01-bits.png");
  fireEvent.click(screen.getByText("Verified IQ and capture metadata"));
  expect(screen.getByRole("link",{name:"IQ 1"})).toHaveAttribute("href",base+"/"+id+"/raw/frame-0000.ci16");
  fireEvent.click(screen.getByRole("button",{name:"Older"}));
  expect(await screen.findByText(/Failed aperture/)).toBeInTheDocument();
  expect(screen.getByText("1 capture attempt")).toBeInTheDocument();
  expect(screen.queryByText(/dropped for receiver overflow/)).not.toBeInTheDocument();
  expect(screen.queryByRole("img")).not.toBeInTheDocument();
});

it("shows no-clock and zero measured bits without implying a decode",async()=>{
  const empty={...row,status:"no_clock",accepted_frames:0,eligible_frames:0,clock_count:0,stable_x_bits:0,confirmed_ids:[],
    message:"No repeated timing signal",report:{clocks:[],artifacts:[]},recording,capture_state:{attempts:1,rejected_overflows:0}};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=> url.includes("?")
    ? {items:[empty],schedule:{active:false,enabled:false,expires_utc_ns:null}}:empty})));
  render(<MinuteBursts/>);
  expect(await screen.findByText(/No repeated timing signal/)).toBeInTheDocument();
  expect(screen.getByText("Schedule paused")).toBeInTheDocument();
  expect(screen.getByText("1 capture attempt · 0 dropped for receiver overflow")).toBeInTheDocument();
  expect(screen.getByText("The detailed quality measurements for this window are unavailable.")).toBeInTheDocument();
  expect(screen.getAllByText("Not reached").length).toBe(3);
});

it("separates measured RF power, isolated preamble pairs and untested payload for an unconfirmed clock",async()=>{
  const quality = {rf_dbfs:-33.45, preamble_sinr_db:null, seed_pairs:2, diagnosis:"Two pairs passed, with too few arrivals to establish periodic timing.",
    stages:[
      {key:"rf", label:"Received power", state:"info", summary:"Power at the receiver input.", metrics:[{label:"ADC RMS",value:-33.45,unit:"dBFS"}]},
      {key:"clock", label:"Periodic frame timing",state:"stop",summary:"At least 12 seeds are required.",metrics:[
        {label:"Candidate seeds",value:2},{label:"Qualified preamble SINR",value:null,unit:"dB"}]},
      {key:"id",label:"Spacecraft ID",state:"unreached",summary:"Requires synchronized frames.",metrics:[]},
      {key:"x",label:"X position",state:"unreached",summary:"Requires eligible frames.",metrics:[]},
    ]};
  const empty = {...row,status:"no_clock",accepted_frames:0,stable_x_bits:0,confirmed_ids:[],quality};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[empty],schedule:null} : {...empty,recording,report:{clocks:[],artifacts:[]}}})));
  render(<MinuteBursts/>);
  expect(await screen.findByText(quality.diagnosis)).toBeInTheDocument();
  const table = screen.getByRole("table");
  expect(within(table).getByText("Pairs · no clock")).toBeInTheDocument();
  expect(within(table).getByRole("cell",{name:"-33.5"})).toBeInTheDocument();
  expect(within(table).getByRole("cell",{name:"2"})).toBeInTheDocument();
  expect(within(table).getAllByRole("cell",{name:"—"})).toHaveLength(5);
  expect(screen.getByText("Qualified preamble SINR").nextElementSibling).toHaveTextContent("Unavailable");
  expect(within(screen.getByRole("list",{name:"Independent payload checks"})).getAllByText("Not reached")).toHaveLength(2);
  expect(screen.queryByText("The detailed quality measurements for this window are unavailable.")).not.toBeInTheDocument();
});

it("keeps finite zero distinct from an unavailable SINR and describes capture failure",async()=>{
  const measured={...row,quality:{rf_dbfs:-25,preamble_sinr_db:0,seed_pairs:14}};
  const failure={...row,id:older,status:"failed",message:"DDR overrun",report:null,recording:null};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?") ? {items:[measured,failure]} : failure})));
  render(<MinuteBursts/>);
  expect(await screen.findByText(/DDR overrun/)).toBeInTheDocument();
  expect(screen.getByRole("cell",{name:"0.0"})).toBeInTheDocument();
  expect(screen.getByText(/Acquisition ended before a window verified/)).toBeInTheDocument();
  expect(screen.queryByRole("heading",{name:"Signal and decode stages"})).not.toBeInTheDocument();
});
