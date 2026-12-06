#include <algorithm>
#include <cmath>
#include <limits>

// State rows: p,v,a, observation pair, elapsed time, source-state covariance
// projected onto six square-root columns, then da/dp. All Cartesian states ECEF.
extern "C" void score(int count, const double *sites, const double *states,
                      const double *rf, double sb, double sd, bool sky_only,
                      double *result) {
    constexpr double w = 7.292115e-5;
    const double inf = std::numeric_limits<double>::infinity();
    std::fill(result, result + count*5, -inf);
    for (int j=0;j<count;++j) {
        const double *r = sites+j*6, *up=r+3;
        double k00=1/(sb*sb), k01=0, k11=1/(sd*sd), q0=0,q1=0,sq=0,ld=0,vis=0;
        int out=0;
        for (int i=0;i<16;++i) {
            const double *p=states+57*i,*v=p+3,*a=p+6,*L=p+12,*ap=L+36;
            double u[3],d2=0,vertical=0,proj_var=0;
            for(int k=0;k<3;++k){u[k]=p[k]-r[k]; d2+=u[k]*u[k]; vertical+=up[k]*u[k];}
            for(int k=0;k<6;++k){double x=up[0]*L[k]+up[1]*L[k+6]+up[2]*L[k+12];proj_var+=x*x;}
            double z=vertical/std::sqrt(proj_var+500.*500.);
            if(z < -10) break; // per-observation visibility probability < 8e-24
            if(z < 8) vis+=std::log(0.5*std::erfc(-z*0.7071067811865475));
            if(!sky_only) {
                double d=std::sqrt(d2),g=0,an=0,vsq=0,tv[3],jg[6],jh[6];
                for(int k=0;k<3;++k){u[k]/=d;g+=u[k]*v[k];an+=u[k]*a[k];}
                for(int k=0;k<3;++k){tv[k]=v[k]-g*u[k];vsq+=tv[k]*tv[k];}
                for(int k=0;k<3;++k){
                    jg[k]=tv[k]/d; jg[k+3]=u[k];
                    jh[k]=(a[k]-an*u[k])/d-(2*g*tv[k]+vsq*u[k])/d2;
                    for(int l=0;l<3;++l) jh[k]+=u[l]*ap[3*l+k];
                    jh[k+3]=2*jg[k];
                }
                jh[3]-=2*w*u[1]; jh[4]+=2*w*u[0];
                double v00=rf[0],v01=rf[1],v11=rf[3];
                for(int k=0;k<6;++k) {
                    double x=0,y=0;
                    for(int l=0;l<6;++l){x+=jg[l]*L[l*6+k];y+=jh[l]*L[l*6+k];}
                    v00+=x*x;v01+=x*y;v11+=y*y;
                }
                const double det=v00*v11-v01*v01;
                const double A=v11/det,B=-v01/det,C=v00/det,t=p[11];
                const double e0=p[9]-g,e1=p[10]-an-vsq/d;
                const double u0=A*e0+B*e1,u1=B*e0+C*e1;
                sq+=e0*u0+e1*u1; ld+=std::log(det);
                k00+=A;k01+=A*t+B;k11+=A*t*t+2*B*t+C;
                q0+=u0;q1+=t*u0+u1;
            }
            if(i+1==(1<<out)){
                const double det=k00*k11-k01*k01;
                const double fitted=(k11*q0*q0-2*k01*q0*q1+k00*q1*q1)/det;
                result[5*j+out]=sky_only ? vis : vis-0.5*(sq-fitted+ld+std::log(det));
                ++out;
            }
        }
    }
}
