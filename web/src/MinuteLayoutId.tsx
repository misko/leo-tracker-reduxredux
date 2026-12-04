type Controls=Record<"following_symbol"|"displaced_342us"|"displaced_620us",number|null>;
const labels:Record<keyof Controls,string>={following_symbol:"Following symbol",displaced_342us:"342 µs displacement",displaced_620us:"620 µs displacement"};
type Orbit={status:string;norad:number|null}|null;
export type LayoutId={method:string;frames:number;halves:number;tested_mask:string;ones:string;
  consistent_bits:number;word:number|null;control_veto:boolean;controls:Controls;orbit:Orbit;artifact:string;plot?:string};
export type JointId=LayoutId & {word:number;previous_mask:string;added_mask:string;min_added_margin:number};
const jointAbstentions = {
  incomplete_joint_word: "Some bit values differed between random frame halves.",
  previous_sign_conflict: "The fit disagreed with a sign already measured by the opposite-parity reader.",
  matched_control_word: "A wrong-placement control reproduced the proposed ID.",
  unsupported_direct_sign: "At least one sign lacked positive direct support in a random half.",
  added_sign_at_control: "At least one added sign failed to exceed its placement controls in every half.",
};
export type JointAttempt = {
  status: keyof typeof jointAbstentions | "qualified";
  joint_consistent_bits: number; required_added_bits: number; measured_added_bits?: number;
};

export function JointIdAbstention({value}:{value:JointAttempt}) {
  if (value.status === "qualified" || !(value.status in jointAbstentions)) return null;
  return <details><summary>Whole-word ID fit · candidate withheld</summary>
    <p>{jointAbstentions[value.status]} {value.joint_consistent_bits}/16 signs agreed across all six halves.
      {value.measured_added_bits!=null && ` Of the ${value.required_added_bits} missing signs, ${value.measured_added_bits} beat all placement controls in every half.`}</p>
  </details>;
}
type Endpoint={burst:string;clock:number;frames:number;half_sizes:number[];controls:Controls;artifact:string;method?:string};
export type LayoutIdPair={word:number;channel:number;status:"orbit_corroborated_pair"|"rf_only_pair"|"clock_conflict"|"cohort_conflict"|"orbit_conflict"|"control_veto";
  local:Endpoint;peer:Endpoint;orbit_match:boolean|null;norad:number|null;third_window_ids:number[]};
const outcomes:Record<LayoutIdPair["status"],string>={
  orbit_corroborated_pair:"Both pre-capture orbit checks identify the same visible spacecraft.",
  rf_only_pair:"The word repeated in both recordings. A paired causal orbit receipt is unavailable.",
  clock_conflict:"A gated clock identity conflicts or another clock could account for the word.",
  cohort_conflict:"A different gated ID in the third recording leaves the triplet association unresolved.",
  orbit_conflict:"The causal orbit checks disagree or report a non-unique visible match.",
  control_veto:"A wrong-placement control reproduced this word in at least one recording."
};

export function LayoutIdClock({value:v,number,conflict,artifactBase,artifacts}:{value:LayoutId;number:number;conflict:boolean;artifactBase:string;artifacts:{name:string}[]}) {
  return <section aria-label={`Clock ${number} pooled layout ID`}>
    <h4>Pooled ID across possible directory lengths</h4>
    <p>{v.consistent_bits}/16 consistent ID bits across {v.frames} frames.
      {" "}{v.word!=null ? <strong>Conditional RF candidate {v.word}.</strong> :
        v.control_veto ? "A control reproduced the target word, so the candidate was withheld." : "The partial signs do not identify a complete word."}
      {" "}Three random divisions each supplied two halves of the same recording. Opposite carrier parities supply the layout weights and ID evidence.</p>
    {conflict && <p>The gated clock identification conflicts with this conditional read.</p>}
    {v.orbit && <p>Causal orbit · {v.orbit.status==="unique_visible" && v.orbit.norad!=null ? `unique visible NORAD ${v.orbit.norad}` : v.orbit.status.replaceAll("_"," ")}.</p>}
    <details><summary>Measured ID masks and control words</summary>
      <p>Tested mask {v.tested_mask} · ones {v.ones}. MSB 15, LSB 0.</p>
      <ul>{(Object.keys(labels) as (keyof Controls)[]).map(k=><li key={k}>{labels[k]} · {v.controls[k]??"no full word"}</li>)}</ul>
    </details>
    {artifacts.some(a=>a.name===v.artifact)&&<p><a href={`${artifactBase}/${encodeURIComponent(v.artifact)}`}>Clock {number} pooled layout ID halves and carrier evidence</a></p>}
    {v.plot&&artifacts.some(a=>a.name===v.plot)&&<p><a href={`${artifactBase}/${encodeURIComponent(v.plot)}`}>Clock {number} pooled layout ID bit support</a></p>}
  </section>;
}

export function LayoutPair({pair:p}:{pair:LayoutIdPair}) {
  const ends=[p.local,p.peer];
  const supplemental=ends.some(e=>e.method==="full-word-layout-id-v1");
  const title=supplemental?"Repeated ID with supplemental whole-word evidence":"Repeated pooled layout ID";
  return <section aria-label={`${title} ${p.word} with ${p.peer.burst}`}>
    <h3>{title} · {p.word}</h3>
    <p>Channel {p.channel} · two separately verified recordings with disjoint IQ. <strong>{outcomes[p.status]}</strong>
      {p.orbit_match===true && p.norad!=null && (p.status==="orbit_corroborated_pair" ? ` NORAD ${p.norad}.` : ` Orbit checks alone agree on NORAD ${p.norad}.`)}</p>
    {p.status==="cohort_conflict" && <p>Gated IDs in the third recording · {p.third_window_ids.join(", ")}.</p>}
    <details><summary>Compared recordings and controls</summary>
      <table><thead><tr><th>Recording</th>{supplemental && <th>ID reader</th>}<th>Clock</th><th>Frames</th><th>Frames in six halves</th>
        {Object.values(labels).map(label=><th key={label}>{label}</th>)}</tr></thead><tbody>
        {ends.map(e=><tr key={e.burst}><th scope="row"><a href={`?view=minute-bursts&burst=${encodeURIComponent(e.burst)}`}>{e.burst}</a></th>
          {supplemental && <td>{e.method==="full-word-layout-id-v1"?"Supplemental whole-word fit":"Opposite-parity pooled ID"}</td>}
          <td>{e.clock}</td><td>{e.frames}</td><td>{e.half_sizes.join(" / ")}</td>
          {(Object.keys(labels) as (keyof Controls)[]).map(k=><td key={k}>{e.controls[k]??"—"}</td>)}</tr>)}
      </tbody></table>
    </details>
  </section>;
}

export function JointIdClock({value:v,number,artifacts,artifactBase,conflict}:{
  value:JointId;number:number;artifactBase:string;artifacts:{name:string}[];conflict:boolean;
}) {
  const bits=Array.from({length:16},(_,i)=>15-i).filter(i=>(Number(v.added_mask)>>>i)&1);
  return <section aria-label={`Supplemental whole-word ID for clock ${number}`}>
    <h4>Supplemental whole-word ID · {v.word}</h4>
    <p>The whole-word fit retained {16-bits.length} earlier signs and supported {bits.length} additional {bits.length===1?"bit":"bits"} across a pool of {v.frames} frames.
      {" "}Three random divisions of this recording agreed in all six halves. Each added sign exceeded zero and all three placement controls in every half.</p>
    <p>Added bit {bits.length===1?"index":"indices"} · {bits.join(", ")} (MSB 15, LSB 0). Smallest added-sign margin · {v.min_added_margin.toPrecision(3)} log-evidence units.</p>
    {conflict && <p>The gated clock identification conflicts with this conditional read.</p>}
    {v.orbit && <p>Causal orbit · {v.orbit.status==="unique_visible" && v.orbit.norad!=null ? `unique visible NORAD ${v.orbit.norad}` : v.orbit.status.replaceAll("_"," ")}.</p>}
    <details><summary>Whole-word ID masks and controls</summary>
      <p>Original mask {v.previous_mask} · added mask {v.added_mask} · result {v.tested_mask} · ones {v.ones}.</p>
      <ul>{(Object.keys(labels) as (keyof Controls)[]).map(k=><li key={k}>{labels[k]} · {v.controls[k]??"no full word"}</li>)}</ul>
    </details>
    {artifacts.some(a=>a.name===v.artifact)&&<p><a href={`${artifactBase}/${encodeURIComponent(v.artifact)}`}>Clock {number} whole-word half votes and direct sign evidence</a></p>}
    {v.plot&&artifacts.some(a=>a.name===v.plot)&&<p><a href={`${artifactBase}/${encodeURIComponent(v.plot)}`}>Clock {number} whole-word ID evidence by bit</a></p>}
  </section>;
}
