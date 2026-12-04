const root = "/reports/fullsamp-fs03";
const figures = [
  ["comparison-overview.png", "Frame starts and additional X/Y readings"],
  ["timing/timing-and-refit.png", "Timing gains and supported X/Y positions"],
  ["confidence/confidence-and-coverage.png", "Held-frame agreement and coverage"],
  ["phase/phase-comparison.png", "Original and adaptive phase readers"],
  ["speed-refit-distributions.png", "Velocity differences for the same candidate orbits"],
  ["speed-distributions.png", "Capture epoch and line-of-sight calibration"],
  ["confidence/public-pass.png", "Prediction accuracy on the labeled public pass"],
] as const;

export function MinuteFs03Benchmark() {
  return <details className="minute-fs02">
    <summary>FS03 benchmark · 477 one-second rooftop recordings</summary>
    <p>Adding quadratic timing to FULLSAMP03 recovered 11,158 frame starts and 84,616
      additional X/Y readings with the original phase reader. The comparison includes
      241 recordings without a frame clock.</p>
    <p><a href={root + "/comparison-by-recording.csv"} download>Per-recording results</a>
      {" · "}<a href={root + "/RESULTS.md"} download>Full study</a></p>
    {figures.map(([name,title]) => <figure key={name}>
      <figcaption>{title} · <a href={root + "/" + name} download
        aria-label={"Download " + title}>Download PNG</a></figcaption>
      <a href={root + "/" + name} aria-label={"Open " + title}>
        <img loading="lazy" src={root + "/" + name} alt={title}/>
      </a>
    </figure>)}
  </details>;
}
