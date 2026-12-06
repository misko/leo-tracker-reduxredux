# Locating a stationary receiver from Starlink RF observations

The **50 × 50 km prior study** reuses 2,048 sets of one-second observations at 256 simulated receivers. Choosing the center of the supplied box gave a median error of 20.0 km. Sixteen distinct emitters reduced that to 13.0 km using a posterior mean with a shared clock and heavy-tailed measurement errors. The receiver landed within 10 km in 33.7% of trials. [Full Markdown report](20261206-multisat-receiver/box50/REPORT.md) · [Point estimates for every sequence](20261206-multisat-receiver/box50/student/estimates.csv)

The worldwide study starts with a prior uniform across the surface of the Earth. The single-second analysis explains the range-rate geometry and the rooftop measurements used to calibrate satellite-state and timing uncertainty. [Worldwide study](20261206-multisat-receiver/REPORT.md) · [One-second study](20261206-single-second-receiver/REPORT.md) · [Analytic derivation](20261206-single-second-receiver/analytic/DERIVATION.md)

The published ALGO08v3 comparison includes the 455-recording field benchmark, six real one-second roof recordings scored against the same regional prior, and fresh 25 km versus 50 km replays on the same ALGO08v3 waveforms. [Comparison with ALGO08v3](comparison/README.md)

## Reproduce the bounded study from the saved observations

From the repository root on Linux, with Python 3.12, a C++17 compiler and GNU Make, run the following. The numerical studies run entirely offline after installing their Python dependencies.

```sh
study=reports/receiver-localization/20261206-multisat-receiver
python3.12 -m venv /tmp/leo-receiver-venv
/tmp/leo-receiver-venv/bin/pip install -r "$study/requirements.txt"
make -C "$study"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
/tmp/leo-receiver-venv/bin/python -m unittest discover -s reports/receiver-localization/tests
/tmp/leo-receiver-venv/bin/python "$study/sky/check_sequences.py"
/tmp/leo-receiver-venv/bin/python "$study/box50/student/study.py" --workers 1 --name replay
```

The last command writes all 10,240 point estimates and the five summary rows as `box50/student/replay.csv` and `replay.json`. The published run used the output name `estimates`. A fresh run can be compared directly with its saved rows. The density integral uses one clock offset and drift across all satellites in each sequence. [Numerical validation and held-site coverage](20261206-multisat-receiver/box50/student/METHOD.md)

The checked-in scenarios include propagated satellite states, rooftop-calibrated residual draws and membership of the geometric sky at every observation. Each original capture's event catalog is identified by hash. Regenerating the historical skies from orbit elements needs the source archive. Regenerating the upstream rooftop fits needs their original artifacts. [Sky generation and membership](20261206-multisat-receiver/sky/README.md) · [Noise calibration](20261206-multisat-receiver/noise/NOISE.md)
