import {MinuteFullsamp, type FullsampSummary} from "./MinuteFullsamp";
import {decibels} from "./MinuteQuality";
import {MinuteFs02Benchmark} from "./MinuteFs02Benchmark";
import {MinuteFs03Benchmark} from "./MinuteFs03Benchmark";
import {MinuteFs04Benchmark} from "./MinuteFs04Benchmark";

const windows = ["full", "first_half", "second_half"] as const;
type Window = typeof windows[number];
type SignCounts = {baseline: number; added: number; promoted: number; strict_added: number};
type Clock = FullsampSummary["clocks"][number] & {
  z_signs: number; same_frame_xyz: number; upper_sign_estimates?: Record<"X" | "Y" | "Z", SignCounts>;
};
type View = Omit<FullsampSummary, "algorithm_name" | "clocks"> & {
  algorithm_name?: string; duration_ms?: number;
  clocks: Clock[]; clock_count: number; coarse_peaks: number; seed_pairs: number;
  accepted_frames: number; eligible_frames: number; rf_dbfs: number | null;
  preamble_sinr_db: number | null; wrong_spacing_pairs: number; best_coarse: number | null;
};
type ComparedAxis = {
  baseline_bits: number; candidate_bits: number; added_indices: number[]; lost_indices: number[];
  baseline_frame_bits: number; candidate_frame_bits: number;
};
type DecoderComparison = {
  baseline: string; candidate: string; bits_png: string; frames_png: string; ledger: string;
  clocks: {clock: number; id_word: number | null; status: string; axes: Record<"X" | "Y", ComparedAxis>}[];
};
export type Profile = {
  algorithm_name: string; views: {full: View; first_half?: View; second_half?: View}; tuning: string;
  trajectory_analysis?: {native_frames?: number; predicted_frames?: number; source_frames?: Record<string,number>};
  algorithm_comparison?: DecoderComparison;
  comparison?: {frames: {shared: number | null; full_only: number | null;
    halves_only: number | null; distinct: number | null}} | null;
};

export function fullDuration(profile: Profile) {
  return profile.views.full.duration_ms === 1000 ? "1 s" : "400 ms";
}

export function xyzTuning(value?: string | null) {
  switch (value) {
    case "xyz": return "Reference XYZ";
    case "xyz_direct": return "Direct XYZ";
    case "xyz_direct_49_68": return "Tight direct XYZ";
    default: return null;
  }
}

export function profileWindows(profile: Profile, order: readonly Window[] = windows) {
  const labels = {full: `Full ${fullDuration(profile)}`, first_half:"First 200 ms", second_half:"Last 200 ms"};
  return order.flatMap(name => {
    const view = profile.views[name];
    return view ? [{name, view, label: labels[name]}] : [];
  });
}

function DecoderResults({value, duration}: {value: DecoderComparison; duration: string}) {
  const pair = `${value.baseline} → ${value.candidate}`;
  return <section aria-label="Matched decoder results">
    <h3>{pair} · matched {duration} clocks</h3>
    {value.candidate === "FULLSAMP05" && <p>This comparison uses the shared X/Y motion fit.
      The upper-sign fusion plot shows the additional XYZ estimates from held-out frames.</p>}
    {value.clocks.length ? <div className="minute-table-scroll"><table aria-label="Decoder bit comparison">
      <thead><tr><th>Clock / ID</th><th>Axis</th><th>Supported bits</th>
        <th>Gained indices</th><th>Lost indices</th><th>Corroborated frame-bits</th></tr></thead>
      <tbody>{value.clocks.map(c => c.status !== "analyzed"
        ? <tr key={c.clock}><th scope="row">Clock {c.clock}</th><td colSpan={5}>
          {c.status === "insufficient_frames" ? "Too few eligible frames for a motion fit." :
            `Motion fit unavailable · ${c.status.replaceAll("_"," ")}`}
        </td></tr>
        : (["X","Y"] as const).map(axis => {const a=c.axes[axis]; return <tr key={c.clock+axis}>
          <th scope="row">{c.clock}{c.id_word != null && ` / ${c.id_word}`}</th><td>{axis}</td>
          <td>{a.baseline_bits} → {a.candidate_bits}</td>
          <td>{a.added_indices.join(", ") || "—"}</td><td>{a.lost_indices.join(", ") || "—"}</td>
          <td>{a.baseline_frame_bits.toLocaleString()} → {a.candidate_frame_bits.toLocaleString()}</td>
        </tr>;}))}</tbody>
    </table></div> : <p>No full-window clock for a paired decoder comparison.</p>}
  </section>;
}

function UpperSignResults({clocks}: {clocks: Clock[]}) {
  return <section aria-label="Upper-sign estimates">
    <h3>Upper XYZ sign estimates</h3>
    {clocks.length ? <>
      <p>Each reading counts one signed bit on one frame. Window fusion predicts bits 63–48
        from other frames on the same clock. The last column counts additions also supported
        by both a short and a long window.</p>
      <div className="minute-table-scroll"><table aria-label="XYZ frame-bit counts">
        <thead><tr><th>Clock</th><th>Axis</th><th>FULLSAMP04 readings</th><th>Added estimates</th>
          <th>Combined readings</th><th>Short and long agree</th></tr></thead>
        <tbody>{clocks.flatMap(c => (["X","Y","Z"] as const).map(axis => {
          const counts = c.upper_sign_estimates?.[axis];
          return counts && <tr key={c.clock+axis}><th scope="row">{c.clock}</th><td>{axis}</td>
            <td>{counts.baseline.toLocaleString()}</td><td>{counts.added.toLocaleString()}</td>
            <td>{counts.promoted.toLocaleString()}</td><td>{counts.strict_added.toLocaleString()}</td></tr>;
        }))}</tbody>
      </table></div></> : <p>No frame clock was available for upper-bit window fusion.</p>}
  </section>;
}

export function MinuteProfile({profile}: {profile: Profile}) {
  const counts = profile.comparison?.frames;
  const displayed = profileWindows(profile);
  const hasHalves = Boolean(profile.views.first_half);
  const hasTrajectory = ["FULLSAMP06", "FULLSAMP07"].includes(profile.algorithm_name);
  const hasFusion = profile.algorithm_name === "FULLSAMP05" || hasTrajectory;
  return <section className="minute-motion" aria-label={hasHalves ? "Full and half-window comparison" : "Full-window measurements"}>
    {hasFusion && <UpperSignResults clocks={profile.views.full.clocks}/>}
    {profile.algorithm_comparison && <DecoderResults value={profile.algorithm_comparison} duration={fullDuration(profile)}/>}
    {hasFusion ? <MinuteFs04Benchmark/> :
      profile.algorithm_name === "FULLSAMP04" ? <MinuteFs03Benchmark/> : <MinuteFs02Benchmark/>}
    <h3>{hasHalves ? (profile.algorithm_comparison ? "Full 400 ms and independent 200 ms halves" :
      `${profile.algorithm_name} · 400 ms and independent 200 ms halves`) : "One-second XYZ capture"}</h3>
    <div className="minute-table-scroll"><table aria-label="Window measurements">
      <thead><tr><th>Window</th><th>Power (dBFS)</th><th>Preamble SINR (dB)</th>
        <th>Coarse peaks</th><th>Seed pairs</th><th>Clocks</th><th>Frames</th><th>Eligible</th><th>Complete IDs</th></tr></thead>
      <tbody>{displayed.map(({name,view:v,label}) => <tr key={name}>
        <th scope="row">{label}{profile.algorithm_comparison && ` · ${v.algorithm_name}`}</th><td>{decibels(v.rf_dbfs)}</td><td>{decibels(v.preamble_sinr_db)}</td>
        <td>{v.coarse_peaks}</td><td>{v.seed_pairs}</td><td>{v.clock_count}</td><td>{v.accepted_frames}</td>
        <td>{v.eligible_frames}</td><td>{v.confirmed_ids.join(", ") || "—"}</td>
      </tr>)}</tbody>
    </table></div>
    {counts && <p>{counts.distinct == null ? "Frame matching was ambiguous." :
      `${counts.distinct} distinct starts · ${counts.shared} shared · ${counts.full_only} full only · ${counts.halves_only} halves only`}</p>}
    {displayed.map(({name,view:v,label}) => <details key={name} open={name === "full"}>
      <summary>{label} · payload and timing</summary>
      <p>Best coarse preamble sum {v.best_coarse?.toFixed(3) ?? "—"} · {v.wrong_spacing_pairs} wrong-spacing seed pairs.</p>
      <MinuteFullsamp result={{...v, algorithm_name: hasTrajectory ? "FULLSAMP05" : v.algorithm_name ?? profile.algorithm_name}}/>
      {v.clocks.map(c => <p key={c.clock}>Clock {c.clock} · {c.z_signs} conditional Z signs · {c.same_frame_xyz} complete same-frame XYZ positions</p>)}
    </details>)}
  </section>;
}
