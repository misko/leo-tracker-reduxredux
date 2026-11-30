import type { ReactNode } from "react";

type Predictor = {
  agreement: number;
  supported_bits: number;
  changing_bits: number;
};
type Comparison = {static: Predictor; moving: Predictor; free_bit: Predictor};
type Axis = {
  midpoint_m: number;
  velocity_mps: number;
  bands: {fit: Comparison; dynamic: Comparison; extrapolated: Comparison};
  consensus_supported_bits: number;
  consensus_changing_bits: number;
  consensus_moving_only_bits: number;
};
type ClockMotion =
  | {status: "analyzed"; eligible_frames: number; axes: {X: Axis; Y: Axis}}
  | {status: "insufficient_frames" | "incomplete_coverage"; eligible_frames: number; reason: string};

export type MotionSummary = {
  status: "measured" | "insufficient_data" | "no_clock";
  measured_clocks: number;
  supported_by_clock: {clock: number; x: number; y: number}[];
};

export type MotionClock = {clock: number; confirmed_id: number | null; xy_motion?: ClockMotion};

const percent = new Intl.NumberFormat(undefined, {style: "percent", maximumFractionDigits: 1});
const metres = new Intl.NumberFormat(undefined, {maximumFractionDigits: 0});
const velocity = new Intl.NumberFormat(undefined, {maximumFractionDigits: 1, signDisplay: "exceptZero"});
const pair = (comparison: Comparison, measure: "supported_bits" | "agreement") => {
  const value = (predictor: Predictor) => measure === "agreement"
    ? percent.format(predictor.agreement) : predictor.supported_bits;
  return `${value(comparison.static)} → ${value(comparison.moving)}`;
};

function Measurements({axes}: {axes: {X: Axis; Y: Axis}}) {
  function row(label: string, value: (axis: Axis) => ReactNode) {
    return <tr key={label}><th scope="row">{label}</th><td>{value(axes.X)}</td><td>{value(axes.Y)}</td></tr>;
  }
  return <>
    <table aria-label="Fitted coordinates and held-out predictions">
      <thead><tr><th scope="col">Measurement</th><th scope="col">X</th><th scope="col">Y</th></tr></thead>
      <tbody>
        {row("Fitted velocity (m/s)", a => velocity.format(a.velocity_mps))}
        {row("Fitted midpoint (m ECEF)", a => metres.format(a.midpoint_m))}
        {row("Supported positions (of 27)", a => pair(a.bands.fit, "supported_bits"))}
        {row("Held-out RF sign agreement", a => pair(a.bands.fit, "agreement"))}
        {row("Changing positions on all 3 splits", a => a.consensus_changing_bits)}
      </tbody>
    </table>
    <details><summary>Bit bands and split consistency</summary>
      <table aria-label="Motion fit by bit band">
        <thead><tr><th scope="col">Measurement</th><th scope="col">X</th><th scope="col">Y</th></tr></thead>
        <tbody>
          {row("Sign agreement, bits 42–37", a => pair(a.bands.dynamic, "agreement"))}
          {row("Sign agreement, extrapolated bits 36–29", a => pair(a.bands.extrapolated, "agreement"))}
          {row("Supported positions, extrapolated bits 36–29", a => pair(a.bands.extrapolated, "supported_bits"))}
          {row("Supported positions, independent fixed signs", a => a.bands.fit.free_bit.supported_bits)}
          {row("Moving-model positions on all 3 splits", a => a.consensus_supported_bits)}
          {row("Moving on every split, fixed on none", a => a.consensus_moving_only_bits)}
        </tbody>
      </table>
    </details>
  </>;
}

export function MinuteMotion({summary, clocks}: {summary?: MotionSummary; clocks: MotionClock[]}) {
  return <section className="minute-motion" aria-label="X and Y motion">
    <h3>X and Y motion</h3>
    {!summary ? <p>This report predates the random-frame X/Y analysis.</p>
      : summary.status === "no_clock" ? <p>Motion fitting requires a verified frame clock. No clock passed for this window.</p>
      : <>
        {summary.measured_clocks > 0 && <p>Fixed position → constant velocity. Counts and RF sign agreement use
          held-out frames on bits 63–37, with four random folds across the 200 ms window.</p>}
        {clocks.map(c => {
          const fit = c.xy_motion;
          if (!fit) return null;
          return <section key={c.clock} aria-label={`Motion for clock ${c.clock}`}>
            <h4>Clock {c.clock}{c.confirmed_id != null && ` · ID ${c.confirmed_id}`}</h4>
            <p>{fit.eligible_frames} eligible frames</p>
            {fit.status === "analyzed" ? <Measurements axes={fit.axes}/> : <p>{fit.reason}</p>}
          </section>;
        })}
      </>}
  </section>;
}
