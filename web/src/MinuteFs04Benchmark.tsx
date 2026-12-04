const root = "/reports/fullsamp-fs04";
const figures = [
  ["distributions.png", "Additional XYZ signs per recording"],
  ["gains-by-bit.png", "Gains and losses at each XYZ bit position"],
  ["known-words-and-rooftop-controls.png", "Known coordinates and displaced rooftop controls"],
] as const;

export function MinuteFs04Benchmark() {
  return <details className="minute-fs02">
    <summary>FS04 benchmark · 936 one-second rooftop recordings</summary>
    <p>Upper-bit window fusion added position-sign estimates in 416 of the 427 recordings
      with a clock. The median gain was 399 frame-bit readings among those 427 recordings,
      and zero across all 936. On the public reference, 2,143 additional signs agreed
      with known coordinates and none disagreed.</p>
    <p><a href={root + "/candidate-scorecard.csv"} download>Download the candidate scorecard</a></p>
    {figures.map(([file, title]) => <figure key={file}>
      <figcaption>{title} · <a href={root + "/" + file} download={file}
        aria-label={"Download " + title}>Download PNG</a></figcaption>
      <a href={root + "/" + file} aria-label={"Open " + title}>
        <img loading="lazy" src={root + "/" + file} alt={title}/>
      </a>
    </figure>)}
  </details>;
}
