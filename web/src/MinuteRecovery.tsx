import {useState} from "react";
import {JointIdAbstention,JointIdClock,LayoutIdClock,type JointAttempt,type JointId,type LayoutId} from "./MinuteLayoutId";
import {AllocationHeaderResult, type AllocationHeader, type HeaderFragments} from "./MinuteAllocationHeader";

type Comparison = {baseline: number; common: number; weighted: number; finer_common?:number; common_24_28?:number; finer_24_28?:number; curved_common?:number; curved_24_28?:number; finer_20_23?:number; curved_20_23?:number; curved_both?:number; both_24_28?:number; both_20_23?:number};
const tuningFields = ["id","x","y","z"] as const;
type FieldTuning = {first_if_hz:number; last_if_hz:number; min_visible:number; max_visible:number};
type LayoutTuning = {
  basis:"strict_frame_offsets"|"nominal_only"; strict_frames:number;
  received_offset_hz:[number,number]|null; channel:number;
  rows:{directory_bytes:number;fields:Record<typeof tuningFields[number],FieldTuning>}[];
};
type LayoutEvidence = {
  artifact:string; rows:number; measured_rows:number; matched_control_rows:number; marker_candidate_rows:number;
  candidate_lengths:Record<string,number>; status_counts:Record<string,number|null>;
  control_confirmed_rows:Record<string,number|null>;
};
type PrefixAxis = {frames_with_prefix:number; inferred_bit_frames:number; raw_disagreements:number};
type ParityModulation = {
  tested:number;
  positive:{target:number;wrong_pn:number;displaced_342us:number;displaced_620us:number};
  plot?:string;
};
type ShoulderZ = {
  frames:number; measurements:number; bit_indices_lsb0:number[]; artifact:string; plot?:string;
  target_exceeds_controls:boolean;
  matching_groups:number; tested_groups:number;
  sss_matches_tested:Record<"target"|"displaced_342us"|"displaced_620us",[number,number]>;
};
type LayoutGrammar = {
  tested:number; fixed_24:number; alternates:number; vetoed:number; abstained:number; structural_only:number; field_comparisons:number;
  lengths:Record<string,number>; controls:Record<string,number>;
  signature_comparison:Record<string,number>|null; artifact:string; plot?:string;
  changing_x?:{frames:number;plot:string;cross_frame_comparison:Record<string,number>;counts:Record<string,{
    tested:number;fixed_24:number;proposed_32:number;wrong_epoch_tested:number;proper_epoch_matches:number;wrong_epoch_expected_matches:number
  }>};
};
type LayoutSignature = {
  tested:number; nominees:number; emitted:number; vetoed:number; matched_both_parities?:number;
  controls:Record<string,number>; lengths:Record<string,number>; artifact:string; plot?:string;
  motion_check?:{frames:number; plot?:string; geometry?:{all_folds_feasible:boolean;status_counts:Record<string,number>}; counts:Record<"x"|"y",Record<string,{
    tested:number; fixed_24:number; proposed:number; additional_tested:number; additional_agree:number;
  }>>};
};
type StablePrefix = {
  method:"random-held-speed-prefix-v1";
  status:"assessed"|"no_eligible_rows"|"needs_independent_id";
  frames:number;
  axes:Partial<Record<"X"|"Y",PrefixAxis>>;
};
type Clock = {
  allocation_header?:AllocationHeader;
  header_fragments?:HeaderFragments;
  clock: number; origin: string; nominal_slots: number; strict_slots: number; candidate_slots: number;
  direct_records: number; axes: Partial<Record<"X" | "Y",Comparison>>;
  fields: Record<string,{in_band:number; measured:number; matched_control_measured?:number}>;
  constant_bits?: {id?:number; z?:number}; conflicting_ids?:boolean;
  pooled_id?: number | null; wider_strict_additions?: number;
  layout_id?:LayoutId;
  joint_id?:JointId;
  joint_id_attempt?:JointAttempt;
  geometry?: {all_folds_feasible:boolean; corrected_folds:number; ambiguous_folds:number; rescued_velocity_folds:number} | null;
  curved_forecast?:{method:string;output:string;bit_indices_lsb0:number[]};
  layout_evidence?:LayoutEvidence|null;
  stable_prefix?:StablePrefix|null;
  position_bit_sources?:{plot?:string;axes:Partial<Record<"X"|"Y",{frames:number;curved_rf:number;prefix_only:number;conflicts:number;consistent:number}>>};
  parity_modulation?:ParityModulation|null;
  shoulder_z?:ShoulderZ;
  layout_grammar?:LayoutGrammar;
  layout_signature?:LayoutSignature;
};
export type RecoverySummary = {status:string; strict_clocks:number; additional_clocks:number; supported_unassigned_seeds?:number; supported_seeds_outside_expanded_tracks?:number; clocks:Clock[]; direct_layout_evidence?:LayoutEvidence|null; layout_tuning?:LayoutTuning|null};

const layoutControls:Record<string,string> = {
  following_symbol:"Following symbol",minus2:"−2 resource positions",plus2:"+2 resource positions",
  inverted:"Inverted polarity",displaced_342us:"342 µs displacement",displaced_620us:"620 µs displacement",
};

function TuningCoverage({tuning:t}:{tuning:LayoutTuning}) {
  const [showIf,setShowIf]=useState(false);
  const nominal=t.basis==="nominal_only";
  return <details><summary>Carrier coverage by directory length · {nominal?"nominal only":"measured offsets"}</summary>
    <p>Channel {t.channel} · {nominal
      ? "Nominal 0 Hz offset. This scan had no strict frame offset measurement."
      : <>{t.strict_frames.toLocaleString()} strict frames{t.received_offset_hz &&
        ` · received carrier offset ${(t.received_offset_hz[0]/1000).toFixed(3)} to ${(t.received_offset_hz[1]/1000).toFixed(3)} kHz`}.</>}
      {" "}Cells count field carriers inside the guarded passband. Ranges give the minimum and maximum across the offsets used.</p>
    <label><input type="checkbox" checked={showIf} onChange={e=>setShowIf(e.target.checked)}/> Show nominal first and last carrier IF (MHz)</label>
    <table aria-label="Guarded carrier counts by directory length">
      <thead><tr><th scope="col">Directory</th><th scope="col">ID of 16</th>
        <th scope="col">X of 64</th><th scope="col">Y of 64</th><th scope="col">Z of 64</th></tr></thead>
      <tbody>{t.rows.map(row=><tr key={row.directory_bytes}><th scope="row">{row.directory_bytes} bytes</th>
        {tuningFields.map(f=>{
          const v=row.fields[f];
          return <td key={f}>{v.min_visible===v.max_visible?v.min_visible:`${v.min_visible}–${v.max_visible}`}
            {showIf && <><br/><small>{(v.first_if_hz/1e6).toFixed(6)} to {(v.last_if_hz/1e6).toFixed(6)}</small></>}</td>;
        })}</tr>)}</tbody>
    </table>
  </details>;
}

function LayoutResults({evidence:e,scope,artifactBase}:{evidence:LayoutEvidence;scope:string;artifactBase:string}) {
  const lengths=Object.entries(e.candidate_lengths).sort(([a],[b])=>Number(a)-Number(b));
  return <details><summary>{scope} directory layouts · {e.marker_candidate_rows} candidate rows / {e.measured_rows} measured</summary>
    <p>{e.rows} rows examined · {e.measured_rows} measured · {e.matched_control_rows} with matched controls.
      Marker agreement identifies a possible directory length. A verified codeword requires independent checks.</p>
    <p><strong>Candidate directory lengths</strong> · {lengths.length
      ? lengths.map(([bytes,count])=>`${bytes} bytes (${count})`).join(" · ") : "None"}</p>
    <table aria-label={`${scope} layout outcomes`}>
      <thead><tr><th>Row classification</th><th>Rows</th></tr></thead>
      <tbody>{!Object.keys(e.status_counts).length && <tr><td colSpan={2}>No classified rows</td></tr>}
        {Object.entries(e.status_counts).map(([status,count])=><tr key={status}><th scope="row">{status.replaceAll("_"," ")}</th>
        <td>{count?.toLocaleString() ?? "Unavailable"}</td></tr>)}</tbody>
    </table>
    <table aria-label={`${scope} layout controls`}>
      <thead><tr><th>Control placement</th><th>Rows passing marker check</th></tr></thead>
      <tbody>{Object.entries(layoutControls).map(([name,label])=><tr key={name}><th scope="row">{label}</th>
        <td>{e.control_confirmed_rows[name]?.toLocaleString() ?? "Unavailable"}</td></tr>)}</tbody>
    </table>
    {e.artifact && <p><a href={`${artifactBase}/${encodeURIComponent(e.artifact)}`}>{scope} layout evidence by row</a></p>}
  </details>;
}

function PrefixResults({prefix,clock,artifactBase,artifacts}:{
  prefix:StablePrefix;clock:number;artifactBase:string;artifacts:{name:string}[];
}) {
  const name=`clock-${String(clock).padStart(2,"0")}-recovery.json`;
  const artifact=artifacts.find(a=>a.name===name);
  const assessed=prefix.status==="assessed";
  return <section aria-label={`Model-inferred position prefixes for clock ${clock}`}>
    <h4>Model-inferred position prefixes</h4>
    {assessed && <p>Leading X and Y bits inferred from other randomly assigned frames, assuming a 24-byte directory
      and a bound on spacecraft speed. {prefix.frames.toLocaleString()} frames assessed.</p>}
    {prefix.status==="needs_independent_id" &&
      <p>Prefix inference needs an independent spacecraft ID for this clock. 0 frames assessed.</p>}
    {prefix.status==="no_eligible_rows" &&
      <p>{prefix.frames.toLocaleString()} eligible {prefix.frames===1?"frame":"frames"}. At least 8 are required for prefix inference. 0 frames assessed.</p>}
    <table aria-label={`Inferred position bits for clock ${clock}`}>
      <thead><tr><th scope="col">Axis</th><th scope="col">Frames with a prefix</th>
        <th scope="col">Inferred bit observations</th><th scope="col">Disagreements with raw signs</th></tr></thead>
      <tbody>{(["X","Y"] as const).map(axis=>{
        const result=prefix.axes[axis];
        const missing=assessed ? "Unavailable" : "0";
        return <tr key={axis}><th scope="row">{axis}</th><td>{result?.frames_with_prefix.toLocaleString() ?? missing}</td>
          <td>{result?.inferred_bit_frames.toLocaleString() ?? missing}</td><td>{result?.raw_disagreements.toLocaleString() ?? missing}</td></tr>;
      })}</tbody>
    </table>
    {assessed && <small>Each inferred bit observation is one bit in one frame. A disagreement means the raw tone favored the opposite value.</small>}
    {artifact && <p><a href={`${artifactBase}/${encodeURIComponent(artifact.name)}`}>Clock {clock} per-frame prefix evidence and masks</a></p>}
  </section>;
}

export function MinuteRecovery({recovery,actualIf,artifactBase,artifacts}:{recovery:RecoverySummary;actualIf?:number;artifactBase:string;artifacts:{name:string}[]}) {
  return <section aria-label="Frame and bit recovery">
    <h3>Frame and bit recovery{actualIf != null && ` · ${(actualIf/1e6).toFixed(6)} MHz IF`}</h3>
    {Boolean(recovery.supported_unassigned_seeds) && <p>{recovery.supported_unassigned_seeds} individually detected starts outside the original strict assignments
      {recovery.supported_seeds_outside_expanded_tracks!=null && ` · ${recovery.supported_seeds_outside_expanded_tracks} outside all expanded tracks`}</p>}
    {!recovery.clocks.length && <p>No periodic clock qualified for field analysis.</p>}
    {recovery.layout_tuning && <TuningCoverage tuning={recovery.layout_tuning}/>}
    {recovery.direct_layout_evidence && <LayoutResults evidence={recovery.direct_layout_evidence} scope="Direct starts" artifactBase={artifactBase}/>}
    {recovery.clocks.length>0 && <p>The ID and coordinate tone map assumes a 24-byte directory.
      A different directory length moves the fields to different carriers.</p>}
    {recovery.clocks.map(c=><div key={c.clock}>
      <p><b>Clock {c.clock}</b> · {c.origin==="timing_only" ? "Provisional timing" :
        c.origin==="folded" ? "Folded clock with payload corroboration" : "Strict preamble clock"}
        {c.pooled_id!=null && ` · pooled ID ${c.pooled_id}`}
        {c.conflicting_ids && " · conflicting ID reads"}</p>
      <p>{c.strict_slots} strict starts · {c.candidate_slots} additional candidates · {c.nominal_slots} opportunities
        {" · "}{c.direct_records} marker-gated records</p>
      {c.layout_id && <LayoutIdClock value={c.layout_id} number={c.clock}
        conflict={Boolean(c.conflicting_ids || (c.layout_id.word!=null && c.pooled_id!=null && c.layout_id.word!==c.pooled_id))}
        artifactBase={artifactBase} artifacts={artifacts}/>}
      {c.joint_id && c.layout_id && c.layout_id.consistent_bits<16 && !c.layout_id.control_veto &&
        <JointIdClock value={c.joint_id} number={c.clock} conflict={Boolean(c.conflicting_ids || (c.pooled_id!=null && c.pooled_id!==c.joint_id.word))}
          artifactBase={artifactBase} artifacts={artifacts}/>}
      {!c.joint_id && c.joint_id_attempt && <JointIdAbstention value={c.joint_id_attempt}/>}
      {c.position_bit_sources && <section aria-label={`Position bit sources for clock ${c.clock}`}>
        <h4>Position bit sources</h4>
        <p>Each count is one bit in one frame. A prefix-only bit is inferred from other frames of the same identified clock. Conflicting values are withheld from the combined count.</p>
        <table><thead><tr><th scope="col">Axis</th><th scope="col">Frames</th><th scope="col">Motion + both RF readouts</th><th scope="col">Prefix only</th><th scope="col">Conflicts</th><th scope="col">Combined</th></tr></thead>
          <tbody>{(["X","Y"] as const).map(a=>{const v=c.position_bit_sources?.axes[a];return v && <tr key={a}><th scope="row">{a}</th>
            {[v.frames,v.curved_rf,v.prefix_only,v.conflicts,v.consistent].map((count,i)=><td key={i}>{count.toLocaleString()}</td>)}</tr>;})}</tbody></table>
        {c.position_bit_sources.plot && artifacts.some(a=>a.name===c.position_bit_sources?.plot) &&
          <p><a href={`${artifactBase}/${encodeURIComponent(c.position_bit_sources.plot)}`}>Clock {c.clock} bit sources by frame</a></p>}
      </section>}
      {c.shoulder_z && <section aria-label={`Z shoulder measurements for clock ${c.clock}`}>
        <h4>Z tones at the edge of the receive band</h4>
        <p>{c.shoulder_z.measurements.toLocaleString()} additional RF measurements across {c.shoulder_z.frames} strict frames, assuming a 24-byte directory.
          {" "}Bit indices {c.shoulder_z.bit_indices_lsb0.join(", ")}. The transmitted Z coordinate remains unverified.</p>
        <p>Known preamble signs matched · target {c.shoulder_z.sss_matches_tested.target.join("/")}
          {" · "}342 µs displacement {c.shoulder_z.sss_matches_tested.displaced_342us.join("/")}
          {" · "}620 µs displacement {c.shoulder_z.sss_matches_tested.displaced_620us.join("/")}.
          {" "}{c.shoulder_z.tested_groups > 0
            ? `Target agreement exceeded 50% and both controls in ${c.shoulder_z.matching_groups} of ${c.shoulder_z.tested_groups} random frame groups.`
            : "At least eight measured frames are needed for the four-group comparison."}</p>
        {artifacts.some(a=>a.name===c.shoulder_z?.artifact) && <p><a href={`${artifactBase}/${encodeURIComponent(c.shoulder_z.artifact)}`}>Clock {c.clock} shoulder tones, offsets and controls</a></p>}
        {c.shoulder_z.plot && artifacts.some(a=>a.name===c.shoulder_z?.plot) && <p><a href={`${artifactBase}/${encodeURIComponent(c.shoulder_z.plot)}`}>Clock {c.clock} Z shoulder heatmap</a></p>}
      </section>}
      {c.layout_grammar && <section aria-label={`Single-frame directory check for clock ${c.clock}`}>
        <h4>Single-frame directory check</h4>
        <p>{c.layout_grammar.tested} strict frames tested from their own marker, directory and exponent signs.
          {" "}{c.layout_grammar.fixed_24} favored 24 bytes, {c.layout_grammar.alternates} favored another length,
          {" "}{c.layout_grammar.vetoed} were withheld by a control and {c.layout_grammar.abstained} fell below the evidence thresholds.</p>
        {c.layout_grammar.alternates>0 && <p>Alternate directory lengths · {Object.entries(c.layout_grammar.lengths).filter(([k])=>k!=="24").map(([k,n])=>`${k} bytes (${n})`).join(" · ")}.
          {" "}{c.layout_grammar.field_comparisons} rows have field comparisons and {c.layout_grammar.structural_only} have structural evidence only.
          {" "}Even-indexed carriers were reserved from selection. Rooftop checks cover ID and coarse X at 32 bytes, and ID at 36 or 40 bytes. Other field signs assume the selected length.</p>}
        {c.layout_grammar.signature_comparison && <p>Cross-frame comparison · {c.layout_grammar.signature_comparison.same_alternate||0} same alternate,
          {" "}{c.layout_grammar.signature_comparison.different_alternates||0} different alternates,
          {" "}{c.layout_grammar.signature_comparison.grammar_fixed24_signature_alternate||0} favored 24 where the cross-frame test chose an alternate,
          {" "}{c.layout_grammar.signature_comparison.grammar_only||0} single-frame only and {c.layout_grammar.signature_comparison.signature_only||0} cross-frame only.</p>}
        <details><summary>Single-frame control nominations</summary>
          <table aria-label={`Clock ${c.clock} single-frame controls`}><thead><tr><th>Placement</th><th>Frames</th></tr></thead>
            <tbody>{Object.entries(c.layout_grammar.controls).map(([name,count])=><tr key={name}><th scope="row">{layoutControls[name]||name}</th><td>{count}</td></tr>)}</tbody></table>
        </details>
        {c.layout_grammar.changing_x && <section aria-label={`Clock ${c.clock} changing X at 32 bytes`}>
          <h5>Changing X at 32 bytes</h5>
          <p>{c.layout_grammar.changing_x.frames} frames had a 32-byte grammar candidate and three agreeing held motion predictions on measurable X bits.
            {" "}Both RF readers use the same IQ. The grammar reserved the nine even X indices from 20 to 36.
            {" "}{c.layout_grammar.changing_x.cross_frame_comparison.grammar_only||0} frames were selected by the single-frame test alone.</p>
          <table><thead><tr><th>Placement</th><th>Tested signs</th><th>Both readers match at 24 bytes</th><th>Both match at 32 bytes</th>
            <th>Same epoch / comparable</th><th>Expected at other epochs</th></tr></thead>
            <tbody>{Object.entries(c.layout_grammar.changing_x.counts).map(([a,m])=><tr key={a}><th scope="row">{a==="target"?"Target":layoutControls[a]}</th>
              <td>{m.tested}</td><td>{m.fixed_24}</td><td>{m.proposed_32}</td><td>{m.proper_epoch_matches}/{m.wrong_epoch_tested}</td>
              <td>{m.wrong_epoch_tested?m.wrong_epoch_expected_matches.toFixed(1):"—"}</td></tr>)}</tbody></table>
          <p>Each agreement compares a measured sign with an RF-trained trajectory. Other epochs are distinct frames excluded from the same three fits.</p>
          {artifacts.some(a=>a.name===c.layout_grammar?.changing_x?.plot) && <p><a href={`${artifactBase}/${encodeURIComponent(c.layout_grammar.changing_x.plot)}`}>Clock {c.clock} changing X carriers at 24 and 32 bytes</a></p>}
        </section>}
        {artifacts.some(a=>a.name===c.layout_grammar?.artifact) && <p><a href={`${artifactBase}/${encodeURIComponent(c.layout_grammar.artifact)}`}>Clock {c.clock} single-frame decisions, margins and field signs</a></p>}
        {c.layout_grammar.plot && artifacts.some(a=>a.name===c.layout_grammar?.plot) && <p><a href={`${artifactBase}/${encodeURIComponent(c.layout_grammar.plot)}`}>Clock {c.clock} single-frame directory heatmap</a></p>}
      </section>}
      {c.layout_signature && <section aria-label={`Conditional directory placements for clock ${c.clock}`}>
        <h4>Conditional directory placements</h4>
        <p>{c.layout_signature.emitted} of {c.layout_signature.tested} strict frames favored an alternate directory length after six controls.
          {" "}{c.layout_signature.vetoed} of {c.layout_signature.nominees} target nominations also appeared on a control and were withheld.</p>
        {c.layout_signature.emitted > 0 && <p>{Object.entries(c.layout_signature.lengths).map(([bytes,count])=>`${bytes} bytes (${count})`).join(" · ")}.
          {" "}{c.layout_signature.matched_both_parities != null && `The other carrier parity independently favored the same length in ${c.layout_signature.matched_both_parities} frames. `}
          These carriers came from the same RF frame and were unused in the primary selection. Field signs assume the proposed length. Full words remain unverified.</p>}
        <details><summary>Wrong-placement nominations</summary>
          <table aria-label={`Clock ${c.clock} conditional placement controls`}><thead><tr><th>Placement</th><th>Frames</th></tr></thead>
            <tbody>{Object.entries(c.layout_signature.controls).map(([name,count])=><tr key={name}><th scope="row">{layoutControls[name]||name}</th><td>{count}</td></tr>)}</tbody></table>
        </details>
        {artifacts.some(a=>a.name===c.layout_signature?.artifact) && <p><a href={`${artifactBase}/${encodeURIComponent(c.layout_signature.artifact)}`}>Clock {c.clock} conditional and fixed-24 signs by frame</a></p>}
        {c.layout_signature.plot && artifacts.some(a=>a.name===c.layout_signature?.plot) && <p><a href={`${artifactBase}/${encodeURIComponent(c.layout_signature.plot)}`}>Clock {c.clock} conditional placement heatmap</a></p>}
        {c.layout_signature.motion_check && <section aria-label={`Clock ${c.clock} held motion check`}>
          <h5>X and Y checked against motion</h5>
          <p>Three motion fits excluded each tested frame. Counts show where both RF readouts agree with their unanimous prediction on bits 20–36.</p>
          {c.layout_signature.motion_check.geometry && <p>{c.layout_signature.motion_check.geometry.all_folds_feasible
            ? "All training folds passed the fleet orbit check."
            : c.layout_signature.motion_check.geometry.status_counts.envelope_unavailable
              ? "The fleet orbit check was unavailable for one or more training folds."
              : "At least one training fold failed the fleet orbit check. Treat agreement here as diagnostic."}</p>}
          <table><thead><tr><th>Axis</th><th>Fixed 24 bytes</th><th>Proposed length</th><th>Measurable only at proposed length</th></tr></thead>
            <tbody>{(["x","y"] as const).map(axis=>{const v=c.layout_signature!.motion_check!.counts[axis].target;
              return <tr key={axis}><th scope="row">{axis.toUpperCase()}</th><td>{v.fixed_24}/{v.tested}</td><td>{v.proposed}/{v.tested}</td><td>{v.additional_agree}/{v.additional_tested}</td></tr>;
            })}</tbody></table>
          <details><summary>Motion agreement at the three control placements</summary>
            <table aria-label={`Clock ${c.clock} motion controls`}><thead><tr><th>Axis</th><th>Placement</th><th>Fixed</th><th>Proposed</th></tr></thead>
              <tbody>{(["x","y"] as const).flatMap(axis=>Object.entries(c.layout_signature!.motion_check!.counts[axis])
                .filter(([name])=>name!=="target").map(([name,v])=><tr key={axis+name}><th scope="row">{axis.toUpperCase()}</th><td>{layoutControls[name]||name}</td><td>{v.fixed_24}/{v.tested}</td><td>{v.proposed}/{v.tested}</td></tr>))}</tbody>
            </table>
          </details>
          {c.layout_signature.motion_check.plot && artifacts.some(a=>a.name===c.layout_signature?.motion_check?.plot) && <p><a href={`${artifactBase}/${encodeURIComponent(c.layout_signature.motion_check.plot)}`}>Clock {c.clock} held motion heatmap, bits 63 to 0</a></p>}
        </section>}
      </section>}
      {c.allocation_header && <AllocationHeaderResult header={c.allocation_header} fragments={c.header_fragments} clock={c.clock} artifactBase={artifactBase} artifacts={artifacts}/>}
      {c.parity_modulation && <section aria-label={`Binary modulation for clock ${c.clock}`}>
        <h4>Binary modulation on OFDM symbol 3</h4>
        {c.parity_modulation.tested > 0 ? <>
          <p><b>{c.parity_modulation.positive.target} of {c.parity_modulation.tested} tested frames</b> favored
            binary phase on the expected parity tones. The record marker and coordinate bits are tested separately.</p>
          <p>Same frames at control placements · wrong phase sequence {c.parity_modulation.positive.wrong_pn}
            {" · "}342 µs displacement {c.parity_modulation.positive.displaced_342us}
            {" · "}620 µs displacement {c.parity_modulation.positive.displaced_620us}</p>
          {c.parity_modulation.plot && artifacts.some(a=>a.name===c.parity_modulation!.plot) &&
            <a href={`${artifactBase}/${encodeURIComponent(c.parity_modulation.plot)}`}>Clock {c.clock} modulation scores over time</a>}
        </> : <p>0 frames had usable parity tones at all three measurement times.</p>}
      </section>}
      {Boolean(c.wider_strict_additions) && <p>{c.wider_strict_additions} additional starts passed strict preamble thresholds in the wider search.</p>}
      {c.geometry && <p>Fleet geometry · {c.geometry.all_folds_feasible ? "all training folds feasible" : "velocity remains uncertain"}
        {" · "}{c.geometry.corrected_folds} exponent corrections · {c.geometry.ambiguous_folds} ambiguous folds</p>}
      {c.curved_forecast?.method==="finest-training-path-v1" && c.curved_forecast.output==="hard_sign" && c.curved_forecast.bit_indices_lsb0.length>0 &&
        <p>Curved X and Y bits {c.curved_forecast.bit_indices_lsb0[0]}–{c.curved_forecast.bit_indices_lsb0.at(-1)} are hard decisions from the finest trajectory fitted to the training frames.
          ±1 encodes the predicted sign. Support comes from agreement on held frames against matched controls. Each per-frame call also requires both RF readouts to agree.</p>}
      {Object.keys(c.axes).length>0 && <table aria-label={`Held-frame bit recovery for clock ${c.clock}`}>
        <thead><tr><th>Axis</th><th>FULLSAMP01</th><th>Joint fit, same held observations</th><th>Joint fit, weighted observations</th></tr></thead>
        <tbody>{(["X","Y"] as const).map(a=>c.axes[a] && <tr key={a}><th>{a}</th><td>{c.axes[a]!.baseline}</td>
          <td>{c.axes[a]!.common}</td><td>{c.axes[a]!.weighted}</td></tr>)}</tbody>
      </table>}
      {c.constant_bits && <p>Constant signs supported on random held frames · ID {c.constant_bits.id ?? 0} · Z {c.constant_bits.z ?? 0}</p>}
      {c.stable_prefix && <PrefixResults prefix={c.stable_prefix} clock={c.clock}
        artifactBase={artifactBase} artifacts={artifacts}/>}
      {Object.values(c.axes).some(a=>a?.curved_common!=null) ? <table aria-label={`Orbital curvature for clock ${c.clock}`}>
        <caption>Supported bit positions on the same held frames</caption>
        <thead><tr><th>Axis</th><th>Motion model</th><th>All 64</th><th>Bits 24–28</th><th>Bits 20–23</th></tr></thead>
        <tbody>{(["X","Y"] as const).map(axis=>{
          const a=c.axes[axis];
          if(a?.curved_common==null) return null;
          return [
            <tr key={axis+"-linear"}><th scope="row">{axis}</th><td>Fine linear</td><td>{a.finer_common}</td><td>{a.finer_24_28}</td><td>{a.finer_20_23}</td></tr>,
            <tr key={axis+"-curved"}><th scope="row">{axis}</th><td>Earth-fixed curvature</td><td>{a.curved_common}</td><td>{a.curved_24_28}</td><td>{a.curved_20_23}</td></tr>,
            a.curved_both!=null && <tr key={axis+"-both"}><th scope="row">{axis}</th><td>Curvature, supported by both readouts</td><td>{a.curved_both}</td><td>{a.both_24_28}</td><td>{a.both_20_23}</td></tr>,
          ];
        })}</tbody>
      </table> : Object.values(c.axes).some(a=>a?.finer_common!=null) && <table aria-label={`Fine motion for clock ${c.clock}`}>
        <caption>Fine motion on the same held frames · supported bit positions</caption>
        <thead><tr><th>Axis</th><th>Joint fit</th><th>Fine motion</th><th>Bits 24–28, joint fit</th><th>Bits 24–28, fine motion</th></tr></thead>
        <tbody>{(["X","Y"] as const).map(axis=>{
          const a=c.axes[axis];
          return a?.finer_common!=null && <tr key={axis}><th scope="row">{axis}</th><td>{a.common}</td>
            <td>{a.finer_common}</td><td>{a.common_24_28 ?? "Unavailable"}</td><td>{a.finer_24_28 ?? "Unavailable"}</td></tr>;
        })}</tbody>
      </table>}
      <table aria-label={`Raw tone observations for clock ${c.clock}`}>
        <thead><tr><th>Field</th><th>In band</th><th>Measured</th><th>With matched controls</th></tr></thead>
        <tbody>{Object.entries(c.fields).map(([k,v])=><tr key={k}><th>{k.toUpperCase()}</th>
          <td>{v.in_band.toLocaleString()}</td><td>{v.measured.toLocaleString()}</td>
          <td>{v.matched_control_measured?.toLocaleString() ?? "—"}</td></tr>)}</tbody>
      </table>
      <small>Each tone count is one bit position in one timed frame under the assumed layout.</small>
      {c.layout_evidence && <LayoutResults evidence={c.layout_evidence} scope={`Clock ${c.clock}`} artifactBase={artifactBase}/>}
    </div>)}
  </section>;
}
