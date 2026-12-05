import {cleanup, fireEvent, render, screen, within} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {MinuteBursts} from "./MinuteBursts";

it("exports exactly the visible capture page and exposes the selected scan's LOS plots", async () => {
  const second = {...row, id:id.replace(/-02$/, "-03")};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[second,row]} : {...second,recording,los_metrics:{status:"no_clock",clocks:[]},
      report:{artifacts:[],clocks:[]}}})));
  render(<MinuteBursts/>);
  expect(await screen.findByRole("link",{name:"LOS metrics for this page (CSV)"})).toHaveAttribute(
    "href",base+"/los-trends.csv?burst="+second.id+"&burst="+id);
  const panel=within(await screen.findByRole("region",{name:"Line-of-sight motion"}));
  fireEvent.click(panel.getByRole("button",{name:"Acceleration"}));
  expect(panel.getByRole("img")).toHaveAttribute("src",base+"/"+second.id+"/artifacts/full--los-acceleration.png");
});

it("renders a 400 ms comparison and links the sealed half-window evidence",async()=>{
  const view={algorithm_name:"FULLSAMP02",status:"no_clock",clock_count:0,accepted_frames:0,
    eligible_frames:0,coarse_peaks:0,seed_pairs:0,wrong_spacing_pairs:0,best_coarse:.45,
    preamble_sinr_db:null,rf_dbfs:-18,confirmed_ids:[],clocks:[],bits_png:"full--fullsamp-bits.png"};
  const profile={algorithm_name:"FULLSAMP02",tuning:"id",views:{full:view,first_half:view,second_half:{
    ...view,status:"measured",clock_count:1,accepted_frames:25,confirmed_ids:[32611]}},
    comparison:{frames:{shared:0,full_only:0,halves_only:25,distinct:25}}};
  const images=["window-comparison.png","second_half--fullsamp-bits.png"].map(name=>({name,kind:"png",label:name}));
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[{...row,profile}]} : {...row,profile,recording,report:{artifacts:images,clocks:[]}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Full and half-window comparison"}));
  expect(panel.getByRole("row",{name:/Last 200 ms.*32611/})).toBeInTheDocument();
  expect(panel.getByText(/25 distinct starts/)).toBeInTheDocument();
  expect(screen.getByText("32611 · half only")).toBeInTheDocument();
  expect(screen.getByRole("img",{name:"window-comparison.png"})).toHaveAttribute("src",base+"/"+id+"/artifacts/window-comparison.png");
  expect(screen.getByRole("img",{name:"ID and coordinate bit support for "+id})).toBeInTheDocument();
  fireEvent.change(screen.getByRole("combobox",{name:"Plot"}),{target:{value:"second_half--fullsamp-bits.png"}});
  expect(screen.getByRole("img",{name:"second_half--fullsamp-bits.png"})).toHaveAttribute("src",base+"/"+id+"/artifacts/second_half--fullsamp-bits.png");
});

it.each([true,false])("shows the paired FULLSAMP03 plots and each view's decoder", async acquired => {
  const empty={algorithm_name:"FULLSAMP02", status:"no_clock",clock_count:0,accepted_frames:0,
    eligible_frames:0,coarse_peaks:0,seed_pairs:0,wrong_spacing_pairs:0,best_coarse:null,
    preamble_sinr_db:null,rf_dbfs:-18,confirmed_ids:[],clocks:[],bits_png:"full--fullsamp-bits.png"};
  const bits="fullsamp-comparison.png", frames="fullsamp-frame-decisions.png";
  const axis={baseline_bits:5,candidate_bits:7,lost_indices:[23],added_indices:[21,22,24],
    baseline_frame_bits:815,candidate_frame_bits:944};
  const fit={supported_bits:7, changing_bits:2, midpoint_m:100, velocity_mps:12, quality_passes:true};
  const full={...empty,algorithm_name:"FULLSAMP03",clock_count:Number(acquired),
    status:acquired?"measured":"no_clock", confirmed_ids:acquired?[32720]:[], clocks:acquired?[{
      clock:1,identity:{id_word:32720,id_bits:16,id_mask:"ffff",id_ones:"7fd0",conflict:false},
      z_signs:0,same_frame_xyz:0,motion:{status:"analyzed",axes:{X:fit,Y:fit}}}]:[]};
  const profile={algorithm_name:"FULLSAMP03",tuning:"id",views:{full, first_half:empty,second_half:empty},
    algorithm_comparison:{baseline:"FULLSAMP02",candidate:"FULLSAMP03",bits_png:bits,frames_png:frames,
      ledger:"fullsamp-comparison.json",clocks:acquired?[{clock:1,id_word:32720,status:"analyzed",axes:{X:axis,Y:axis}}]:[]}};
  const images=["window-comparison.png",bits,frames].map(name=>({name,kind:"png",label:name}));
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[{...row,profile}]} : {...row,profile,recording,report:{artifacts:images,clocks:[]}}})));
  render(<MinuteBursts/>);
  const decoder=within(await screen.findByRole("region",{name:"Matched decoder results"}));
  const benchmark = screen.getByText("FS02 benchmark · 566 rooftop recordings");
  expect(benchmark.closest("details")).not.toHaveAttribute("open");
  fireEvent.click(benchmark);
  expect(screen.getByRole("link",{name:"Dataset manifest"})).toHaveAttribute("href","/reports/fullsamp-fs02/manifest.json");
  const label = "Change in X and Y bit counts across fitted clocks";
  expect(screen.getByRole("img",{name:label})).toHaveAttribute("src","/reports/fullsamp-fs02/method-distributions.png");
  expect(screen.getByRole("link",{name:"Download "+label})).toHaveAttribute("download","method-distributions.png");
  if(acquired){
    const x=within(decoder.getByRole("row",{name:/32720 X/}));
    expect(x.getByText("5 → 7")).toBeVisible();
    expect(x.getByText("21, 22, 24")).toBeVisible();
    expect(x.getByText("23")).toBeVisible();
    expect(x.getByText("815 → 944")).toBeVisible();
  } else {
    expect(decoder.getByText(/No full-window clock/)).toBeVisible();
    expect(decoder.queryByRole("table")).toBeNull();
  }
  expect(screen.getByRole("rowheader",{name:"First 200 ms · FULLSAMP02"})).toBeVisible();
  expect(screen.getByRole("rowheader",{name:"Full 400 ms · FULLSAMP03"})).toBeVisible();
  expect(screen.getByRole("img",{name:bits})).toHaveAttribute("src",base+"/"+id+"/artifacts/"+bits);
  fireEvent.change(screen.getByRole("combobox",{name:"Plot"}),{target:{value:frames}});
  expect(screen.getByRole("img",{name:frames})).toHaveAttribute("src",base+"/"+id+"/artifacts/"+frames);
});

it.each([[false, false], [true, false], [true, true]])("renders one-second plots when published=%s and measured=%s", async (diagnostics, measured) => {
  const full = {algorithm_name:"FULLSAMP03",duration_ms:1000,status:measured ? "measured" : "no_clock",clocks:[],
    confirmed_ids:[],clock_count:0,accepted_frames:0,eligible_frames:0,coarse_peaks:0,
    seed_pairs:0,wrong_spacing_pairs:0,rf_dbfs:-20,preamble_sinr_db:null,best_coarse:null};
  const profile = {algorithm_name:"FULLSAMP03",tuning:"xyz",views:{full},
    algorithm_comparison:{baseline:"FULLSAMP02",candidate:"FULLSAMP03",clocks:[],
      bits_png:"fullsamp-comparison.png",frames_png:"fullsamp-frame-decisions.png",ledger:"fullsamp-comparison.json"}};
  const timing = [
    ["full--signal-visibility.png", "Signal visibility across the one-second recording", "Signal visibility"],
    ["full--models-and-orbit.png", "Velocity and frequency drift by model order", "Velocity and drift"],
    ["full--curvature-vs-fleet.png", "Frame timing curvature and the visible causal TLE fleet", "Timing and fleet acceleration"],
    ["full--carrier-doppler.png", "Received carrier offset and apparent Doppler from frame timing", "CFO and Doppler"],
    ["full--frame-stretch.png", "Frame timing drift and stretch", "Frame stretch"],
    ["buffer-timeline.png", "Science buffers and endpoint witness", "Buffer timeline"],
  ];
  const images = [{name:"fullsamp-comparison.png",kind:"png",label:"X/Y agreement"},
    ...(diagnostics ? timing.map(([name,label]) => ({name,kind:"png",label})) : [])];
  const selected = {...row,profile,fullsamp:full};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[selected]} : {...selected,recording,report:{artifacts:images,clocks:[]}}})));
  render(<MinuteBursts/>);
  expect(await screen.findByRole("heading",{name:"One-second XYZ capture"})).toBeVisible();
  expect(screen.getByRole("rowheader",{name:"Full 1 s · FULLSAMP03"})).toBeVisible();
  expect(screen.getByText("FULLSAMP03 · 1 s")).toBeVisible();
  expect(screen.queryByRole("rowheader",{name:/First 200 ms/})).toBeNull();
  const preferred = measured ? timing[1] : timing[0];
  expect(screen.getByRole("img",{name:diagnostics ? preferred[1] : "X/Y agreement"})).toHaveAttribute(
    "src",base+"/"+id+"/artifacts/"+(diagnostics ? preferred[0] : "fullsamp-comparison.png"));
  if (diagnostics) {
    const controls = within(screen.getByRole("group", {name:"Capture diagnostics"}));
    if (measured) expect(controls.queryByText(/full window yielded no frame clock/i)).toBeNull();
    else expect(controls.getByText(/full window yielded no frame clock/i)).toBeVisible();
    for (const [file, description, label] of timing) {
      const button = controls.getByRole("button", {name:label});
      fireEvent.click(button);
      expect(button).toHaveAttribute("aria-pressed", "true");
      const image = screen.getByRole("img", {name:description});
      const url = base+"/"+id+"/artifacts/"+file;
      expect(image).toHaveAttribute("src", url);
      expect(image.closest("a")).toHaveAttribute("href", url);
    }
  } else {
    expect(screen.queryByRole("group", {name:"Capture diagnostics"})).toBeNull();
  }
  expect(screen.queryByRole("region", {name:"Analysis queue at last capture check"})).toBeNull();
});

it.each([["xyz",1342343748,56,"Reference XYZ"], ["xyz_direct",1341810376,56,"Direct XYZ"],
  ["xyz_direct_49_68",1341810376,49.68,"Tight direct XYZ"]] as const)(
  "shows the verified %s tuning and all FULLSAMP04 frame and confidence plots", async (tuning, actualIf, bandwidthMHz, label) => {
    const full={algorithm_name:"FULLSAMP04",duration_ms:1000,status:"measured",clocks:[],
      confirmed_ids:[],clock_count:0,accepted_frames:0,eligible_frames:0,coarse_peaks:0,
      seed_pairs:0,wrong_spacing_pairs:0,best_coarse:null};
    const profile={algorithm_name:"FULLSAMP04",tuning,views:{full},
      algorithm_comparison:{baseline:"FULLSAMP03",candidate:"FULLSAMP04",clocks:[],
        bits_png:"fullsamp-comparison.png",frames_png:"fullsamp-frame-decisions.png",ledger:"fullsamp-comparison.json"}};
    const images=[["full--fullsamp04-timing.png","Added frame starts"],
      ["full--fullsamp04-direct.png","Direct XYZ signs"],
      ["full--fullsamp04-confidence.png","Bit confidence and coverage"]].map(([name,label]) => ({name,kind:"png",label}));
    const selected={...row,profile,fullsamp:full,tuning,actual_if_hz:actualIf,rf_bandwidth_hz:bandwidthMHz*1e6};
    vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
      ? {items:[selected]} : {...selected,recording:{...recording,actual_if_hz:actualIf},report:{artifacts:images,clocks:[]}}})));
    render(<MinuteBursts/>);
    expect(await screen.findByText(`Verified tuning · ${label} · ${(actualIf/1e6).toFixed(6)} MHz IF · ${bandwidthMHz} MHz RF bandwidth`)).toBeVisible();
    expect(screen.getByText(`${label} · ${bandwidthMHz} MHz`)).toBeVisible();
    expect(Boolean(screen.queryByText(/nominal RF filter edges/))).toBe(tuning === "xyz_direct_49_68");
    expect(screen.getByRole("rowheader",{name:"Full 1 s · FULLSAMP04"})).toBeVisible();
    expect(screen.getByRole("heading",{name:"FULLSAMP03 → FULLSAMP04 · matched 1 s clocks"})).toBeVisible();
    for(const {label:plotLabel,name} of images){
      fireEvent.click(screen.getByRole("button",{name:plotLabel}));
      expect(screen.getByRole("img",{name:plotLabel})).toHaveAttribute("src",base+"/"+id+"/artifacts/"+name);
    }
  }
);

it("shows the FULLSAMP07 prediction coverage and its sealed evidence", async () => {
  const full={algorithm_name:"FULLSAMP07",duration_ms:1000,status:"measured",clocks:[],clock_count:0,
    coarse_peaks:0,seed_pairs:0,accepted_frames:24,eligible_frames:24,wrong_spacing_pairs:0,confirmed_ids:[]};
  const profile={algorithm_name:"FULLSAMP07",tuning:"xyz",views:{full},
    algorithm_comparison:{baseline:"FULLSAMP04",candidate:"FULLSAMP05",clocks:[]},trajectory_analysis:{
    predicted_frames:20,native_frames:24,source_frames:{prefix:3}}};
  const name="full--fullsamp07-selection.png";
  const fullsamp={...full,algorithm_name:"FULLSAMP05"};
  const images=[{name,kind:"png",label:"FULLSAMP07 trajectory sources and held XYZ agreement by bit"},
    {name:"full--models-and-orbit.png",kind:"png",label:"Velocity diagnostics"}];
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[{...row,profile,fullsamp}]} : {...row,profile,fullsamp,recording,report:{artifacts:images,clocks:[]}}})));
  render(<MinuteBursts/>);
  expect(await screen.findByText("FULLSAMP07 · 1 s")).toBeVisible();
  expect(screen.queryByText("FULLSAMP05 · 1 s")).toBeNull();
  expect(await screen.findByText(/20 of 24 native frame observations/)).toHaveTextContent(/fallback supplied 3/);
  expect(screen.getByText("FULLSAMP05 bit support")).toBeInTheDocument();
  expect(screen.getByTitle("FULLSAMP05 supported X and Y bit counts")).toBeVisible();
  expect(screen.getByRole("link",{name:"Per-fold trajectories, velocities and RF evidence"}))
    .toHaveAttribute("href",base+"/"+id+"/artifacts/full--fullsamp07.json");
  expect(screen.getByRole("button",{name:"FULLSAMP07 trajectory selection and XYZ agreement"})).toHaveAttribute("aria-pressed","true");
  expect(screen.getByRole("img",{name:images[0].label})).toHaveAttribute("src",base+"/"+id+"/artifacts/"+name);
});

it.each(["measured","no_clock"])("opens FULLSAMP05 diagnostics and the optional decision audit on a %s scan", async status => {
  const counts={baseline:40,added:10,promoted:50,strict_added:4};
  const clocks=status === "measured" ? [{clock:1,accepted_frames:2,identity:{id_bits:0,id_word:null},
    z_signs:0,same_frame_xyz:0,motion:{axes:{}},upper_sign_estimates:{X:counts,Y:counts,Z:counts}}] : [];
  const full={algorithm_name:"FULLSAMP05",duration_ms:1000,status,clocks,clock_count:clocks.length,
    coarse_peaks:0,seed_pairs:0,accepted_frames:0,eligible_frames:0,wrong_spacing_pairs:0,confirmed_ids:[]};
  const profile={algorithm_name:"FULLSAMP05",tuning:"xyz",views:{full},
    algorithm_comparison:{baseline:"FULLSAMP04",candidate:"FULLSAMP05",clocks:[]}};
  const plots=[["fusion","Upper-sign fusion"],["motion","Motion signs"],["windows","Window sizes and overlap"],
    ["peers","Overlapping clocks"],["layout","Record layout and band"],["assignment","Frame-start assignment"]];
  const images=[...plots.map(([part,label])=>({name:`full--fullsamp05-${part}.png`,label,kind:"png"})),
    {name:"full--xyz-decision-audit.png",label:"XYZ decision audit",kind:"png"},
    {name:"full--signal-visibility.png",label:"Signal visibility",kind:"png"}];
  const xyz_byte_offsets={status:"available",reference_directory_bytes:24,
    nominal_axis_start_bytes:{X:31,Y:39,Z:47},field_start_bit_in_byte:4,
    accepted_clock_frames:clocks.length*2,marker_supported_frames:0,unresolved_frames:clocks.length*2,layouts:[],
    clocks:clocks.map(c=>({clock:c.clock,status:"available",accepted_frames:2,marker_supported_frames:0,
      unresolved_frames:2,frames:[],layouts:[]}))};
  const zero={baseline:0,added:0,shadow_added:0,conflicts:0,shadow_conflicts:0};
  const xyz_decision_audit={status:"available",summary:{status:clocks.length?"no_supported_alternate":"no_clock",
    opportunities:2*clocks.length,accepted_frames:2*clocks.length,eligible_frames:0,supported_frames:0,
    fill_frames:0,clocks:clocks.length,directories:[],axes:{X:zero,Y:zero,Z:zero}}};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[{...row,profile}]} : {...row,profile,xyz_byte_offsets,xyz_decision_audit,report:{artifacts:images,clocks:[]}}})));
  render(<MinuteBursts/>);
  const group=within(await screen.findByRole("group",{name:"Capture diagnostics"}));
  const initial=status === "no_clock" ? "Signal visibility" : "Upper-sign fusion";
  expect(group.getByRole("button",{name:initial})).toHaveAttribute("aria-pressed","true");
  expect(screen.getByRole("heading",{name:"FULLSAMP04 → FULLSAMP05 · matched 1 s clocks"})).toBeVisible();
  expect(screen.getByRole("region",{name:"XYZ byte offsets"})).toHaveTextContent(
    status === "measured" ? "0 of 2 accepted clock frames" : "No frame clock was acquired.");
  expect(screen.getByRole("region",{name:"Alternate XYZ readout"})).toHaveTextContent(
    status === "measured" ? "No alternate address passed" : "no frames to test");
  if(status === "measured"){
    const estimates=within(screen.getByRole("table",{name:"XYZ frame-bit counts"}));
    for(const axis of ["X","Y","Z"]) expect(estimates.getByRole("row",{name:`1 ${axis} 40 10 50 4`})).toBeVisible();
  }else{
    expect(screen.getByText("No frame clock was available for upper-bit window fusion.")).toBeVisible();
  }
  for(const {name,label} of images){
    fireEvent.click(group.getByRole("button",{name:label}));
    expect(screen.getByRole("img",{name:label})).toHaveAttribute("src",base+"/"+id+"/artifacts/"+name);
  }
  fireEvent.click(screen.getByText("FS04 benchmark · 936 one-second rooftop recordings"));
  expect(screen.getByRole("img",{name:"Additional XYZ signs per recording"}))
    .toHaveAttribute("src","/reports/fullsamp-fs04/distributions.png");
});

it.each([true,false])("shows the timestamped queue check with deferred=%s", async held => {
  const check = {checked_utc_ns:Date.parse("2026-12-03T03:28:00Z")*1e6,
    status:held?"deferred":"admitted", reasons:held?["oldest_unpublished_overdue"]:[], unpublished:1,
    pending:0, analyzing:0, retry_delayed:1, retry_ready:0, max_unpublished:6, max_analysis_age_s:300,
    oldest_scheduled_age_s:held?365:19};
  vi.stubGlobal("fetch",vi.fn(async ()=>({ok:true,json:async()=>({items:[],schedule:{
    active:true,enabled:true,expires_utc_ns:null,last_analysis_pacing_check:check}})})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Analysis queue at last capture check"}));
  expect(screen.queryByText(/cycle starts at least/i)).not.toBeInTheDocument();
  expect(panel.getByRole("heading")).toHaveTextContent(held?"deferred at last check · overdue analysis":"admitted at last check");
  expect(panel.getByText(/unpublished · 0 pending · 0 analyzing · 1 awaiting retry/)).toBeVisible();
  expect(panel.getByText(/Queue limit 6 including the next triplet/)).toHaveTextContent("Age limit 300 s");
  expect(panel.getByRole("time")).toHaveAttribute("datetime","2026-12-03T03:28:00.000Z");
});

it("shows the scheduled start spacing and independent waiting and running deadlines", async () => {
  const check = {
    checked_utc_ns:Date.parse("2026-12-05T05:28:00Z")*1e6, start_period_s:45,
    status:"deferred", reasons:["insufficient_analysis_capacity","oldest_unpublished_overdue","oldest_running_overdue"],
    unpublished:9, pending:1, analyzing:8, retry_delayed:0, retry_ready:0,
    live_running:7, unconfirmed_analyzing:1, max_unpublished:10,
    oldest_waiting_age_s:314, max_analysis_age_s:300, oldest_running_age_s:905, max_running_age_s:900,
  };
  vi.stubGlobal("fetch",vi.fn(async ()=>({ok:true,json:async()=>({items:[],schedule:{
    active:true,enabled:true,expires_utc_ns:null,last_analysis_pacing_check:check}})})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Analysis queue at last capture check"}));
  expect(screen.getByText(/Cycle starts at least 45 s apart/)).toBeVisible();
  expect(panel.getByRole("heading")).toHaveTextContent("queue limit · waiting analysis overdue · running analysis overdue");
  const limits = panel.getByText(/Queue limit 10 including the next triplet/);
  expect(limits).toHaveTextContent("Confirmed running 7. Missing worker for 1 marked analyzing.");
  expect(limits).toHaveTextContent("Oldest waiting burst 314 s. Oldest running burst 905 s.");
  expect(limits).toHaveTextContent("Waiting limit 300 s. Running limit 900 s. Both ages are measured from capture.");
});

it.each([true,false])("renders the single-frame grammar, controls and policy disagreements",async positive=>{
  const artifact="clock-01-layout-grammar.json",plot="clock-01-layout-grammar.png";
  const changing_x={frames:1,plot:"clock-01-layout-grammar-motion.png",cross_frame_comparison:{grammar_only:1},
    counts:{target:{tested:7,fixed_24:2,proposed_32:5,wrong_epoch_tested:4,proper_epoch_matches:3,wrong_epoch_expected_matches:1.5}}};
  const layout_grammar={tested:17,fixed_24:5,alternates:positive?2:0,vetoed:1,abstained:positive?9:11,field_comparisons:positive?2:0,structural_only:0,
    lengths:positive?{"24":5,"32":2}:{"24":5},controls:{following_symbol:1,minus2:0,plus2:0,inverted:0,displaced_342us:0,displaced_620us:0},
    signature_comparison:positive?{same_alternate:1,grammar_only:1,different_alternates:0}:null,artifact,plot:positive?plot:undefined,
    changing_x:positive?changing_x:undefined};
  const c={clock:1,origin:"strict",nominal_slots:150,strict_slots:17,candidate_slots:0,direct_records:0,axes:{},fields:{},layout_grammar};
  const recovery={status:"strict_clock",strict_clocks:1,additional_clocks:0,clocks:[c]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report:{...report,recovery,artifacts:[
      {name:artifact,kind:"json",label:"Single-frame decisions"},...(positive?[{name:plot,kind:"png",label:"Single-frame heatmap"},
      {name:changing_x.plot,kind:"png",label:"Held X heatmap"}]:[])]}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Single-frame directory check for clock 1"}));
  expect(panel.getByText(/17 strict frames tested/)).toBeInTheDocument();
  expect(Boolean(panel.queryByText(/1 same alternate/))).toBe(positive);
  expect(Boolean(panel.queryByRole("link",{name:/directory heatmap/}))).toBe(positive);
  expect(Boolean(panel.queryByRole("row",{name:"Target 7 2 5 3/4 1.5"}))).toBe(positive);
  expect(Boolean(panel.queryByRole("link",{name:/changing X carriers/}))).toBe(positive);
  expect(panel.getByRole("link",{name:/decisions, margins and field signs/})).toHaveAttribute("href",base+"/"+id+"/artifacts/"+artifact);
});

it.each([true,false])("shows conditional directory counts and sealed links, including abstentions",async positive=>{
  const artifact="clock-01-layout-signature.json", plot="clock-01-layout-signature.png";
  const measure={tested:27,fixed_24:4,proposed:22,additional_tested:3,additional_agree:2};
  const motion_check={frames:2,plot:"clock-01-layout-signature-motion.png",
    counts:{x:{target:measure},y:{target:measure}}};
  const layout_signature={tested:31,emitted:positive?2:0,nominees:positive?3:0,vetoed:positive?1:0,
    matched_both_parities:1,controls:{following_symbol:0,minus2:0,plus2:0,inverted:1,displaced_342us:0,displaced_620us:0},
    lengths:positive?{"32":2}:{},artifact,plot:positive?plot:undefined,motion_check:positive?motion_check:undefined};
  const c={clock:1,origin:"strict",nominal_slots:150,strict_slots:31,candidate_slots:0,direct_records:0,axes:{},fields:{},layout_signature};
  const recovery={status:"strict_clock",strict_clocks:1,additional_clocks:0,clocks:[c]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report:{...report,recovery,artifacts:[
      {name:artifact,kind:"json",label:"Conditional signs"},...(positive?[{name:plot,kind:"png",label:"Conditional signs heatmap"},
        {name:motion_check.plot,kind:"png",label:"Motion check"}]:[])]}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Conditional directory placements for clock 1"}));
  expect(panel.getByText(new RegExp(`${positive?2:0} of 31 strict frames`))).toBeInTheDocument();
  expect(Boolean(panel.queryByText(/same length in 1 frame/))).toBe(positive);
  expect(panel.getByRole("link",{name:/fixed-24 signs/})).toHaveAttribute("href",base+"/"+id+"/artifacts/"+artifact);
  expect(Boolean(panel.queryByRole("link",{name:/conditional placement heatmap/}))).toBe(positive);
  expect(Boolean(panel.queryByRole("link",{name:/held motion heatmap/}))).toBe(positive);
  if(positive) expect(panel.getAllByText("22/27")).toHaveLength(2);
});

it.each([true,false])("shows separately measured Z shoulder signs and sealed diagnostic links",async positive=>{
  const artifact="clock-01-shoulder-z.json", plot="clock-01-shoulder-z.png";
  const shoulder_z={artifact,plot:positive?plot:undefined,frames:10,measurements:78,bit_indices_lsb0:[11,12,13],
    target_exceeds_controls:positive,matching_groups:positive?4:2,tested_groups:4,sss_matches_tested:{target:[58,78],displaced_342us:[40,78],displaced_620us:[37,78]}};
  const c={clock:1,origin:"strict",nominal_slots:150,strict_slots:12,candidate_slots:0,direct_records:0,axes:{},fields:{},shoulder_z};
  const recovery={status:"strict_clock",strict_clocks:1,additional_clocks:0,clocks:[c]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report:{...report,recovery,artifacts:[
      {name:artifact,kind:"json",label:"Measurements"},...(positive?[{name:plot,kind:"png",label:"Z shoulder"}]:[])]}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Z shoulder measurements for clock 1"}));
  expect(panel.getByText(/78 additional RF measurements across 10 strict frames, assuming a 24-byte directory/)).toBeInTheDocument();
  expect(panel.getByRole("link",{name:/tones, offsets and controls/})).toHaveAttribute("href",base+"/"+id+"/artifacts/"+artifact);
  expect(Boolean(panel.queryByRole("link",{name:/heatmap/}))).toBe(positive);
});

it("keeps prefix-only and conflicting bit observations separate in the per-frame sources table",async()=>{
  const name="clock-01-position-bit-sources.png";
  const recovery={status:"strict_clock",strict_clocks:1,additional_clocks:0,clocks:[{
    clock:1,origin:"strict",nominal_slots:150,strict_slots:140,candidate_slots:0,direct_records:0,axes:{},fields:{},
    position_bit_sources:{plot:name,axes:{X:{frames:137,curved_rf:3201,prefix_only:395,conflicts:2,consistent:3594}}}}]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report:{...report,recovery,artifacts:[...report.artifacts,{name,label:"Bit sources",kind:"png"}]}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Position bit sources for clock 1"}));
  expect(panel.getByRole("row",{name:"X 137 3,201 395 2 3,594"})).toBeInTheDocument();
  expect(panel.getByRole("link",{name:"Clock 1 bit sources by frame"})).toHaveAttribute("href",base+"/"+id+"/artifacts/"+name);
});

it("shows matching-observation support separately from raw tone counts and opens the recovery PNG",async()=>{
  const recovery={status:"strict_clock",strict_clocks:1,additional_clocks:0,clocks:[{
    clock:1,origin:"strict",nominal_slots:150,strict_slots:126,candidate_slots:8,direct_records:0,
    axes:{X:{baseline:12,common:15,weighted:19}},fields:{z:{in_band:1350,measured:1340,matched_control_measured:990}},
    constant_bits:{id:11,z:3},conflicting_ids:true}]};
  const plot={name:"clock-01-recovery-bits.png",label:"Measured coordinate tones",kind:"png"};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[{...row,recovery}]} : {...row,recording,report:{...report,recovery,artifacts:[...report.artifacts,plot]}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Frame and bit recovery"}));
  expect(panel.getByText(/126 strict starts.*8 additional candidates.*150 opportunities/)).toBeInTheDocument();
  expect(panel.getByRole("row",{name:"X 12 15 19"})).toBeInTheDocument();
  expect(panel.getByText(/conflicting ID reads/)).toBeInTheDocument();
  expect(panel.getByText(/ID 11 · Z 3/)).toBeInTheDocument();
  expect(panel.getByRole("row",{name:"Z 1,350 1,340 990"})).toBeInTheDocument();
  expect(screen.getByRole("img",{name:plot.label})).toHaveAttribute("src",base+"/"+id+"/artifacts/"+plot.name);
  expect(panel.getByText(/tone map assumes a 24-byte directory/)).toBeInTheDocument();
  expect(panel.queryByText(/directory layouts ·/)).not.toBeInTheDocument();
  expect(panel.queryByText(/Carrier coverage by directory length/)).not.toBeInTheDocument();
  expect(panel.queryByRole("region",{name:/Model-inferred position prefixes/})).toBeNull();
  expect(panel.queryByRole("region",{name:/Binary modulation for clock/})).toBeNull();
  expect(panel.queryByRole("table",{name:/Fine motion for clock/})).toBeNull();
  expect(panel.queryByRole("region",{name:/Conditional directory placements/})).toBeNull();
});

it.each([0, 12])("shows the parity modulation denominator and matched controls for %i tested frames",async tested=>{
  const plot={name:"clock-02-parity-modulation.png",label:"Binary modulation",kind:"png"};
  const parity_modulation={tested,positive:{target:9,wrong_pn:1,displaced_342us:0,displaced_620us:2},
    plot:tested ? plot.name : undefined};
  const c={clock:2,origin:"strict",nominal_slots:150,strict_slots:12,candidate_slots:0,direct_records:0,
    axes:{},fields:{},parity_modulation};
  const recovery={status:"strict_clock",strict_clocks:1,additional_clocks:0,clocks:[c]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report:{...report,recovery,artifacts:[plot]}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Binary modulation for clock 2"}));
  if(tested){
    expect(panel.getByText("9 of 12 tested frames")).toBeInTheDocument();
    expect(panel.getByText(/wrong phase sequence 1.*342 µs displacement 0.*620 µs displacement 2/)).toBeInTheDocument();
    expect(panel.getByRole("link")).toHaveAttribute("href",base+"/"+id+"/artifacts/"+plot.name);
  }else{
    expect(panel.getByText(/0 frames had usable parity tones/)).toBeInTheDocument();
    expect(panel.queryByRole("link")).toBeNull();
  }
});

it("shows both fine and coarse counts even when no position passes",async()=>{
  const c={clock:1,origin:"strict",nominal_slots:150,strict_slots:85,candidate_slots:0,direct_records:0,
    fields:{},axes:{X:{baseline:12,common:15,weighted:19,finer_common:17,common_24_28:0,finer_24_28:2},
                    Y:{baseline:0,common:0,weighted:0,finer_common:0,common_24_28:0,finer_24_28:0}}};
  const recovery={status:"strict_clock",strict_clocks:1,additional_clocks:0,clocks:[c]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report:{...report,recovery}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("table",{name:"Fine motion for clock 1"}));
  expect(panel.getByRole("row",{name:"X 15 17 0 2"})).toBeInTheDocument();
  expect(panel.getByRole("row",{name:"Y 0 0 0 0"})).toBeInTheDocument();
});

it.each([0,28,36])("compares physical curvature with fine linear motion and its recorded forecast (%s)",async end=>{
  const c={clock:1,origin:"strict",nominal_slots:150,strict_slots:96,candidate_slots:0,direct_records:0,
    ...(end?{curved_forecast:{method:"finest-training-path-v1",output:"hard_sign",bit_indices_lsb0:Array.from({length:end-19},(_,i)=>20+i)}}:{}),
    fields:{},axes:{Y:{baseline:9,common:12,weighted:15,finer_common:14,common_24_28:0,finer_24_28:1,
                      curved_common:16,curved_24_28:2,finer_20_23:0,curved_20_23:1,
                      curved_both:12,both_24_28:1,both_20_23:0}}};
  const recovery={status:"strict_clock",strict_clocks:1,additional_clocks:0,clocks:[c]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report:{...report,recovery}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("table",{name:"Orbital curvature for clock 1"}));
  expect(panel.getByRole("row",{name:"Y Earth-fixed curvature 16 2 1"})).toBeInTheDocument();
  expect(panel.getByRole("row",{name:"Y Fine linear 14 1 0"})).toBeInTheDocument();
  expect(panel.getByRole("row",{name:"Y Curvature, supported by both readouts 12 1 0"})).toBeInTheDocument();
  const forecast = screen.queryByText(/Curved X and Y bits .* are hard decisions/);
  if (end) expect(forecast).toHaveTextContent(`Curved X and Y bits 20–${end}`);
  else expect(forecast).toBeNull();
});

it.each(["strict_frame_offsets","nominal_only"])("projects every directory length using %s and exposes nominal field frequencies on request",async basis=>{
  const nominal=basis==="nominal_only";
  const tone=(min_visible:number,max_visible:number,first_if_hz:number,last_if_hz:number)=>
    ({min_visible,max_visible:nominal?min_visible:max_visible,first_if_hz,last_if_hz});
  const rows=[20,24,32,36,40,48,52,60].map(n=>({directory_bytes:n,fields:{
    id:tone(n===24?16:0,n===24?16:0,1311000000,1314515625),
    x:tone(n===24?64:0,n===24?64:0,1322117187.5,1336882812.5),
    y:tone(n===24?64:0,n===24?64:0,1337117187.5,1351882812.5),
    z:tone(n===24?10:0,n===24?12:0,1352117187.5,1366882812.5)}}));
  const layout_tuning={basis,channel:2,strict_frames:nominal?0:71,received_offset_hz:nominal?null:[-302123,-71352],rows};
  const clocks=nominal?[]:[{clock:1,origin:"strict",nominal_slots:150,strict_slots:71,candidate_slots:0,direct_records:0,axes:{},fields:{}}];
  const recovery={clocks,status:nominal?"no_clock":"strict_clock",strict_clocks:clocks.length,additional_clocks:0,layout_tuning};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report:{...report,recovery}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Frame and bit recovery"}));
  const summary=panel.getByText(`Carrier coverage by directory length · ${nominal?"nominal only":"measured offsets"}`);
  expect(summary.parentElement).not.toHaveAttribute("open");
  fireEvent.click(summary);
  expect(panel.getByText(nominal?/Nominal 0 Hz offset.*no strict frame offset measurement/
    :/71 strict frames · received carrier offset -302.123 to -71.352 kHz/)).toBeInTheDocument();
  const grid=within(panel.getByRole("table",{name:"Guarded carrier counts by directory length"}));
  expect(grid.getAllByRole("row")).toHaveLength(9);
  expect(grid.getByRole("row",{name:`24 bytes 16 64 64 ${nominal?"10":"10–12"}`})).toBeInTheDocument();
  expect(grid.getByRole("row",{name:"60 bytes 0 0 0 0"})).toBeInTheDocument();
  expect(grid.queryByText("1311.000000 to 1314.515625")).not.toBeInTheDocument();
  fireEvent.click(panel.getByRole("checkbox",{name:/Show nominal first and last carrier IF/}));
  expect(within(grid.getAllByRole("row")[2]).getByText("1311.000000 to 1314.515625")).toBeInTheDocument();
});

it("reports candidate lengths, inconclusive rows and all wrong placements independently for clock and direct-start evidence",async()=>{
  const evidence={artifact:"clock-02-layout-evidence.json",rows:150,measured_rows:72,matched_control_rows:62,
    marker_candidate_rows:4,candidate_lengths:{"32":3,"24":1},
    status_counts:{no_marker_support:60,ambiguous:6,marker_candidate:4,control_collision:2,not_measured:78},
    control_confirmed_rows:{following_symbol:1,minus2:2,plus2:3,inverted:4,displaced_342us:5,displaced_620us:0}};
  const direct={...evidence,artifact:"direct-layout-evidence.json",rows:2,measured_rows:2,matched_control_rows:0,
    marker_candidate_rows:0,candidate_lengths:{},status_counts:{insufficient_controls:2},control_confirmed_rows:{}};
  const recovery={status:"strict_clock",strict_clocks:1,additional_clocks:0,direct_layout_evidence:direct,
    clocks:[{clock:2,origin:"strict",nominal_slots:150,strict_slots:70,candidate_slots:2,direct_records:0,axes:{},fields:{},layout_evidence:evidence}]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report:{...report,recovery}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Frame and bit recovery"}));
  fireEvent.click(panel.getByText("Clock 2 directory layouts · 4 candidate rows / 72 measured"));
  fireEvent.click(panel.getByText("Direct starts directory layouts · 0 candidate rows / 2 measured"));
  expect(panel.getByText(/150 rows examined · 72 measured · 62 with matched controls/)).toBeInTheDocument();
  expect(panel.getByText(/24 bytes \(1\) · 32 bytes \(3\)/)).toBeInTheDocument();
  const outcomes=within(panel.getByRole("table",{name:"Clock 2 layout outcomes"}));
  expect(outcomes.getByRole("row",{name:"ambiguous 6"})).toBeInTheDocument();
  expect(outcomes.getByRole("row",{name:"no marker support 60"})).toBeInTheDocument();
  expect(outcomes.getByRole("row",{name:"not measured 78"})).toBeInTheDocument();
  const controls=within(panel.getByRole("table",{name:"Clock 2 layout controls"}));
  for (const label of ["Following symbol 1","−2 resource positions 2","+2 resource positions 3","Inverted polarity 4","342 µs displacement 5","620 µs displacement 0"])
    expect(controls.getByRole("row",{name:label})).toBeInTheDocument();
  const directControls=within(panel.getByRole("table",{name:"Direct starts layout controls"}));
  expect(directControls.getByRole("row",{name:"620 µs displacement Unavailable"})).toBeInTheDocument();
  expect(panel.getByRole("link",{name:"Clock 2 layout evidence by row"})).toHaveAttribute("href",base+"/"+id+"/artifacts/"+evidence.artifact);
  expect(panel.getByRole("link",{name:"Direct starts layout evidence by row"})).toHaveAttribute("href",base+"/"+id+"/artifacts/"+direct.artifact);
  expect(screen.getByText("Confirmed spacecraft ID").nextElementSibling).toHaveTextContent("31334");
});

it("exposes isolated direct-start layout outcomes when a scan has no periodic clock",async()=>{
  const artifact="direct-layout-evidence.json";
  const recovery={clocks:[],status:"no_clock",strict_clocks:0,additional_clocks:0,direct_layout_evidence:{
    artifact,rows:1,measured_rows:0,matched_control_rows:0,marker_candidate_rows:0,
    candidate_lengths:{},control_confirmed_rows:{},status_counts:{not_measured:1}}};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report:{...report,recovery}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Frame and bit recovery"}));
  expect(panel.getByText("No periodic clock qualified for field analysis.")).toBeInTheDocument();
  fireEvent.click(panel.getByText("Direct starts directory layouts · 0 candidate rows / 0 measured"));
  expect(panel.getByRole("link",{name:"Direct starts layout evidence by row"})).toHaveAttribute("href",base+"/"+id+"/artifacts/"+artifact);
  expect(panel.getByRole("row",{name:"not measured 1"})).toBeInTheDocument();
});

const id="20261129T180103Z-02", older="20261129T180103Z-01", base="/api/v1/minute-bursts";

it("shows inferred X/Y prefixes alongside unchanged direct counts and links their per-frame masks",async()=>{
  const name="clock-02-recovery.json";
  const c={clock:2,origin:"strict",nominal_slots:150,strict_slots:72,candidate_slots:0,direct_records:0,
    axes:{},fields:{x:{in_band:4608,measured:4596,matched_control_measured:4596}},
    stable_prefix:{method:"random-held-speed-prefix-v1",status:"assessed",frames:70,
      axes:{X:{frames_with_prefix:66,inferred_bit_frames:217,raw_disagreements:19},
        Y:{frames_with_prefix:61,inferred_bit_frames:143,raw_disagreements:11}}}};
  const recovery={status:"strict_clock",strict_clocks:1,additional_clocks:0,clocks:[c]};
  const artifacts=[...report.artifacts,{name,label:"Clock 2 recovery",kind:"json"}];
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report:{...report,recovery,artifacts}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Model-inferred position prefixes for clock 2"}));
  expect(panel.getByText(/24-byte directory.*bound on spacecraft speed.*70 frames assessed/)).toBeInTheDocument();
  const table=within(panel.getByRole("table",{name:"Inferred position bits for clock 2"}));
  expect(table.getByRole("row",{name:"X 66 217 19"})).toBeInTheDocument();
  expect(table.getByRole("row",{name:"Y 61 143 11"})).toBeInTheDocument();
  expect(panel.getByRole("link")).toHaveAttribute("href",`${base}/${id}/artifacts/${name}`);
  expect(screen.getByText(/0 marker-gated records/)).toBeInTheDocument();
  expect(within(screen.getByRole("table",{name:"Raw tone observations for clock 2"})).getByRole("row",{name:/X 4,608 4,596 4,596/})).toBeInTheDocument();
});

it.each([
  ["needs_independent_id",0,"Prefix inference needs an independent spacecraft ID for this clock. 0 frames assessed."],
  ["no_eligible_rows",0,"0 eligible frames. At least 8 are required for prefix inference. 0 frames assessed."],
  ["no_eligible_rows",1,"1 eligible frame. At least 8 are required for prefix inference. 0 frames assessed."],
  ["no_eligible_rows",7,"7 eligible frames. At least 8 are required for prefix inference. 0 frames assessed."],
] as const)("explains the prefix abstention %s with %i rows",async(status,frames,message)=>{
  const c={clock:2,origin:"strict",nominal_slots:150,strict_slots:12,candidate_slots:0,direct_records:0,
    axes:{},fields:{},stable_prefix:{method:"random-held-speed-prefix-v1",status,frames,axes:{}}};
  const recovery={status:"strict_clock",strict_clocks:1,additional_clocks:0,clocks:[c]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report:{...report,recovery,artifacts:[]}}})));
  render(<MinuteBursts/>);
  const panel=within(await screen.findByRole("region",{name:"Model-inferred position prefixes for clock 2"}));
  expect(panel.getByText(message)).toBeInTheDocument();
  const table=within(panel.getByRole("table",{name:"Inferred position bits for clock 2"}));
  expect(table.getByRole("row",{name:"X 0 0 0"})).toBeInTheDocument();
  expect(table.getByRole("row",{name:"Y 0 0 0"})).toBeInTheDocument();
  expect(panel.queryByRole("link")).toBeNull();
});

it("distinguishes a reported zero from an unreported axis on an assessed clock",async()=>{
  const stable_prefix={method:"random-held-speed-prefix-v1",status:"assessed",frames:8,
    axes:{X:{frames_with_prefix:0,inferred_bit_frames:0,raw_disagreements:0}}};
  const recovery={status:"strict_clock",strict_clocks:1,additional_clocks:0,clocks:[{
    clock:1,origin:"strict",nominal_slots:150,strict_slots:16,candidate_slots:0,direct_records:0,
    axes:{},fields:{},stable_prefix}]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report:{...report,recovery,artifacts:[]}}})));
  render(<MinuteBursts/>);
  const table=within(await screen.findByRole("table",{name:"Inferred position bits for clock 1"}));
  expect(table.getByRole("row",{name:"X 0 0 0"})).toBeInTheDocument();
  expect(table.getByRole("row",{name:"Y Unavailable Unavailable Unavailable"})).toBeInTheDocument();
});

it("renders an assisted ID with the peer and both halves even for a historical report",async()=>{
  const donor={burst:older,clock:1,low16:33533,manifest_sha256:"f".repeat(64)};
  const donor_context={status:"confirmed_donor_guided",reason:"target_replicates",target_clock:1,
    channel:2,guided_id:33533,donors:[donor],decisions:[{donor_burst:older,donor_clock:1,word:33533,
      status:"confirmed_donor_guided",reason:"target_replicates",rf_status:"supported",orbit_match:true,
      placements:[{placement:"target",matching_bits:[16,16],weakest_bit_margin:0.032,passed:true}]}]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report,donor_context}})));
  render(<MinuteBursts/>);
  const region=within(await screen.findByRole("region",{name:"Same-channel spacecraft ID"}));
  expect(region.getByText(/ID confirmed with a neighboring capture · 33533/)).toBeInTheDocument();
  expect(region.getByRole("link")).toHaveAttribute("href",`?view=minute-bursts&burst=${older}`);
  fireEvent.click(region.getByText(/Evidence for ID 33533/));
  expect(region.getByRole("row",{name:"Target symbol 16 16 0.032"})).toBeInTheDocument();
  expect(screen.queryByRole("region",{name:/Repeated ID candidate/})).not.toBeInTheDocument();
});

const repeatedWindow={burst:id,clock:2,half_counts:[12,10],weakest_margin:0.032,
  placement_words:{target:32987,following_symbol:null,displaced_342us:0,displaced_620us:null},
  manifest_sha256:"a".repeat(64)};
const repeatedPair={word:32987,channel:4,status:"orbit_corroborated_pair",reason:"same_visible_orbit",
  local:repeatedWindow,peer:{...repeatedWindow,burst:older,clock:1,half_counts:[8,9],weakest_margin:0.0152,
    placement_words:{target:32987,following_symbol:37111,displaced_342us:null,displaced_620us:null},
    manifest_sha256:"b".repeat(64)},control_veto:false,orbit_match:true,norad:99991,third_window_ids:[]};
const emptyDonor={status:"unavailable",reason:"no_donors",target_clock:2,channel:4,guided_id:null,donors:[],decisions:[]};

it("shows two independent RF windows and causal corroboration without promoting the pair to the standalone ID table",async()=>{
  const target={...row,confirmed_ids:[]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[target]} : {...target,recording,report,donor_context:{...emptyDonor,repeated_pairs:[repeatedPair]}}})));
  render(<MinuteBursts/>);
  const pair=within(await screen.findByRole("region",{name:/Repeated ID candidate 32987/}));
  expect(pair.getByRole("heading",{name:"Repeated ID candidate · 32987"})).toBeInTheDocument();
  expect(pair.getByText(/causal orbit corroborates/)).toBeInTheDocument();
  expect(pair.getByText(/NORAD 99991/)).toBeInTheDocument();
  expect(screen.queryByRole("region",{name:"Same-channel spacecraft ID"})).not.toBeInTheDocument();
  expect(screen.getByText("Confirmed spacecraft ID").nextElementSibling).toHaveTextContent("None");
  fireEvent.click(pair.getByText("Compare the two windows and their controls"));
  const evidence=within(pair.getByRole("table",{name:"Repeated candidate evidence by window"}));
  expect(evidence.getByRole("row",{name:"Frames in random half A 12 8"})).toBeInTheDocument();
  expect(evidence.getByRole("row",{name:"Frames in random half B 10 9"})).toBeInTheDocument();
  expect(evidence.getByRole("row",{name:"Weakest target margin across both halves 0.0320 0.0152"})).toBeInTheDocument();
  expect(evidence.getByRole("row",{name:"Target symbol 32987 32987"})).toBeInTheDocument();
  expect(evidence.getByRole("row",{name:"Following symbol — 37111"})).toBeInTheDocument();
  expect(evidence.getByRole("row",{name:"342 µs displacement 0 —"})).toBeInTheDocument();
  expect(evidence.getByRole("row",{name:"620 µs displacement — —"})).toBeInTheDocument();
  expect(evidence.getByRole("link",{name:`Peer ${older} · clock 1`})).toHaveAttribute("href",`?view=minute-bursts&burst=${older}`);
});

it.each([
  ["rf_only_pair","The candidate has RF support only."],["control_veto","The control vetoed this pair."],
  ["orbit_conflict","The causal orbit check reported an ambiguous or inconsistent match."],
  ["cohort_conflict","That window may contain another spacecraft."],
])("keeps the %s repeated-pair decision separate when gated donor evidence also exists",async(status,label)=>{
  const thirdWord=status==="cohort_conflict"?33301:32987;
  const pair={...repeatedPair,status,orbit_match:status==="cohort_conflict"?true:status==="orbit_conflict"?false:null,
    norad:status==="cohort_conflict"?99991:null,control_veto:status==="control_veto",third_window_ids:[thirdWord],
    peer:status==="control_veto"?{...repeatedPair.peer,placement_words:{...repeatedPair.peer.placement_words,following_symbol:32987}}:repeatedPair.peer};
  const donors=[{burst:"20261129T180103Z-03",clock:1,low16:thirdWord,manifest_sha256:"e".repeat(64)}];
  const context={...emptyDonor,status:"failed",donors,repeated_pairs:[pair]};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>url.includes("?")
    ? {items:[row]} : {...row,recording,report,donor_context:context}})));
  render(<MinuteBursts/>);
  const region=within(await screen.findByRole("region",{name:/Repeated ID candidate 32987/}));
  expect(region.getByText(label,{exact:false})).toBeInTheDocument();
  if (status==="cohort_conflict") {
    expect(region.getByText(/third window · 33301/)).toBeInTheDocument();
    fireEvent.click(region.getByText("Compare the two windows and their controls"));
    expect(region.getByText(/orbit matched in both windows · NORAD 99991/)).toBeInTheDocument();
  } else expect(region.queryByText(/NORAD/)).not.toBeInTheDocument();
  expect(within(screen.getByRole("region",{name:"Same-channel spacecraft ID"}))
    .getByRole("link",{name:new RegExp(`ID ${thirdWord}`)})).toBeInTheDocument();
});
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
