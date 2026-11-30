export type QualityStage = {
  key: string;
  label: string;
  state: "pass" | "partial" | "stop" | "unreached" | "info";
  summary: string;
  metrics: {label: string; value: number | string | null; unit?: string; detail?: string}[];
};

export type BurstQuality = {
  rf_dbfs: number | null;
  preamble_sinr_db: number | null;
  seed_pairs: number | null;
  diagnosis?: string;
  stages?: QualityStage[];
};

type LegacyResult = {
  clock_count?: number;
  accepted_frames?: number;
  eligible_frames?: number;
  confirmed_ids?: number[];
  stable_x_bits?: number;
};

const stageStates = {pass:"Passed", partial:"Partial", stop:"Stopped", unreached:"Not reached", info:"Observation"};
const measurement = new Intl.NumberFormat(undefined, {maximumSignificantDigits: 6});

export function decibels(value: number | null | undefined) {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(1) : "—";
}

function LegacySummary({result, noClock}: {result: LegacyResult; noClock: boolean}) {
  const measured = (n: number | undefined) => n == null ? "—" : measurement.format(n);
  return <>
    <p className="minute-legacy-note">The detailed quality measurements for this window are unavailable.</p>
    {noClock && <p>Frame timing could not be established. The receiver may still have recorded RF energy. A verified clock is required to test payload bits.</p>}
    <dl className="minute-legacy-results">{[
      ["Verified clocks", measured(result.clock_count)],
      ["Synchronized frames", measured(result.accepted_frames)],
      ["Payload-eligible frames", noClock ? "Not reached" : measured(result.eligible_frames)],
      ["Confirmed spacecraft ID", noClock ? "Not reached" : result.confirmed_ids?.join(", ") || "None"],
      ["Stable X bits", noClock ? "Not reached" : measured(result.stable_x_bits)],
    ].map(([label,value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
  </>;
}

export function MinuteQuality({quality, result, noClock}: {
  quality?: BurstQuality | null; result: LegacyResult; noClock: boolean;
}) {
  function stageRow(stage: QualityStage) {
    return <li key={stage.key} data-state={stage.state}>
      <div className="minute-stage-heading"><h4>{stage.label}</h4>
        <span className="minute-stage-state">{stageStates[stage.state]}</span></div>
      {stage.summary && <p>{stage.summary}</p>}
      {stage.metrics.length > 0 && <dl className="minute-metrics">{stage.metrics.map(metric => <div key={metric.label}>
        <dt>{metric.label}</dt>
        <dd>{metric.value == null ? "Unavailable" : <>{typeof metric.value === "number" ? measurement.format(metric.value) : metric.value}
          {metric.unit && <small> {metric.unit}</small>}</>}</dd>
        {metric.detail && <dd className="minute-metric-note">{metric.detail}</dd>}
      </div>)}</dl>}
    </li>;
  }
  const payloadStage = (stage: QualityStage) => stage.key === "id" || stage.key === "x";
  const payload = quality?.stages?.filter(payloadStage) ?? [];
  return <section className="minute-quality" aria-label="Signal and decode stages">
    <h3>Signal and decode stages</h3>
    {quality?.stages?.length ? <>
      {quality.diagnosis && <p className="minute-diagnosis">{quality.diagnosis}</p>}
      <ol className="minute-stages" aria-label="Acquisition and timing">{quality.stages.filter(stage => !payloadStage(stage)).map(stageRow)}</ol>
      {payload.length > 0 && <><h3 className="minute-payload-heading">Independent payload checks</h3>
        <ul className="minute-stages minute-payload" aria-label="Independent payload checks">{payload.map(stageRow)}</ul></>}
    </> : <LegacySummary result={result} noClock={noClock}/>}
  </section>;
}
