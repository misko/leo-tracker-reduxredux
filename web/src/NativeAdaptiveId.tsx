interface EdgeChannel {
  visits: number;
  passing_physical_visits: number;
  passing_receiver_windows: number;
  valid_receiver_windows: number;
}
interface Candidate {
  ch: number;
  word: number;
  visits: number;
  discovery_visits: number;
  heldout_visits: number;
  heldout_visit_numbers: number[];
  peak_measured: number;
}
interface Target {
  channel: number;
  role: string;
  applied_hz: number[];
  clipped_physical: number;
}
export interface NativeEvidence {
  edge: {total: EdgeChannel; channels: Record<string, EdgeChannel>};
  edge_id_yield?: {channel: number; edge: string; usable_pairs: number; measured: number; four_starts: number}[];
  id: {
    n_id_visits: number; n_id_receiver_windows: number; measured_starts: number; strict_id_count: number;
    heldout_candidate_count: number; repeated_candidate_count: number; wrong_heldout_candidate_count: number;
    by_channel: Record<string, {id_visits: number; measured_starts: number}>;
    candidates: Candidate[];
  };
  timing: {
    span_s: number; retained_science_duty: number; per_target?: Target[];
    clipped_components?: number; out_of_range_components?: number;
    same_target_revisit_ms: {id: {median?: number}};
    all_adjacent_end_to_start_gap_ms: {median?: number};
    terminal: {planned: number; delivered: number; skipped: number; invalid: number; cancelled: number};
  };
}

/** Native evidence is grouped by physical visit. RF words from both receivers share a held-out assignment. */
export function NativeAdaptiveId({evidence}: {evidence: NativeEvidence}) {
  const {edge, id, timing} = evidence;
  const {terminal} = timing;
  const targets = timing.per_target ?? [];
  const centers = (channel: string, role: string) => {
    const hz = targets.find(t => t.channel === Number(channel) && t.role === role)?.applied_hz;
    return hz?.length ? hz.map(f => (f / 1e6).toFixed(6)).join(", ") : "—";
  };
  return <>
    <dl className="aid-metrics">
      <div><dt>Delivered windows</dt><dd>{terminal.delivered} / {terminal.planned}</dd></div>
      <div><dt>Edge visits with a pilot</dt><dd>{edge.total.passing_physical_visits} / {edge.total.visits}</dd></div>
      <div><dt>Measured ID frame starts across receivers</dt><dd>{id.measured_starts.toLocaleString()}</dd></div>
      <div><dt>Standard ID reader acceptances</dt><dd>{id.strict_id_count}</dd></div>
      <div><dt>Repeated low-15 candidates</dt><dd>{id.repeated_candidate_count}</dd></div>
      <div><dt>Low-15 candidates confirmed on held-out visits</dt><dd>{id.heldout_candidate_count}</dd></div>
    </dl>
    <p>A 20 ms ID dwell spans about 15 frame periods. The standard ID reader requires at least 16 clock slots.
      ADAPTID04 also checks whether a low-15 word repeats on separate visits.</p>
    <section><h3>Native scan by channel</h3>
      <p>A physical visit samples both receivers simultaneously. A pilot on either receiver counts once in the edge-visit column.</p>
      <div className="aid-scroll"><table aria-label="Native scan by channel">
        <thead><tr><th>Channel</th><th>Edge IF (MHz)</th><th>ID IF (MHz)</th><th>Edge visits with a pilot</th>
          <th>Receiver windows with a pilot / valid</th><th>ID visits</th><th>Measured ID frame starts</th>
          <th>Held-out low-15 words</th></tr></thead>
        <tbody>{Object.entries(edge.channels).map(([ch, e]) => <tr key={ch}><th scope="row">{ch}</th>
          <td>{centers(ch, "edge")}</td><td>{centers(ch, "id")}</td>
          <td>{e.passing_physical_visits} / {e.visits}</td><td>{e.passing_receiver_windows} / {e.valid_receiver_windows}</td>
          <td>{id.by_channel[ch]?.id_visits ?? "—"}</td><td>{id.by_channel[ch]?.measured_starts ?? "—"}</td>
          <td>{id.candidates.filter(c => c.ch === Number(ch) && c.heldout_visits > 0).map(c => c.word).join(", ") || "None"}</td>
        </tr>)}</tbody>
      </table></div>
    </section>
    <section><h3>Repeated RF words</h3>
      <p>Each word contains the low 15 bits. Independent catalog association would be needed to name the spacecraft.
        Both receiver lanes from a visit stay together in the random split. The wrong-symbol control produced {id.wrong_heldout_candidate_count} held-out matches.</p>
      {id.candidates.length ? <div className="aid-scroll"><table aria-label="Low-15 candidate evidence">
        <thead><tr><th>Channel</th><th>Low-15 word</th><th>Repeat visits</th><th>Discovery visits</th>
          <th>Held-out visits</th><th>Most measured starts in a witness</th><th>Evidence</th></tr></thead>
        <tbody>{id.candidates.map(c => <tr key={`${c.ch}-${c.word}`}><td>{c.ch}</td><th scope="row">{c.word}</th>
          <td>{c.visits}</td><td>{c.discovery_visits}</td><td>{c.heldout_visits}</td><td>{c.peak_measured}</td>
          <td>{c.heldout_visits ? <details><summary>Held-out match</summary>
            <small>Visit numbers {c.heldout_visit_numbers.join(", ")}</small></details> : "Repeat only"}</td>
        </tr>)}</tbody>
      </table></div> : <p>No qualifying repeated candidate.</p>}
    </section>
    {!!evidence.edge_id_yield?.length && <section><h3>ID frame starts after an edge visit</h3>
      <p>Each pair follows one receiver from an edge visit to the next ID visit on the same channel.
        The denominator counts pairs with usable IQ on both visits.</p>
      <div className="aid-scroll"><table aria-label="ID frame starts after matched and quiet edges">
        <thead><tr><th>Channel</th><th>Preceding edge</th><th>Usable pairs</th>
          <th>Pairs with a measured ID start</th><th>Pairs with at least four measured ID starts</th></tr></thead>
        <tbody>{evidence.edge_id_yield.map(r => <tr key={`${r.channel}-${r.edge}`}>
          <th scope="row">{r.channel}</th><td>{r.edge}</td><td>{r.usable_pairs}</td>
          <td>{r.measured}</td><td>{r.four_starts}{r.usable_pairs > 0 && ` (${(100*r.four_starts/r.usable_pairs).toFixed(2)}%)`}</td>
        </tr>)}</tbody>
      </table></div>
    </section>}
    <section><h3>Capture timing and quality</h3>
      <p>{timing.span_s.toFixed(2)} s elapsed · {(100 * timing.retained_science_duty).toFixed(1)}% retained IQ ·
        {" "}{timing.same_target_revisit_ms.id.median?.toFixed(2) ?? "—"} ms median same-channel ID revisit ·
        {" "}{timing.all_adjacent_end_to_start_gap_ms.median?.toFixed(2) ?? "—"} ms median gap between windows</p>
      <p>{terminal.skipped} skipped · {terminal.invalid} invalid · {terminal.cancelled} cancelled
        {timing.per_target && ` · ${targets.reduce((n, t) => n + t.clipped_physical, 0)} clipped physical windows`}
        {timing.clipped_components != null && ` · ${timing.clipped_components} clipped I/Q components`}
        {timing.out_of_range_components != null && ` · ${timing.out_of_range_components} out-of-range I/Q components`}</p>
    </section>
  </>;
}
