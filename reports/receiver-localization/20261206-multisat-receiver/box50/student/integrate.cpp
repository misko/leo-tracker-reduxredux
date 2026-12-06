// Finite-clock marginal of a bivariate Student likelihood at a grid of sites.
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>

// Interpolate the smooth power-law kernel in mantissa space. 512 knots per
// octave give <2.3e-6 relative interpolation error at the study exponent.
struct PowerLaw {
    static constexpr int bits=9, bins=1<<bits, octaves=48;
    std::vector<double> tab;
    double exponent;
    explicit PowerLaw(double power):tab(octaves*bins+1),exponent(power) {
        for(int j=0;j<=octaves*bins;j++)
            tab[j]=std::pow(std::ldexp(1.+double(j%bins)/bins,j/bins),-power);
    }
    inline double operator()(double x) const {
        std::uint64_t k;
        std::memcpy(&k,&x,sizeof(k));
        constexpr int shift=52-bits;
        const int i=int(k>>shift)-1023*bins;
        if(i<0 || i>=octaves*bins) return std::pow(x,-exponent);
        double w=double(k&((1ULL<<shift)-1))*(1./(1ULL<<shift));
        return tab[i]+w*(tab[i+1]-tab[i]);
    }
};

extern "C" void integrate(int sites,int nb,int nd,double bs,double ds,double nu,
                  const double *scatter,const double *times,const double *errors,double *out) {
    double det=scatter[0]*scatter[3]-scatter[1]*scatter[2];
    double A=scatter[3]/det/nu, B_over_A=-scatter[1]/scatter[3];
    double C_cond=1./scatter[3]/nu;
    PowerLaw kernel((nu+2.)/2.);
    std::vector<double> bias(nb), drift(nd), bw(nb), dw(nd);
    for(int i=0;i<nb;i++){bias[i]=(i-(nb-1)*.5)*bs;
        bw[i]=std::exp(-.5*std::pow(bias[i]/299.792458,2))*((i==0||i+1==nb)?.5:1.);}
    for(int j=0;j<nd;j++){drift[j]=(j-(nd-1)*.5)*ds;
        dw[j]=std::exp(-.5*std::pow(drift[j]/5.,2))*((j==0||j+1==nd)?.5:1.);}
    std::vector<double> current(nb);
    for(int c=0;c<sites;c++){
        const double *e=errors+32*c;
        std::array<double,5> sum{};
        for(int j=0;j<nd;j++){
            std::copy(bw.begin(),bw.end(),current.begin());
            int next=0;
            for(int i=0;i<16;i++){
                double r2=e[2*i+1]-drift[j];
                double center=e[2*i]-times[i]*drift[j]+B_over_A*r2;
                double lo=1.+C_cond*r2*r2;
                for(int k=0;k<nb;k++){
                    double delta=bias[k]-center;
                    current[k]*=kernel(lo+A*delta*delta);
                }
                if(i+1==(1<<next)){
                    double row=0.;
                    for(double w:current) row+=w;
                    sum[next++]+=dw[j]*row;
                }
            }
        }
        for(int k=0;k<5;k++) out[5*c+k]=std::log(sum[k]*bs*ds);
    }
}
