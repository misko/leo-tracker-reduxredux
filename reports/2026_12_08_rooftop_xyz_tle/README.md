# December 8 rooftop spacecraft XYZ, orbital predictions and timing

The decoded Starlink broadcast positions agreed better with later orbital elements than the stale public prediction available during the rooftop scan. Across the 34 spacecraft with eligible updates, the median 3-D distance to the later prediction was **1.17 km for broadcast XYZ** and **6.60 km for the pre-scan prediction**. Broadcast XYZ was closer for 30 of 34 spacecraft. This is a retrospective comparison against later elements. The campaign had no independent measurement of absolute position error or unbiased reference ephemeris. [Same-reference comparison by spacecraft](later-reference.csv)

The December 8, 2026 observation window was 04:53–06:04 UTC (December 7, 8:53–10:04 p.m. Pacific) with 60 minutes of active scanning. Qualified bits across successive RF frames were used to reconstruct Earth-centered, Earth-fixed (ECEF) XYZ before looking up catalog identities. SGP4 predictions from Space-Track two-line element sets (TLEs) were converted to the same frame and evaluated at the estimated receive times. The catalog-based association used repeated visits and positional agreement. Partial RF ID evidence corroborated the cohort in aggregate, with no individually confirmed IDs.

## STARLINK-31488

![Eleven STARLINK-31488 broadcast positions and their predominantly along-track separation from the pre-scan TLE](trajectory-example.png)

The figure shows 11 positions from channel 1 against the pre-scan orbit. At visit 82 in batch 034-assisted (04:59:50.262 UTC), changing only the elements moved the prediction past the same decoded XYZ. Positive along-track means XYZ was ahead of the propagated position, using each prediction's instantaneous ECEF velocity.

| Element record | Reference epoch (UTC) | Age at visit | Signed along-track | Perpendicular | 3-D separation from XYZ |
| --- | --- | ---: | ---: | ---: | ---: |
| Pre-scan | Dec 7 22:11:07.826 | 6.81 h | +5.918 km | 0.212 km | 5.921 km |
| Later update | Dec 8 02:52:30.406 | 2.12 h | −0.810 km | 0.070 km | 0.813 km |

The two predictions at that receive time were 6.732 km apart. Over all 11 positions, the median separation from XYZ fell from 5.98 to 0.84 km in 3-D and from 0.222 to 0.122 km perpendicular to motion. [Visit 82 comparison](example-visit.csv) · [Retrospective spacecraft data](retrospective.csv)

Element age is measured from the individual TLE's **reference epoch** to the observation. The pre-scan snapshot was downloaded at 04:03:06 UTC, around 57 minutes before this visit, even though the selected spacecraft's elements were 6.81 hours old. The updated elements had an epoch before the visit but first appeared in the sampled local archive at 11:03:13 UTC, after the scan. The earliest recorded appearance among the 34 selected updates was 08:00 UTC, also after the scan. The archive establishes local availability. Exact upstream publication times are unknown.

## Same-sample replay

![Position separation versus TLE epoch age at capture and in the historical replay](age-vs-position.png)

The archive replay preserved the spacecraft assignments, all RF positions and the original receive times. It changed only the elements, selecting the latest stored catalog before each fixed pre-scan cutoff. The full set had 199 positions for 46 candidates. The close cohort had 133 positions for 32 spacecraft, including five visits accepted at the wider radius. Each spacecraft contributes one median across its visits.

| Median element age | Median 3-D separation | Median perpendicular separation |
| ---: | ---: | ---: |
| 8.45 h | 5.79 km | 0.48 km |
| 26.87 h | 21.97 km | 0.87 km |
| 50.39 h | 59.10 km | 1.52 km |
| 71.12 h | 98.46 km | 2.68 km |
| 92.95 h | 132.40 km | 4.30 km |
| 193.30 h | 391.65 km | 18.07 km |

From 8.45 to 50.39 hours, 3-D separation grew for 30/32 spacecraft and perpendicular separation for 26/32. The median paired increases were 49.67 km and 0.92 km, with 95% spacecraft-bootstrap intervals of 25.59–66.99 km and 0.32–1.94 km. The original selection favors the pre-scan catalog. Comparing two older snapshots (26.87 to 50.39 hours) still increased separation for 30/32 in 3-D and 24/32 perpendicularly, with the original cohort fixed. Individual element revisions can buck the pattern. For STARLINK-31488 a 25.57-hour record fit the same 11 observations better than the 6.81-hour pre-scan record. [Paired replay statistics](historical-paired.csv) · [Replay by spacecraft and snapshot](historical-by-satellite.csv)

At capture, Spearman's rank correlation between age and 3-D separation was 0.32 (95% interval −0.05 to 0.62) in the 32 repeated close associations and 0.55 (0.30 to 0.74) after adding 14 wider candidates. For perpendicular separation the corresponding values were 0.02 (−0.40 to 0.41) and 0.15 (−0.18 to 0.46). The intervals resample whole spacecraft. The 12 km and 30 km association gates select on the outcome, and median element ages differed between the tiers (8.45 and 20.05 hours), limiting interpretation of the pooled correlation. [Pre-scan data by spacecraft](current-by-satellite.csv) · [Correlation and update statistics](age-summary.json)

## Timing check on nearby observations

With the pre-scan elements held fixed, the SGP4 time shift minimizing 3-D separation for visit 82 was +0.806 s. This reduced separation to 0.209 km. The board-to-station bracket was ±0.084 s, leaving 5.305 km at the best allowed endpoint. The bracket comes from capture timing and is conditional on the station clock.

In a separate test within one batch, STARLINK-32432 and STARLINK-32937 were observed 0.696 s apart and required shifts of −1.407 s and −0.326 s using the original elements. The 1.081 s difference rules out one constant station offset as the full explanation for those two residuals. A common shift estimated from the other close spacecraft reduced the held-out median 3-D separation from 5.79 to 3.55 km, so a common component remains plausible. The inferred shifts also absorb orbit phase, RF position error and differences between receive time and the epoch represented by the broadcast XYZ. Neither absolute station UTC during the scan nor the effective XYZ epoch was independently calibrated. [Nearby distinct spacecraft](nearby-clock-pairs.csv) · [Timing statistics](clock-summary.json)

## Retrospective comparison

The update rule held identities, RF positions and times fixed. It selected a newer, closer epoch from revisions first seen after each spacecraft's last matched visit, with closest absolute epoch distance to its median visit as the primary criterion and earlier archive appearance as the tie-breaker. The rule used no position residual. For the 34 available updates, the median absolute epoch distance declined from 12.84 to 1.90 hours, and the median XYZ-to-TLE 3-D separation declined from 6.16 to 1.17 km. Perpendicular separation declined from 0.56 to 0.36 km, improving for 25/34.

Using each later prediction as a common reference, broadcast XYZ was closer than the pre-scan prediction for 21/25 close associations with updates. Seven of the 34 update epochs followed the median observation, allowing later orbit knowledge. For the 27 with earlier epochs, broadcast XYZ was closer for 23/27. Replacing an element set changes the estimated orbit as well as its age. The results describe this position-selected cohort and leave the individual contributions of orbit error, broadcast epoch, RF reconstruction and station UTC unresolved. [Matched updates](retrospective.csv) · [Same-reference comparison](later-reference.csv)
