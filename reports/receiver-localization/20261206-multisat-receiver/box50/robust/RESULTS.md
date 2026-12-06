# What happens when the receiver estimate is the strongest RF fit inside the box?

Choosing the highest-scoring point in a 50 × 50 km search box put the one-satellite Student fit on the perimeter in **98.7%** of trials. A corner was selected in **77.1%**. The median density at the preferred point was only **1.18 times** the density at the center, with receiver offset and drift reoptimized at each point. A weak slope across a small box can move the mathematical maximum all the way to the boundary. The locations surrounding the center can still carry substantial probability.

![Receiver position error, fraction on an edge and ratio of peak to center score](box-modes.png)

| Distinct emitters | Bounded Student median / P90 error | Bounded Gaussian median / P90 error | Student on an edge | Student exactly at a corner | Student closer than choosing the center | Median Student peak / center density |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 36.8 / 52.8 km | 37.1 / 53.0 km | 98.7% | 77.1% | 17.0% | 1.18× |
| 2 | 32.3 / 50.5 km | 34.9 / 51.5 km | 95.7% | 55.3% | 24.5% | 1.52× |
| 4 | 27.6 / 47.4 km | 31.6 / 50.3 km | 85.0% | 36.6% | 30.4% | 2.22× |
| 8 | 21.1 / 42.2 km | 28.0 / 48.9 km | 70.8% | 18.9% | 43.2% | 3.37× |
| 16 | 16.3 / 32.4 km | 25.1 / 46.6 km | 52.6% | 9.0% | 56.6% | 6.15× |

A box center used without RF gives **20.0 km median**, **27.3 km P90** and **20.4 km RMS** over the same 2,048 random offsets. The sixteen-satellite bounded Student mode beats the center in median error, while its P90 and RMS (20.8 km) remain larger. Before introducing the box, the same sixteen-satellite joint mode had 22.4 km median and 45.6 km P90. Each comparison uses WGS84 geodesic error for both local and global estimates. [All point fits](box-modes.csv) · [Summary and individual improvement rates](box-modes-summary.json) · [Profile-density ratios](peak-over-center.json)

## Statistical interpretation and verification

The solver maximizes the product of RF residual likelihoods, horizon factors, and the two clock priors over all points inside the known box. It profiles a shared offset of standard deviation 299.792458 m/s and drift of standard deviation 5 m/s². It uses exactly the conditional satellite states, paired observations, Student degrees of freedom and empirical Gaussian covariance from the [previous joint-mode comparison](../../alias/RESULTS.md). Each nuisance parameter and the position are fitted simultaneously. A posterior-mean location, which integrates the likelihood across the box and averages plausible positions, answers a different estimation question. A profile-density ratio alone does not specify the probability of an area.

Search includes all four edges and corners. A full 9 × 9 inclusive grid seeds two separated modes. Each is refined three times with fourfold finer spacing. Final spacing is 97.7 m. An independent Vincenty WGS84 direct geodesic reconstructed the 2,048 true sites from their saved box offsets with maximum discrepancy below a micrometer. A 32-sequence subset balanced across all eight repeats doubled the initial grid density, doubled the number of starts and used 60 clock iterations in place of 25. Across five prefixes the largest movement of any fitted point was 155 m for the Student and 110 m for the Gaussian. Exact arcs from the fitted sites to truth use PROJ's WGS84 inverse geodesic. [Search stability](convergence.json) · [Search implementation](box_mode.cpp) · [Driver](box_modes.py)

Reproduce from the tracker Python environment. Compile `box_mode.cpp` as a shared object named `bounded.so` with C++17, optimization and position-independent code. Link the global study's `alias/robust.so` and include its directory in the runtime library search path. Run `box_modes.py`, then `box_modes.py --fine`, `box_modes.py --summary`, and `plot_modes.py`. The inputs are archived simulations and calibration data from one rooftop.
