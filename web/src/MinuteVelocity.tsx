import type {ReactNode} from "react";

type VelocityAxis = {
  consensus_supported_bits: number;
  consensus_changing_bits: number;
  lower_supported_bits: number;
  reproducible_bits: number;
  primary_exact_64: number;
  velocity_mps: number;
  quality: {passes: boolean; fold_span_mps: number; estimator_difference_mps: number};
};

type ClockFit =
  | {status: "analyzed"; clean_frames: number; eligible_frames: number; axes: {X: VelocityAxis; Y: VelocityAxis}}
  | {status: "insufficient_frames" | "incomplete_coverage"; reason: string};

export type VelocityClock = {clock: number; confirmed_id: number | null; velocity_prior?: ClockFit};
export type VelocitySummary = {
  method: string;
  algorithm_name?: string;
  status: "measured" | "insufficient_data" | "no_clock";
  supported_by_clock: {clock: number; x: number; y: number}[];
};

const speed = new Intl.NumberFormat(undefined, {maximumFractionDigits: 1, signDisplay: "exceptZero"});
const spread = new Intl.NumberFormat(undefined, {maximumFractionDigits: 1});
const study = "/reports/rooftop-velocity-prior/";

export function MinuteVelocity({summary, clocks}: {summary: VelocitySummary; clocks: VelocityClock[]}) {
  const name = summary.method === "all64-velocity-prior-v1" ? summary.algorithm_name : undefined;
  const heading = name ? `${name} · All-64 X/Y motion` : "All-64 X/Y motion";
  return <section className="minute-motion" aria-label={heading}>
    <h3>{heading}</h3>
    {summary.status === "no_clock" && <p>No frame clock passed acquisition. A velocity fit requires
      synchronized frames.</p>}
    {summary.status === "measured" && <p>Each position field is tested on four held-out folds across
      three random splits. Supported bits beat all three control placements in every fold.</p>}
    {clocks.map(c => {
      const fit = c.velocity_prior;
      if (!fit) return null;
      return <section key={c.clock} aria-label={`All-64 results for clock ${c.clock}`}>
        <h4>Clock {c.clock}{c.confirmed_id != null && ` · ID ${c.confirmed_id}`}</h4>
        {fit.status === "analyzed" ? <>
          <p>{fit.clean_frames} clean frames{fit.eligible_frames < fit.clean_frames
            && ` · ${fit.eligible_frames} with complete X/Y coverage used in the fit`}</p>
          <VelocityMeasurements axes={fit.axes}/>
        </> : <p>{fit.reason}</p>}
      </section>;
    })}
    <details><summary>Reference plots from the 12-hour rooftop study</summary>
      <ul><li><a href={study + "velocity-refinement.png"}>Velocity prior and orbit differences for 25 identified clocks</a></li>
        <li><a href={study + "held-bit-support.png"}>Held-out bit support across 298 clocks</a></li></ul>
    </details>
  </section>;
}

function VelocityMeasurements({axes}: {axes: {X: VelocityAxis; Y: VelocityAxis}}) {
  function row(label: string, cells: (axis: VelocityAxis) => ReactNode) {
    return <tr><th scope="row">{label}</th><td>{cells(axes.X)}</td><td>{cells(axes.Y)}</td></tr>;
  }
  return <table aria-label="All-64 position-bit and velocity results">
    <thead><tr><th scope="col">Measurement</th><th scope="col">X</th><th scope="col">Y</th></tr></thead>
    <tbody>
      {row("Supported bits (of 64)", a => a.consensus_supported_bits)}
      {row("Supported lower bits (36–0)", a => a.lower_supported_bits)}
      {row("Supported changing bits", a => a.consensus_changing_bits)}
      {row("Bits reproduced by both fits on every held frame", a => a.reproducible_bits)}
      {row("Frames matching all 64 RF signs (first split)", a => a.primary_exact_64)}
      {row("Earth-fixed velocity fit (m/s)", a => speed.format(a.velocity_mps))}
      {row("Velocity quality checks", a => a.quality.passes ? "Passed" : "Failed")}
      {row("Range across 12 velocity fits (m/s)", a => spread.format(a.quality.fold_span_mps))}
      {row("Difference from local refinement (m/s)", a => spread.format(a.quality.estimator_difference_mps))}
    </tbody>
  </table>;
}
