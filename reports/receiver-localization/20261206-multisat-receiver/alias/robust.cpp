// Evaluate a weighted branch likelihood for a batch of WGS84 trial receivers.
#include <algorithm>
#include <array>
#include <cmath>
#include <limits>

using Vec = std::array<double, 3>;
static inline double dot(Vec a, Vec b) {
    return a[0]*b[0] + a[1]*b[1] + a[2]*b[2];
}

extern "C" void robust(int ngrid, int visits, int branches, int mode, int maxit,
    double nu, double bias_precision, const double* scatter, const double* surface, const double* normal,
    const double* states, const double* weights, const double* time,
    const double* obs, double* scores) {
    const double det = scatter[0]*scatter[3] - scatter[1]*scatter[2];
    const double A = scatter[3]/det, B = -scatter[1]/det, C = scatter[0]/det;
    for (int j=0; j<ngrid; ++j) {
        double y[16][6], z[16][6], logw[16][6], init[16];
        Vec r = {surface[j*3],surface[j*3+1],surface[j*3+2]};
        Vec u = {normal[j*3],normal[j*3+1],normal[j*3+2]};
        for (int i=0; i<visits; ++i) {
            double topw = -std::numeric_limits<double>::infinity();
            for (int k=0; k<branches; ++k) {
                const int offset = i*branches + k;
                const double wt = weights[offset];
                if (wt <= 0) { logw[i][k] = -INFINITY; continue; }
                const double* s = states+9*offset;
                Vec sep = {s[0]-r[0],s[1]-r[1],s[2]-r[2]};
                Vec v = {s[3],s[4],s[5]}, a = {s[6],s[7],s[8]};
                const double d = std::sqrt(dot(sep,sep));
                const double g = dot(sep,v)/d;
                const double h = (dot(sep,a) + dot(v,v) - g*g)/d;
                const double clearance = dot(sep,u);
                // 0.1% residual visibility floor models an erroneous trajectory.
                const double vis = .001+.999*.5*std::erfc(-clearance/7071.067811865475);
                logw[i][k] = std::log(wt*vis);
                y[i][k] = obs[2*i]-g;
                z[i][k] = obs[2*i+1]-h;
                if (logw[i][k]>topw) {
                    topw=logw[i][k];
                    init[i]=y[i][k]+B/A*z[i][k];
                }
            }
        }
        std::sort(init, init+visits);
        double bias = .5*(init[(visits-1)/2]+init[visits/2]), drift=0;
        bool last = false;
        for (int it=0; it<=maxit; ++it) {
            double aa=bias_precision, bb=0, cc=.04, h0=0, h1=0;
            double val=-.02*drift*drift-.5*bias_precision*bias*bias;
            for (int i=0; i<visits; ++i) {
                double l[6], alpha[6], m = -INFINITY;
                for (int k=0; k<branches; ++k) {
                    if (!std::isfinite(logw[i][k])) { l[k]=-INFINITY; continue; }
                    const double f=y[i][k]-bias-time[i]*drift;
                    const double s=z[i][k]-drift;
                    const double q = A*f*f+2*B*f*s+C*s*s;
                    l[k] = logw[i][k]-(mode==0 ? .5*q : .5*(2+nu)*std::log1p(q/nu));
                    alpha[k] = mode==0 ? 1. : (2+nu)/(nu+q);
                    m=std::max(m,l[k]);
                }
                double total=0, resp[6];
                for (int k=0; k<branches; ++k) {
                    resp[k]=branches==1 ? 1. : std::exp(l[k]-m);
                    total+=resp[k];
                }
                val+=m+std::log(total);
                if (last || it==maxit) continue;
                for (int k=0; k<branches; ++k) {
                    if (resp[k]==0) continue;
                    const double w=resp[k]/total*alpha[k];
                    const double t=time[i], ay=A*y[i][k]+B*z[i][k], az=B*y[i][k]+C*z[i][k];
                    aa+=w*A;
                    bb+=w*(A*t+B);
                    cc+=w*(A*t*t+2*B*t+C);
                    h0+=w*ay;
                    h1+=w*(t*ay+az);
                }
            }
            if (it==maxit || last) { scores[j]=val; break; }
            const double div=aa*cc-bb*bb;
            const double next_b=(cc*h0-bb*h1)/div;
            const double next_d=(aa*h1-bb*h0)/div;
            last = std::abs(next_b-bias)<.03 && std::abs(next_d-drift)<.001;
            bias=next_b;
            drift=next_d;
        }
    }
}
