type Axis = "X" | "Y" | "Z";
const placements = [
  ["target", "Target symbol"], ["following", "Following symbol"],
  ["displaced_342us", "342 µs control"], ["displaced_620us", "620 µs control"],
] as const;
type Placement = typeof placements[number][0];

type Counts = {
  baseline: number;
  added: number;
  shadow_added: number;
  conflicts: number;
  shadow_conflicts: number;
  new_clock_sites?: number;
  added_repeated_folds_sites?: number;
};

export type DecisionAudit = {status: "unavailable"} | {
  status: "available";
  summary: {
    status: "no_clock" | "no_supported_alternate" | "evaluated";
    clocks: number; opportunities: number; accepted_frames: number; eligible_frames: number;
    supported_frames: number; fill_frames: number; scored_frames?: number;
    axes: Record<Axis, Counts>;
    directories: {directory_bytes: number; frames: number}[];
    placement_blank_readings?: Record<Placement, Record<Axis,number>>;
    partial_x_increment_by_placement?: Record<Placement,number>;
  };
};

type Props = {
  audit: DecisionAudit;
  artifactBase: string;
  artifacts: {name: string; label: string; kind: string}[];
};

const axisNames: Axis[] = ["X", "Y", "Z"];
const auditFiles = new Map([
  ["full--xyz-decision-audit.png", "View decision plot"],
  ["full--xyz-decision-audit.json", "Download audit JSON"],
]);

export function MinuteDecisionAudit({audit, artifactBase, artifacts}: Props) {
  const report = audit.status === "available" ? audit.summary : null;
  const controls = report?.placement_blank_readings;
  const partialX = report?.partial_x_increment_by_placement;
  const links = artifacts.filter(a => auditFiles.has(a.name));
  const ledgers = artifacts.filter(a => /^full--clock-\d+-xyz-decision-audit\.json$/.test(a.name));
  return <section className="minute-motion" aria-label="Alternate XYZ readout">
    <h3>Alternate XYZ readout</h3>
    {!report ? <p>The decision audit could not be verified.</p>
      : report.status === "no_clock" ? <p>No frame clock was acquired. The alternate-address reader had no frames to test.</p>
      : <>
        <p>Across {report.clocks} {report.clocks === 1 ? "clock" : "clocks"}, {report.accepted_frames.toLocaleString()} of{" "}
          {report.opportunities.toLocaleString()} frame slots passed synchronization. The native payload reader
          supplied {report.eligible_frames.toLocaleString()} frames{report.scored_frames == null ? "." :
            `, of which ${report.scored_frames.toLocaleString()} qualified for the alternate-address test.`}</p>
        {report.status === "no_supported_alternate" ? <p>{report.scored_frames === 0 ?
          "The marker test had no eligible frames." : "No alternate address passed the held-carrier marker check."}</p>
          : <p>Markers supported an alternate address on {report.supported_frames.toLocaleString()} frames
            {" ("}{report.directories.map(d => `D${d.directory_bytes} · ${d.frames.toLocaleString()}`).join(", ")}).
            The candidate reader filled a previously blank bit on {report.fill_frames.toLocaleString()} frames.
            {report.directories.reduce((n, d) => n + d.frames, 0) > report.supported_frames &&
              " Two carrier groups supported different addresses on at least one frame."}</p>}
        <div className="minute-table-scroll"><table aria-label="Held-frame XYZ readings">
          <thead><tr><th scope="col">Axis</th><th scope="col">D24 readings</th><th scope="col">Conditional fills</th>
            <th scope="col">New clock–bit positions</th><th scope="col">Positions filled in ≥2 random folds</th></tr></thead>
          <tbody>{axisNames.map(axis => {
            const row = report.axes[axis];
            return <tr key={axis}><th scope="row">{axis}</th><td>{row.baseline.toLocaleString()}</td>
              <td>{row.added.toLocaleString()}</td><td>{row.new_clock_sites?.toLocaleString() ?? "—"}</td>
              <td>{row.added_repeated_folds_sites?.toLocaleString() ?? "—"}</td></tr>;
          })}</tbody>
        </table></div>
        <p>A reading is one bit on one frame. Each new position counts once per clock.
          Candidate fills are conditional measurements. Repeated fills must occur in different receiver-time folds.</p>
        {report.supported_frames > 0 && <details><summary>Control placements, experimental X and disagreements</summary>
          {controls && <>
            <p>Each placement tests the same D24 blanks on the same held carriers. A read at a control placement
              shows that a sign can pass away from the target symbol. Z counts are hypothetical.</p>
            <div className="minute-table-scroll"><table aria-label="D24 blank readings at target and control placements">
              <thead><tr><th scope="col">Placement</th>{axisNames.map(a => <th scope="col" key={a}>{a}</th>)}
                {partialX && <th scope="col">Extra X, partial Y</th>}</tr></thead>
              <tbody>{placements.map(([key,label]) => <tr key={key}><th scope="row">{label}</th>
                {axisNames.map(a => <td key={a}>{controls[key][a].toLocaleString()}</td>)}
                {partialX && <td>{partialX[key].toLocaleString()}</td>}</tr>)}</tbody>
            </table></div>
          </>}
          <p>Scoring X on its own aperture adds {(report.axes.X.shadow_added - report.axes.X.added).toLocaleString()} X
            readings beyond the candidate fills. This experimental count is separate from the published X support.</p>
          <p>Each conflict counts a proposed sign opposite an existing D24 reading. The decoder keeps the D24 sign.</p>
          <div className="minute-table-scroll"><table aria-label="Conflicting frame-bit signs">
            <thead><tr><th scope="col">Axis</th><th scope="col">Candidate conflicts</th>
              <th scope="col">Experimental conflicts</th></tr></thead>
            <tbody>{axisNames.map(axis => <tr key={axis}><th scope="row">{axis}</th>
              <td>{report.axes[axis].conflicts.toLocaleString()}</td>
              <td>{report.axes[axis].shadow_conflicts.toLocaleString()}</td></tr>)}</tbody>
          </table></div>
        </details>}
      </>}
    {links.length > 0 && <p>{links.map(({name}, i) =>
      <span key={name}>{i > 0 && " · "}<a href={`${artifactBase}/${encodeURIComponent(name)}`}>{auditFiles.get(name)}</a></span>
    )}</p>}
    {ledgers.length > 0 && <details><summary>Frame-level decisions and controls</summary>
      <ul>{ledgers.map(a => <li key={a.name}><a href={`${artifactBase}/${encodeURIComponent(a.name)}`}>
        Clock {Number(a.name.split("-")[3])} decision ledger (JSON)</a></li>)}</ul>
    </details>}
  </section>;
}
