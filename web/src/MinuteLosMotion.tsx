import {useState} from "react";

type Estimate = {
  status?: string; reason?: string | null; method?: string | null; previous_recording?: string | null;
  preamble_mps?: number | null; consensus_mps?: number | null; spread_mps?: number | null;
  frame_stretch_mps2?: number | null;
};
type Clock = {
  clock:number; name:string | null; norad:number | null; association:string;
  acceleration:Estimate; change:Estimate; absolute:Estimate;
};
export type LosMetrics = {status:string; history_status?:string; clocks:Clock[]};
const plots = [
  ["carrier", "Carrier offsets"],
  ["acceleration", "Acceleration"],
  ["velocity-change", "Velocity change"],
  ["disagreement", "Estimator disagreement"],
] as const;
const val = (n?:number | null) => n == null ? "—" : n.toFixed(1);
const phrase = (s?:string | null) => s?.replaceAll("_", " ");
const method = (s:Estimate) => phrase(s.consensus_mps == null ? s.reason ?? s.method : s.method);

export function MinuteLosMotion({metrics, artifactBase}: {metrics:LosMetrics;artifactBase:string}) {
  const [choice, setChoice] = useState<string>("carrier");
  const [file, title] = plots.find(([key]) => key === choice) ?? plots[0];
  const image = artifactBase + "/full--los-" + file + ".png";
  return <section className="minute-motion" aria-label="Line-of-sight motion">
    <h3>Line-of-sight motion</h3>
    {metrics.status === "unavailable" ? <p>The motion metrics could not be verified.</p> : <>
      {metrics.history_status === "pending" &&
        <p role="status"><strong>Earlier scans are still processing.</strong> Velocity changes and calibration may update when those measurements become available.</p>}
      {metrics.history_status === "partial" &&
        <p role="status"><strong>Partial scan history.</strong> Some earlier scans failed verification. Velocity changes and calibration use the verified measurements.</p>}
      {metrics.history_status === "archive_unavailable" &&
        <p role="status">Earlier scan measurements were unavailable for this analysis.</p>}
      {metrics.clocks.length ? <>
        <p>Velocity is positive away from the roof. Frame-timing acceleration uses the empirically reversed sign.</p>
        <div className="minute-table-scroll"><table>
          <thead><tr><th>Frame clock</th><th>Timing acceleration<small>m/s²</small></th>
            <th>Preamble velocity change<small>m/s</small></th><th>Combined change<small>m/s</small></th>
            <th>Change spread<small>m/s</small></th><th>Calibrated velocity<small>m/s</small></th></tr></thead>
          <tbody>{metrics.clocks.map(c => <tr key={c.clock}>
            <th scope="row">Clock {c.clock}{c.name && <small>{c.name} · {phrase(c.association)}</small>}</th>
            <td>{val(c.acceleration.frame_stretch_mps2)}</td><td>{val(c.change.preamble_mps)}</td>
            <td>{val(c.change.consensus_mps)}<small>{method(c.change)}</small></td>
            <td>{val(c.change.spread_mps)}</td>
            <td>{val(c.absolute.consensus_mps)}<small>{method(c.absolute)}</small></td>
          </tr>)}</tbody>
        </table></div>
        <p>Change compares two sightings of the same spacecraft candidate. Absolute velocity uses orbit-derived calibration.</p>
      </> : <p>No frame clock qualified for a motion measurement.</p>}
      <div className="minute-timing-plots" role="group" aria-label="Line-of-sight plots">
        {plots.map(([key,label]) => <button type="button" key={key} aria-pressed={key === choice}
          onClick={() => setChoice(key)}>{label}</button>)}
      </div>
      <figure><a href={image}><img loading="lazy" src={image} alt={title+" · line-of-sight motion"}/></a></figure>
      <p><a href={artifactBase+"/full--los-metrics.csv"} download>Clock metrics (CSV)</a>
        {" · "}<a href={artifactBase+"/full--los-metrics.json"}>Measurement details (JSON)</a></p>
    </>}
  </section>;
}
