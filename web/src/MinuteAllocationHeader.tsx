export type AllocationHeader = {
  strict:number; eligible:number; tested:number; structural_only:number; supported_words:number;
  ambiguous:number; vetoed:number; control_hits:Record<string,number>; artifact:string; plot?:string;
};

export type HeaderFragments = {
  tested_frames:number; frames_with_bits:number; bits:number; complete_bytes:number;
  vetoed_blocks:number; artifact:string; plot?:string;
};

const placements: Record<string,string> = {
  target:"Target", following_symbol:"Following symbol", plus2:"+2 resources", minus2:"−2 resources",
  inverted:"Inverted polarity", displaced_342us:"342 µs displacement", displaced_620us:"620 µs displacement",
};

export function AllocationHeaderResult({header,fragments,clock,artifactBase,artifacts}:{
  header:AllocationHeader; fragments?:HeaderFragments; clock:number; artifactBase:string; artifacts:{name:string}[];
}) {
  const link = (name:string|undefined, title:string) => name && artifacts.some(a=>a.name===name)
    ? <p><a href={`${artifactBase}/${encodeURIComponent(name)}`}>{title}</a></p> : null;
  return <section aria-label={`Later allocation header for clock ${clock}`}>
    <h4>Later allocation header</h4>
    <p><strong>{header.supported_words} supported four-byte words</strong> from {header.tested} tested frames.
      {" "}{header.structural_only} other frames showed header structure on one held generator.
      Three reciprocal generator checks must select identical bytes to support a word. The rooftop receiver has no full-header CRC for these decisions.</p>
    <p>{header.strict} strict starts · {header.eligible} with a matched timing plan · {header.tested} with clean later-symbol apertures
      {" · "}{header.ambiguous} ambiguous · {header.vetoed} withheld by controls.</p>
    <details><summary>Later header controls</summary>
      <table aria-label={`Clock ${clock} later header controls`}><thead><tr><th>Timing</th><th>Waveform</th><th>Frames with a hit</th></tr></thead>
        <tbody>{Object.entries(header.control_hits).map(([key,count])=>{
          const [time,arm]=key.split("/");
          return <tr key={key}><th scope="row">{placements[time] || time}</th><td>{placements[arm] || arm}</td><td>{count}</td></tr>;
        })}</tbody></table>
    </details>
    {link(header.artifact, `Clock ${clock} header words, masks and generator checks`)}
    {link(header.plot, `Clock ${clock} supported header bits by frame`)}
    {fragments && <section aria-label={`Additional later-header bits for clock ${clock}`}>
      <h5>Additional header bits</h5>
      <p><strong>{fragments.bits} additional bit observations</strong> in {fragments.frames_with_bits} of {fragments.tested_frames} eligible frames, including {fragments.complete_bytes} complete bytes.
        {" "}Each bit passed three held-generator checks in a separate block from the one used to locate the header.
        {" "}{fragments.vetoed_blocks} candidate blocks were withheld by controls.</p>
      {link(fragments.artifact, `Clock ${clock} additional header masks and byte offsets`)}
      {link(fragments.plot, `Clock ${clock} additional header bit plot`)}
    </section>}
  </section>;
}
