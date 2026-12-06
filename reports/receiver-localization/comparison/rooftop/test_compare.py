"""Independent numerical controls for the rooftop matched-region comparison."""
import numpy as np

from compare import chart_to_geographic, clock_marginal, distance_km


def test_clock_marginal_matches_physical_bias_drift_integral():
    scatter = np.array([[13168.13,216.44],[216.44,24.269]])
    df = 1.3983
    residuals = np.array([[0.,0.],[100.,5.],[-350.,-28.],[950.,15.]])
    bias, drift = np.meshgrid(np.linspace(-2400,2400,481),np.linspace(-40,40,241))
    clock = np.exp(-.5*((bias/299.792458)**2+(drift/5.)**2))
    inv = np.linalg.inv(scatter)
    expected = []
    for g,h in residuals:
        x,y = g-bias,h-drift
        q = inv[0,0]*x*x+2*inv[0,1]*x*y+inv[1,1]*y*y
        expected.append(np.sum(clock*(1+q/df)**(-(df+2)/2)))
    actual = clock_marginal(residuals,scatter,df,.17)
    np.testing.assert_allclose(actual/actual[0],np.array(expected)/expected[0],rtol=1e-6)


def test_chart_origin_and_signed_axes():
    center = (31.,-106.)
    origin = chart_to_geographic(center,0.,0.)
    north,east = chart_to_geographic(center,0.,1.),chart_to_geographic(center,1.,0.)
    assert distance_km(center,origin) == 0.
    assert north[1] == center[1] and east[0] == center[0]
    np.testing.assert_allclose([distance_km(center,north),distance_km(center,east)], 1., atol=.002)
