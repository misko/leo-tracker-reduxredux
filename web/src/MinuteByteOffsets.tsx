type Starts = Record<"X" | "Y" | "Z", number>;
type Layout = {
  directory_bytes: number;
  delta_bytes: number;
  frames: number;
  axis_start_bytes: Starts;
};
export type ByteOffsets = {
  status?: "available" | "partial" | "unavailable";
  reference_directory_bytes: number;
  nominal_axis_start_bytes: Starts;
  field_start_bit_in_byte: number;
  accepted_clock_frames: number;
  marker_supported_frames: number | null;
  unresolved_frames: number | null;
  layouts: Layout[];
  clocks: {
    clock: number;
    status?: "available" | "unavailable" | "partial";
    accepted_frames: number;
    marker_supported_frames: number | null;
    unresolved_frames: number | null;
    layouts: Layout[];
    frames: {slot: number; directory_bytes: number}[];
  }[];
  held_marker_candidates?: {
    status?: "available" | "unavailable";
    eligible_frames: number | null;
    supported_frames: number | null;
    conflicting_frames: number | null;
    layouts: Layout[];
    clocks: {
      clock: number;
      eligible_frames: number;
      supported_frames: number;
      frames: {slot: number; directory_bytes: number; parities: number[]; marker_signs: number[]}[];
    }[];
  };
};

function DirectoryTable({label, layouts, reference}: {label: string; layouts: Layout[]; reference: number}) {
  return <div className="minute-table-scroll">
    <table aria-label={label}>
      <thead><tr><th>Directory (bytes)</th><th>Shift from D{reference} (bytes)</th>
        <th>X start byte</th><th>Y start byte</th><th>Z start byte</th><th>Clock frames</th></tr></thead>
      <tbody>{layouts.map(layout => <tr key={layout.directory_bytes}>
        <th scope="row">{layout.directory_bytes}</th>
        <td>{layout.delta_bytes > 0 ? "+" : ""}{layout.delta_bytes}</td>
        <td>{layout.axis_start_bytes.X}</td><td>{layout.axis_start_bytes.Y}</td>
        <td>{layout.axis_start_bytes.Z}</td><td>{layout.frames}</td>
      </tr>)}</tbody>
    </table></div>;
}

export function MinuteByteOffsets({offsets}: {offsets: ByteOffsets}) {
  const {nominal_axis_start_bytes: nominal, reference_directory_bytes: reference} = offsets;
  const held = offsets.held_marker_candidates;
  return <section className="minute-motion" aria-label="XYZ byte offsets">
    <h3>XYZ byte offsets</h3>
    <p>The decoder counts bytes from the first byte of the Code 5 directory (byte 0).
      With its assumed {reference}-byte directory, X starts in byte {nominal.X}, Y in {nominal.Y},
      and Z in {nominal.Z}. Each field starts at bit {offsets.field_start_bit_in_byte} of its
      first byte, counting from bit 0 (least significant).</p>
    {offsets.status === "unavailable" ? <p>The full record-marker observations are unavailable for this scan.</p>
      : offsets.status === "partial" ? <p>Full record-marker observations are available for only some clocks.
          Scan-wide counts are unknown.</p>
      : offsets.clocks.length === 0
      ? <p>No frame clock was acquired. The observed offsets are unknown.</p>
      : <p>The full record-marker check supported a directory length on {offsets.marker_supported_frames} of{" "}
          {offsets.accepted_clock_frames} accepted clock frames. Frames with unknown offsets
          {" · "}{offsets.unresolved_frames}</p>}
    {offsets.layouts.length > 0 && <DirectoryTable label="Marker-supported XYZ start bytes"
      layouts={offsets.layouts} reference={reference}/>}
    {offsets.clocks.some(clock => clock.frames.length > 0) && <details>
      <summary>Marker-supported frame slots by clock</summary>
      {offsets.clocks.map(clock => <section key={clock.clock} aria-label={`Byte offsets on clock ${clock.clock}`}>
        <h4>Clock {clock.clock}</h4>
        {clock.status === "unavailable" || clock.marker_supported_frames == null
          ? <p>Full record-marker observations are unavailable for this clock.</p>
          : <p>{clock.marker_supported_frames} of {clock.accepted_frames} frames have a marker-supported
              offset. Frames with unknown offsets{" · "}{clock.unresolved_frames}</p>}
        {clock.frames.length > 0 && <div className="minute-table-scroll">
          <table aria-label={`Frame slots on clock ${clock.clock}`}>
            <thead><tr><th>Frame slot</th><th>Directory (bytes)</th></tr></thead>
            <tbody>{clock.frames.map(frame => <tr key={frame.slot}>
              <th scope="row">{frame.slot}</th><td>{frame.directory_bytes}</td>
            </tr>)}</tbody>
          </table></div>}
      </section>)}
    </details>}
    {held ? <section aria-label="Conditional alternate offsets">
      <h4>Conditional alternate offsets</h4>
      {held.status === "unavailable" ? <p>The held-carrier marker observations are unavailable for this scan.</p>
        : held.eligible_frames ? <p>Markers on held-out carriers supported an alternate directory on{" "}
        {held.supported_frames} of {held.eligible_frames} eligible clock frames.
        Frames with conflicting candidates{" · "}{held.conflicting_frames}</p>
        : <p>No frames were eligible for the held-carrier marker test.</p>}
      {held.layouts.length > 0 && <DirectoryTable label="Conditional XYZ start bytes"
        layouts={held.layouts} reference={reference}/>}
      {Boolean(held.supported_frames) && <details>
        <summary>Conditional frame slots and supporting carriers</summary>
        <div className="minute-table-scroll"><table aria-label="Conditional frame slots">
          <thead><tr><th>Clock</th><th>Frame slot</th><th>Directory (bytes)</th>
            <th>Matching marker signs by carrier parity</th></tr></thead>
          <tbody>{held.clocks.flatMap(clock => clock.frames.map(frame => <tr key={`${clock.clock}-${frame.slot}-${frame.directory_bytes}`}>
            <th scope="row">{clock.clock}</th><td>{frame.slot}</td><td>{frame.directory_bytes}</td>
            <td>{frame.parities.map((p, i) => `${p === 0 ? "Even" : "Odd"} (${frame.marker_signs[i]})`).join(", ")}</td>
          </tr>))}</tbody>
        </table></div>
      </details>}
    </section> : offsets.accepted_clock_frames > 0 && <p>This report has no saved held-carrier
      marker test for alternate offsets.</p>}
  </section>;
}
