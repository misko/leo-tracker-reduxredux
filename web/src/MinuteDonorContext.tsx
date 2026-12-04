import {LayoutPair,type LayoutIdPair} from "./MinuteLayoutId";

type Donor = {burst:string; clock:number; low16:number; manifest_sha256:string};
type Placement = {placement:string; matching_bits:number[]; weakest_bit_margin:number; passed:boolean};
type Decision = {donor_burst:string; donor_clock:number; word:number; status:string;
  reason:string; rf_status:string; placements:Placement[]; orbit_match:boolean|null};
type PairWindow = {burst:string; clock:number; half_counts:[number,number]; weakest_margin:number|null;
  placement_words:Record<string,number|null>; manifest_sha256:string};
type RepeatedPair = {word:number; channel:number; status:"orbit_corroborated_pair"|"rf_only_pair"|"control_veto"|"orbit_conflict"|"cohort_conflict";
  reason:string; local:PairWindow; peer:PairWindow; control_veto:boolean; orbit_match:boolean|null; norad:number|null;
  third_window_ids?:number[]};
export type DonorContext = {status:string; reason:string; target_clock:number|null; channel:number|null;
  guided_id:number|null; donors:Donor[]; decisions:Decision[]; repeated_pairs?:RepeatedPair[];layout_id_pairs?:LayoutIdPair[]};

const titles:Record<string,string> = {
  confirmed_donor_guided:"ID confirmed with a neighboring capture",
  independently_confirmed:"This clock also has an independent full ID",
  rf_supported:"Both random frame groups support the proposed ID",
  failed:"The proposed ID did not pass the RF checks",
  conflict:"Conflicting spacecraft evidence",
  insufficient:"Insufficient paired observations",
};
const placements:Record<string,string> = {target:"Target symbol",following_symbol:"Following symbol",
  displaced_342us:"342 µs displacement",displaced_620us:"620 µs displacement"};

const pairTitles:Record<RepeatedPair["status"],string> = {
  orbit_corroborated_pair:"The causal orbit corroborates the candidate in both windows.",
  rf_only_pair:"The candidate has RF support only.",
  control_veto:"A wrong placement also produced the candidate. The control vetoed this pair.",
  orbit_conflict:"The causal orbit check reported an ambiguous or inconsistent match.",
  cohort_conflict:"A different gated ID in the third window leaves this pair unresolved.",
};

function PairEvidence({pair:p}:{pair:RepeatedPair}) {
  const {local,peer}=p;
  return <section aria-label={`Repeated ID candidate ${p.word} with ${peer.burst}`}>
    <h3>Repeated ID candidate · {p.word}</h3>
    <p>Channel {p.channel} · The target symbol favored the same 16-bit word in two independent recordings.
      A standalone ID requires a separate decoder check.</p>
    <p><strong>{pairTitles[p.status]}</strong>{p.status==="orbit_corroborated_pair" && p.norad!=null && ` NORAD ${p.norad}.`}</p>
    {Boolean(p.third_window_ids?.length) && <p>Gated ID in the third window · {p.third_window_ids?.join(", ")}.
      {p.status==="cohort_conflict" && " That window may contain another spacecraft."}</p>}
    <details><summary>Compare the two windows and their controls</summary>
      {p.orbit_match===true && p.status!=="orbit_corroborated_pair" &&
        <p>The causal orbit matched in both windows{p.norad!=null && ` · NORAD ${p.norad}`}.</p>}
      <table aria-label="Repeated candidate evidence by window">
        <thead><tr><th>Measurement</th><th scope="col">Selected window · clock {local.clock}</th>
          <th scope="col"><a href={`?view=minute-bursts&burst=${encodeURIComponent(peer.burst)}`}>Peer {peer.burst} · clock {peer.clock}</a></th></tr></thead>
        <tbody><tr><th scope="row">Frames in random half A</th><td>{local.half_counts[0]}</td><td>{peer.half_counts[0]}</td></tr>
          <tr><th scope="row">Frames in random half B</th><td>{local.half_counts[1]}</td><td>{peer.half_counts[1]}</td></tr>
          <tr><th scope="row">Weakest target margin across both halves</th>
            <td>{local.weakest_margin?.toPrecision(3) ?? "—"}</td><td>{peer.weakest_margin?.toPrecision(3) ?? "—"}</td></tr>
          {Object.entries(placements).map(([arm,label])=><tr key={arm}><th scope="row">{label}</th>
            <td>{local.placement_words[arm] ?? "—"}</td><td>{peer.placement_words[arm] ?? "—"}</td></tr>)}
        </tbody>
      </table>
      <p>A dash in a placement row means the two random halves did not yield a shared full word there.</p>
    </details>
  </section>;
}

export function MinuteDonorContext({context}:{context:DonorContext}) {
  return <><DonorEvidence context={context}/>
    {context.repeated_pairs?.map(p=><PairEvidence key={`${p.local.burst}/${p.local.clock}/${p.peer.burst}/${p.peer.clock}/${p.word}`} pair={p}/>)}
    {context.layout_id_pairs?.map(p=><LayoutPair key={`${p.local.clock}/${p.peer.burst}/${p.peer.clock}/${p.word}`} pair={p}/>)}
  </>;
}

function DonorEvidence({context:c}:{context:DonorContext}) {
  if (!c.donors.length && !c.decisions.length) return null;
  return <section aria-label="Same-channel spacecraft ID">
    <h3>Same-channel spacecraft ID{c.target_clock!=null && ` · clock ${c.target_clock}`}</h3>
    <p><strong>{titles[c.status] ?? c.status.replaceAll("_"," ")}{c.guided_id!=null && ` · ${c.guided_id}`}</strong></p>
    <p>Independent ID reads in this triplet · {c.donors.map((s,i)=><span key={s.burst+"-"+s.clock}>
      {i>0 && " · "}<a href={`?view=minute-bursts&burst=${encodeURIComponent(s.burst)}`}>{s.burst} · clock {s.clock} · ID {s.low16}</a></span>)}</p>
    {c.decisions.map(d=><details key={d.donor_burst+"-"+d.donor_clock+"-"+d.word}>
      <summary>Evidence for ID {d.word} from {d.donor_burst} · clock {d.donor_clock}</summary>
      <p>{d.reason.replaceAll("_"," ")} · causal orbit {d.orbit_match===true?"matched in both windows":
        d.orbit_match===false?"inconsistent or ambiguous":"unavailable"}</p>
      {d.placements.length>0 && <table aria-label={`Random frame halves for ID ${d.word}`}>
        <thead><tr><th>Placement</th><th>Half A · bits / 16</th><th>Half B · bits / 16</th><th>Weakest signed margin</th></tr></thead>
        <tbody>{d.placements.map(p=><tr key={p.placement}><th>{placements[p.placement] ?? p.placement}</th>
          <td>{p.matching_bits[0]}</td><td>{p.matching_bits[1]}</td><td>{p.weakest_bit_margin.toFixed(3)}</td></tr>)}</tbody>
      </table>}
    </details>)}
  </section>;
}

