"""Score six one-second rooftop RF fits and the frozen DS30 ALGO08v3 field results.

The prior and score use the same historical region and great-circle metric on both
cohorts. Outputs contain horizontal errors and do not export site coordinates.
"""
import argparse
import csv
import io
import json
from collections import Counter
from pathlib import Path
import subprocess
import sys

import numpy as np
from scipy.special import ndtr

HERE = Path(__file__).resolve().parent
STUDIES = HERE.parents[1]
DS30_REV = 'b231f57109fb8e8479b0b121ac8638e8685054cd'
DS30_DIR = 'reports/ALGO08/v3/ds30-full-successor'
REGION_FILE = 'deploy/gauss/algo08-region.json'
AUDIT_FILE = 'reports/2026_11_21_ds30_full/reference-audit.json'
EARTH_RADIUS_KM = 6371.0088


def frozen(path):
    return subprocess.check_output(['git', '-C', str(HERE), 'show', f'{DS30_REV}:{path}'])


def table(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def chart_to_geographic(center, east, north):
    # The frozen ALGO08v3 regional solver also uses these two scale factors.
    lat, lon = center
    return lat + north / 111.0, lon + east / (111.32 * np.cos(np.radians(lat)))


def distance_km(point, reference):
    lat1, lon1 = np.radians(point)
    lat2, lon2 = np.radians(reference)
    h = np.sin((lat2-lat1)/2)**2 + np.cos(lat1)*np.cos(lat2)*np.sin((lon2-lon1)/2)**2
    return float(2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(np.clip(h, 0, 1))))


def clock_marginal(errors, scatter, df, logstep):
    """Convolve the paired Student error with the finite Gaussian clock at t=0.

    Conditional on gamma precision, these two distributions are Gaussian. All
    normalization factors independent of site, branch and clip cancel on the grid.
    """
    u, v = errors.T
    density = np.zeros_like(u)
    a = df/2
    for x in np.arange(-32., 6., logstep):
        precision = np.exp(x)
        s00 = scatter[0, 0]/precision + 299.792458**2
        s01 = scatter[0, 1]/precision
        s11 = scatter[1, 1]/precision + 5.0**2
        det = s00*s11-s01*s01
        q = (s11*u*u - 2*s01*u*v + s00*v*v)/det
        density += np.exp(a*(x-precision)-q/2)/np.sqrt(det)
    return density


def estimate(rates, candidates, calibration, region, cells, logstep):
    sys.path.insert(0, str(STUDIES/'20261206-single-second-receiver'))
    from map_receiver import candidate_list, geometry, surface

    step = region['width_km']/cells
    axis = (np.arange(cells)+0.5)*step-region['width_km']/2
    e, n = [x.ravel() for x in np.meshgrid(axis, axis)]
    r, up = surface(*chart_to_geographic(region['center'], e, n))
    totals = {}
    points = []
    for record in rates:
        ident = record['recording'], record['clock']
        bank = candidate_list([row for row in candidates if (row['recording'], row['clock']) == ident])
        top = max(range(len(bank)), key=lambda i: bank[i][0])
        measured = np.array([float(record['rate_mps']), float(record['accel_mps2'])])
        offset = np.array(calibration['location'])
        scatter = np.array(calibration['t_scale'])
        df = calibration['df']
        densities = {'top-state': np.zeros(len(e)), 'RF-mixture': np.zeros(len(e)),
                     'top-state-uncentered': np.zeros(len(e))}
        for j,(weight,p,v,a) in enumerate(bank):
            g, h, *_ = geometry(r,p,v,a)
            residual = measured - np.column_stack((g,h))
            clearance = np.sum((p-r)*up,axis=1)
            visible = .001 + .999*ndtr(clearance/5000.)
            density = visible*clock_marginal(residual-offset,scatter,df,logstep)
            densities['RF-mixture'] += weight*density
            if j == top:
                densities['top-state'] = density
                densities['top-state-uncentered'] = visible*clock_marginal(residual,scatter,df,logstep)
        for method,density in densities.items():
            prob = density/density.sum()
            east,north = float(prob@e), float(prob@n)
            points.append((ident[0], method, chart_to_geographic(region['center'],east,north)))
            totals[method] = totals.get(method,np.zeros_like(e))+np.log(prob)
    for method,logp in totals.items():
        p = np.exp(logp-np.max(logp)); p /= p.sum()
        points.append(('all-six-independent-clocks',method,
                       chart_to_geographic(region['center'],float(p@e),float(p@n))))
    return points


def ds30_outcomes(rows):
    installed = [r for r in rows if r['algorithm']=='installed']
    if len(installed)!=455 or len({r['case'] for r in installed})!=455:
        raise ValueError('Frozen DS30 denominator mismatch')
    expected = 'sha256:6cdbac1e8496bfeaf8f3eefb90c936c65829629cc42d04b4a9bab7c6e97cf50f'
    if {r['build_sha256'] for r in installed}!={expected}:
        raise ValueError('Unexpected ALGO08v3 build')
    scored = [r for r in installed if r['outcome']=='complete']
    result = {'assigned':len(installed),'outcomes':dict(Counter(r['outcome'] for r in installed))}
    for arm in ['c0','fitted_c']:
        errors = np.array([float(r[f'{arm}_error_km']) for r in scored])
        hz = np.array([float(r[f'{arm}_rf_rms_hz']) for r in scored])
        result[arm] = {'scored':len(errors),'median_p90_error_km':np.percentile(errors,[50,90]).tolist(),
                       'median_rf_rms_hz':float(np.median(hz)),
                       'within_threshold_counts':{k:int(np.sum(errors<=k)) for k in (1,5,10,20)}}
    delta = np.array([[float(r[f'fitted_c_{k}'])-float(r[f'c0_{k}']) for k in ('error_km','rf_rms_hz')]
                      for r in scored])
    result['fitted_vs_zero_paired'] = {'closer':int(sum(delta[:,0]<0)), 'lower_rf_rms':int(sum(delta[:,1]<0)),
                                       'lower_rf_rms_and_farther':int(sum((delta[:,1]<0)&(delta[:,0]>0)))}
    return result


def score_points(points, fine, reference, center):
    if [p[:2] for p in points] != [p[:2] for p in fine]:
        raise ValueError('Fine-grid outputs did not match coarse-grid keys')
    results = []
    for (rec,method,point), (_,_,fine_point) in zip(points,fine,strict=True):
        results.append(dict(recording=rec,method=method,error_km=distance_km(point,reference),
                            shift_from_center_km=distance_km(point,center),
                            finer_grid_displacement_m=1000*distance_km(point,fine_point)))
    center_error = distance_km(center,reference)
    summary = {}
    for method in dict.fromkeys(p[1] for p in points):
        rows = [r for r in results if r['method']==method and not r['recording'].startswith('all-six')]
        values = np.array([r['error_km'] for r in rows])
        summary[method] = dict(individual_clips=len(values),median_p90_error_km=np.percentile(values,[50,90]).tolist(),
                               closer_than_prior_center=int(sum(values<center_error)),within5=int(sum(values<=5)),
                               within10=int(sum(values<=10)))
    return results, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--studies',type=Path,default=STUDIES,
                        help='Directory containing the two study input trees')
    parser.add_argument('--output',type=Path,default=HERE)
    args = parser.parse_args()
    single = args.studies/'20261206-single-second-receiver'
    multi = args.studies/'20261206-multisat-receiver'
    region = json.loads(frozen(REGION_FILE))
    calibration = json.loads((multi/'noise/summary.json').read_bytes())
    rates = table(single/'rates/rates.csv')
    bank = table(single/'blind-state/candidates.csv')
    training = table(single/'global256/noise-per-spacecraft.csv')
    calib_ids = {(r['recording'],r['clock']) for r in training if r['split']=='calibration'}
    if len(calib_ids)!=66 or any((r['recording'],r['clock']) in calib_ids for r in rates):
        raise ValueError('Calibration/measurement separation check failed')
    if len(rates)!=6 or region['width_km']!=25.0:
        raise ValueError('Unexpected archived offer or test cohort')
    fits = {}
    for width in (25,50):
        offer = dict(region,width_km=width)
        fits[width] = (estimate(rates,bank,calibration,offer,64,.17),
                       estimate(rates,bank,calibration,offer,128,.085))

    # Evaluation references are loaded after all tested RF locations are frozen.
    audit = json.loads(frozen(AUDIT_FILE))
    refs = {tuple(row['reference'][key] for key in ('latitude_deg','longitude_deg'))
            for row in audit['cases']}
    if len(refs)!=1:
        raise ValueError('DS30 operator site changed within study')
    reference = refs.pop()
    center_error = distance_km(region['center'], reference)
    field = ds30_outcomes(csv.DictReader(io.StringIO(frozen(f'{DS30_DIR}/recordings.csv').decode())))
    published = json.loads(frozen(f'{DS30_DIR}/summary.json'))['search_center_comparison']
    np.testing.assert_allclose(center_error,published['center_error_km'],rtol=0,atol=1.e-7)
    durations = [(r['capture_end_utc_ns']-r['capture_start_utc_ns'])/1e9 for r in audit['cases']]
    field['median_archive_capture_span_s'] = float(np.median(durations))
    field['closer_than_prior_center'] = {m: published['fixes'][m]['installed']['closer_than_center']
                                        for m in ('c0','fitted_c')}
    results, full = score_points(*fits[25], reference, region['center'])
    wider_results, wider_full = score_points(*fits[50], reference, region['center'])
    doc = dict(ds30_reference_commit=DS30_REV,prior_width_km=region['width_km'],center_error_km=center_error,
               field_ds30=field,fullsamp07_single_clips=full,
               max_numerical_shift_m=max(r['finer_grid_displacement_m'] for r in results),
               same_center_50km_sensitivity=wider_full,
               max_numerical_shift_50km_m=max(r['finer_grid_displacement_m'] for r in wider_results))
    args.output.mkdir(parents=True,exist_ok=True)
    for name,rows in [('recordings.csv',results),('recordings-50km.csv',wider_results)]:
        with (args.output/name).open('w') as f:
            writer=csv.DictWriter(f,fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
    (args.output/'summary.json').write_text(json.dumps(doc,indent=2)+'\n')


if __name__=='__main__':
    main()
