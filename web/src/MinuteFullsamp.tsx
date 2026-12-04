type AxisFit = {
  supported_bits: number;
  supported_mask_hex?: string;
  supported_indices?: number[];
  changing_bits: number;
  midpoint_m: number;
  velocity_mps: number;
  quality_passes: boolean;
};
export type FullsampSummary = {
  algorithm_name: string;
  status: "measured" | "insufficient_data" | "no_clock";
  confirmed_ids: number[];
  bits_png: string;
  clocks: {
    clock: number;
    identity: {id_bits: number; id_word: number | null; id_mask: string; id_ones: string; conflict: boolean};
    motion: {status: string; axes: Partial<Record<"X" | "Y", AxisFit>>; reason?: string};
  }[];
};

const number = new Intl.NumberFormat(undefined, {maximumFractionDigits: 2});

export function MinuteFullsamp({result}: {result: FullsampSummary}) {
  return <section className="minute-motion" aria-label={result.algorithm_name}>
    <h3>{result.algorithm_name} · Spacecraft ID and Earth-fixed motion</h3>
    {result.status === "no_clock" && <p>No strict frame clock passed acquisition.</p>}
    {result.clocks.map(c => <section key={c.clock} aria-label={`Primary results for clock ${c.clock}`}>
      <h4>Clock {c.clock}{c.identity.id_word != null && ` · ID ${c.identity.id_word}`}</h4>
      <p>{c.identity.conflict ? "Conflicting ID reads · " : ""}
        {c.identity.id_bits} of 16 ID bits supported
        {c.identity.id_bits > 0 && c.identity.id_bits < 16 &&
          ` · mask ${c.identity.id_mask}, ones ${c.identity.id_ones}`}</p>
      {Object.keys(c.motion.axes).length ? <table aria-label={`Earth-fixed motion for clock ${c.clock}`}>
        <thead><tr><th scope="col">Axis</th><th scope="col">Supported bits of 64</th>
          <th scope="col">Changing bits</th><th scope="col">Fitted midpoint (km)</th>
          <th scope="col">Fitted velocity (m/s)</th><th scope="col">RF quality</th></tr></thead>
        <tbody>{(["X", "Y"] as const).map(axis => {
          const fit = c.motion.axes[axis];
          return fit && <tr key={axis}><th scope="row">{axis}</th><td>{fit.supported_bits}</td>
            <td>{fit.changing_bits}</td><td>{number.format(fit.midpoint_m / 1000)}</td>
            <td>{number.format(fit.velocity_mps)}</td><td>{fit.quality_passes ? "Passed" : "Failed"}</td></tr>;
        })}</tbody></table> : <p>{c.motion.reason || "Insufficient evidence for a motion fit."}</p>}
    </section>)}
  </section>;
}
