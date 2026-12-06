// Bounded position search, reusing the same archived profile likelihood as the global modes.
#include <algorithm>
#include <array>
#include <cmath>
#include <vector>

extern "C" void robust(int,int,int,int,int,double,double,const double*,const double*,const double*,
                       const double*,const double*,const double*,const double*,double*);
namespace {
constexpr double pi = 3.14159265358979323846;
constexpr double rad = pi/180.;
constexpr double a = 6378137., f = 1./298.257223563, b = a*(1-f);

struct Site {
    double east,north,lat,lon,score;
};

// Vincenty's direct WGS84 geodesic. East/north are components of the departure tangent.
Site destination(double lat0,double lon0,double east,double north) {
    double length=std::hypot(east,north)*1000.;
    if (length==0) return {east,north,lat0,lon0,0};
    double phi=lat0*rad, reduced=std::atan2((1-f)*std::sin(phi),std::cos(phi));
    double ss=std::sin(reduced),cs=std::cos(reduced),az=std::atan2(east,north);
    double ca=std::cos(az),sa=std::sin(az),sin_alpha=cs*sa, c2=1-sin_alpha*sin_alpha;
    double u2=c2*(a*a-b*b)/(b*b);
    double aa=1+u2/16384*(4096+u2*(-768+u2*(320-175*u2)));
    double bb=u2/1024*(256+u2*(-128+u2*(74-47*u2)));
    double sig1=std::atan2(ss,cs*ca), base=length/(b*aa),sig=base;
    for(int i=0;i<7;++i) {
        double two=std::cos(2*sig1+sig),s=std::sin(sig),c=std::cos(sig);
        double d=bb*s*(two+bb/4*(c*(-1+2*two*two)-bb/6*two*(-3+4*s*s)*(-3+4*two*two)));
        double next=base+d;
        if(std::abs(next-sig)<1e-15){sig=next;break;}
        sig=next;
    }
    double two=std::cos(2*sig1+sig),s=std::sin(sig),c=std::cos(sig);
    double tmp=ss*s-cs*c*ca;
    double lat=std::atan2(ss*c+cs*s*ca,(1-f)*std::hypot(sin_alpha,tmp))/rad;
    double lam=std::atan2(s*sa,cs*c-ss*s*ca);
    double cc=f/16*c2*(4+f*(4-3*c2));
    double lon=lon0+(lam-(1-cc)*f*sin_alpha*(sig+cc*s*(two+cc*c*(-1+2*two*two))))/rad;
    return {east,north,lat,std::remainder(lon,360.),0};
}
using XY=std::array<double,2>;
void unique(std::vector<XY> &vec) {
    std::sort(vec.begin(),vec.end());
    vec.erase(std::unique(vec.begin(),vec.end()),vec.end());
}
}

extern "C" void direct_box(double lat0,double lon0,double east,double north,double *out){
    Site s=destination(lat0,lon0,east,north);
    out[0]=s.lat;out[1]=s.lon;
}

extern "C" void bounded_mode(double lat0,double lon0,int visits,int student,int divisions,
        int nseeds,int iterations,const double *scatter,double nu,const double *states,
        const double *times,const double *observ,double *out) {
    constexpr double limit=25., bias_sd=299.792458, flatten=1-f;
    auto evaluate=[&](std::vector<XY> &coordinates) {
        unique(coordinates);
        std::vector<Site> sites;
        std::vector<double> pos(3*coordinates.size()),normal(pos.size()),score(coordinates.size());
        for(size_t k=0;k<coordinates.size();++k) {
            Site site=destination(lat0,lon0,coordinates[k][0],coordinates[k][1]);
            sites.push_back(site);
            double la=site.lat*rad, lo=site.lon*rad;
            double c=std::cos(la), s=std::sin(la), r=a/std::sqrt(1-(1-flatten*flatten)*s*s);
            normal[k*3]=c*std::cos(lo); normal[k*3+1]=c*std::sin(lo); normal[k*3+2]=s;
            pos[k*3]=r*normal[k*3];pos[k*3+1]=r*normal[k*3+1];pos[k*3+2]=r*flatten*flatten*s;
        }
        double weights[16];
        std::fill(weights,weights+visits,1.);
        robust(sites.size(),visits,1,student,iterations,nu,1/(bias_sd*bias_sd),scatter,
               pos.data(),normal.data(),states,weights,times,observ,score.data());
        for(size_t k=0;k<sites.size();++k) sites[k].score=score[k];
        std::sort(sites.begin(),sites.end(),[](auto x,auto y){return x.score>y.score;});
        return sites;
    };
    double prev=50./divisions;
    std::vector<XY> coords;
    for(int i=0;i<=divisions;++i)
        for(int j=0;j<=divisions;++j)
            coords.push_back({-limit+i*prev,-limit+j*prev});
    auto scores=evaluate(coords);
    for(int refinement=0;refinement<3;++refinement) {
        std::vector<Site> seeds;
        for(auto site:scores){
            bool keep=std::none_of(seeds.begin(),seeds.end(),[&](auto seed){
                return std::hypot(seed.east-site.east,seed.north-site.north)<1.5*prev;
            });
            if(keep){seeds.push_back(site);if((int)seeds.size()==nseeds)break;}
        }
        double step=prev/4.;
        coords.clear();
        for(auto seed:seeds)
            for(int i=-4;i<=4;++i)
                for(int j=-4;j<=4;++j)
                    coords.push_back({std::clamp(seed.east+i*step,-limit,limit),
                                      std::clamp(seed.north+j*step,-limit,limit)});
        scores=evaluate(coords);
        prev=step;
    }
    Site best=scores.front();
    out[0]=best.east;out[1]=best.north;out[2]=best.lat;out[3]=best.lon;out[4]=best.score;
}
