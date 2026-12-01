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

it("opens the measured clock's all-64 PNG and exposes its fit checks, folds and study plots",async()=>{
  const summary={method:"all64-velocity-prior-v1",algorithm_name:"FULLSAMP01",status:"measured",supported_by_clock:[{clock:2,x:27,y:26}]};
  const x={consensus_supported_bits:27,consensus_changing_bits:7,primary_exact_64:0,
    lower_supported_bits:3,reproducible_bits:15,velocity_mps:4750,
    quality:{passes:true,fold_span_mps:20,estimator_difference_mps:15}};
  const y={...x,consensus_supported_bits:26,velocity_mps:-5093.75,quality:{...x.quality,passes:false}};
  const clocks=[{...report.clocks[0],velocity_prior:{status:"insufficient_frames",reason:"Only 9 clean frames."}},
    {...report.clocks[0],clock:2,confirmed_id:30070,velocity_prior:{status:"analyzed",clean_frames:132,axes:{X:x,Y:y}}}];
  const plots=["clock-01-velocity-bits","clock-02-velocity-bits","clock-02-velocity-folds"].map(name=>
    ({name:name+".png",label:name,kind:"png"}));
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[{...row,clock_count:2,velocity_prior:summary}]} : {...row,report:{
      velocity_prior:summary,clocks,artifacts:[...report.artifacts,...plots]},recording}})));
  render(<MinuteBursts/>);
  expect(await screen.findByRole("heading",{name:"FULLSAMP01 · All-64 X/Y motion"})).toBeInTheDocument();
  expect(screen.getByText("Only 9 clean frames.")).toBeInTheDocument();
  expect(screen.getByText("C2 · 27 / 26")).toBeInTheDocument();
  const table=within(screen.getByRole("table",{name:"All-64 position-bit and velocity results"}));
  expect(within(table.getByRole("row",{name:/Velocity quality checks/})).getByText("Failed")).toBeInTheDocument();
  expect(within(table.getByRole("row",{name:/Supported lower bits/})).getAllByText("3")).toHaveLength(2);
  expect(within(table.getByRole("row",{name:/reproduced by both/})).getAllByText("15")).toHaveLength(2);
  expect(screen.getByRole("img",{name:"clock-02-velocity-bits"})).toHaveAttribute("src",base+"/"+id+"/artifacts/"+plots[1].name);
  fireEvent.change(screen.getByLabelText("Plot"),{target:{value:plots[2].name}});
  expect(screen.getByRole("img",{name:"clock-02-velocity-folds"})).toHaveAttribute("src",base+"/"+id+"/artifacts/"+plots[2].name);
  fireEvent.click(screen.getByText(/Reference plots from the 12-hour rooftop study/));
  expect(screen.getByRole("link",{name:/for 25 identified clocks/})).toHaveAttribute("href","/reports/rooftop-velocity-prior/velocity-refinement.png");
  expect(screen.getByRole("link",{name:/across 298 clocks/})).toHaveAttribute("href","/reports/rooftop-velocity-prior/held-bit-support.png");
});

it.each([
  ["FULLSAMP01", "FULLSAMP01 · All-64 X/Y motion"],
  [undefined, "All-64 X/Y motion"],
])("renders availability and both PNGs for a no-clock scan labeled %s",async(algorithmName,heading)=>{
  const summary={method:"all64-velocity-prior-v1",algorithm_name:algorithmName,status:"no_clock",supported_by_clock:[]};
  const plots=["velocity-bits","velocity-folds"].map(name=>({name:name+".png",label:name,kind:"png"}));
  const empty={...row,status:"no_clock",velocity_prior:summary};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[empty]} : {...empty,recording,report:{clocks:[],artifacts:plots,velocity_prior:summary}}})));
  render(<MinuteBursts/>);
  expect(await screen.findByText(/No frame clock passed acquisition/)).toBeInTheDocument();
  expect(screen.getByRole("heading",{name:heading})).toBeInTheDocument();
  if (!algorithmName) expect(screen.queryByText(/FULLSAMP01/)).not.toBeInTheDocument();
  expect(screen.queryByRole("table",{name:"All-64 position-bit and velocity results"})).not.toBeInTheDocument();
  expect(screen.getByLabelText("Plot")).toHaveValue(plots[0].name);
  fireEvent.change(screen.getByLabelText("Plot"),{target:{value:plots[1].name}});
  expect(screen.getByRole("img",{name:"velocity-folds"})).toHaveAttribute("src",base+"/"+id+"/artifacts/"+plots[1].name);
});

it("opens the published random-frame frequency PNG and keeps the synchronization plot available",async()=>{
  const fit={name:"random-linear-fits.png",label:"Random-frame and full-window frequency fits",kind:"png"};
  const withFits={...report,artifacts:[...report.artifacts,fit]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row],schedule:null} : {...row,recording,report:withFits}})));
  render(<MinuteBursts/>);
  expect(await screen.findByText("This report predates the random-frame X/Y analysis.")).toBeInTheDocument();
  const image=await screen.findByRole("img",{name:fit.label});
  const url=base+"/"+id+"/artifacts/"+fit.name;
  expect(image).toHaveAttribute("src",url);
  expect(image.closest("a")).toHaveAttribute("href",url);
  expect(screen.getByLabelText("Plot")).toHaveValue(fit.name);
  fireEvent.change(screen.getByLabelText("Plot"),{target:{value:"overview.png"}});
  expect(screen.getByRole("img",{name:"Frame search"})).toHaveAttribute("src",base+"/"+id+"/artifacts/overview.png");
});

it("prioritizes the first fitted clock's signed motion, agreement, counts and PNG",async()=>{
  const result=(supported_bits:number, agreement:number) => ({supported_bits,agreement,changing_bits:3});
  const bands={static:result(12,0.6),moving:result(20,0.71),free_bit:result(13,0.62)};
  const x={midpoint_m:-2938214,velocity_mps:4656.25,bands:{fit:bands,dynamic:bands,extrapolated:bands},
    consensus_supported_bits:18,consensus_changing_bits:4,consensus_moving_only_bits:3};
  const y={...x,velocity_mps:-5093.75,bands:{...x.bands,fit:{...bands,moving:result(0,0.59)}}};
  const motion={status:"measured",measured_clocks:1,supported_by_clock:[{clock:2,x:20,y:0}]};
  const sparse={...report.clocks[0],xy_motion:{status:"insufficient_frames",eligible_frames:3,reason:"Only 3 eligible frames."}};
  const measured={...report.clocks[0],clock:2,confirmed_id:31660,
    xy_motion:{status:"analyzed",eligible_frames:145,axes:{X:x,Y:y}}};
  const plot={name:"clock-02-xy-motion.png",label:"Held-out X and Y agreement · clock 2",kind:"png"};
  const stats={name:"clock-02-xy-motion.json",label:"Clock 2 X/Y motion data",kind:"json"};
  const withMotion={...report,xy_motion:motion,clocks:[sparse,measured],artifacts:[...report.artifacts,plot,stats]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[{...row,clock_count:2,xy_motion:motion}]} : {...row,report:withMotion,recording}})));
  render(<MinuteBursts/>);
  expect(await screen.findByText("Only 3 eligible frames.")).toBeInTheDocument();
  expect(screen.queryByRole("heading",{name:/FULLSAMP01/})).not.toBeInTheDocument();
  expect(screen.getByText("C2 · 20 / 0")).toBeInTheDocument();
  const clock=within(screen.getByRole("region",{name:"Motion for clock 2"}));
  expect(clock.getByText("145 eligible frames")).toBeInTheDocument();
  expect(clock.getByText("Clock 2 · ID 31660")).toBeInTheDocument();
  const table=within(clock.getByRole("table",{name:"Fitted coordinates and held-out predictions"}));
  expect(within(table.getByRole("row",{name:/Fitted velocity/})).getByText(/-5,093.8/)).toBeInTheDocument();
  expect(within(table.getByRole("row",{name:/Supported positions/})).getByText("12 → 0")).toBeInTheDocument();
  expect(within(table.getByRole("row",{name:/Held-out RF sign agreement/})).getByText("60% → 71%")).toBeInTheDocument();
  expect(screen.getByRole("img",{name:plot.label})).toHaveAttribute("src",base+"/"+id+"/artifacts/"+plot.name);
  fireEvent.click(screen.getByText("Analysis files"));
  expect(screen.getByRole("link",{name:stats.label})).toHaveAttribute("href",base+"/"+id+"/artifacts/"+stats.name);
});

it("shows the no-clock motion reason and status PNG without inventing axis estimates",async()=>{
  const motion={status:"no_clock",measured_clocks:0,supported_by_clock:[]};
  const plot={name:"xy-motion.png",label:"X and Y motion availability",kind:"png"};
  const empty={...row,status:"no_clock",clock_count:0,accepted_frames:0,xy_motion:motion};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[empty]} : {...empty,recording,report:{clocks:[],xy_motion:motion,artifacts:[...report.artifacts,plot]}}})));
  render(<MinuteBursts/>);
  expect(await screen.findByText(/Motion fitting requires a verified frame clock/)).toBeInTheDocument();
  expect(screen.queryByText("Fitted velocity (m/s)")).not.toBeInTheDocument();
  expect(screen.getByRole("img",{name:plot.label})).toHaveAttribute("src",base+"/"+id+"/artifacts/"+plot.name);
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
  expect(within(table).getAllByRole("cell",{name:"—"})).toHaveLength(6);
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
