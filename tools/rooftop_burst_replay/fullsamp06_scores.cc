#include <cmath>
#include <cstdint>
#include <cstring>

// The caller constructs a per-time lookup of the RF score of each possible
// four-bit nibble, including bit-width weights, before scoring trajectories.
extern "C" void joint_axis_scores(
    int nc, int nt, int first_nibble, const double* p, const double* v,
    const double* a, const double* t, const double* t2, const float* table,
    double* output) {
    for (int c = 0; c < nc; ++c) {
        double sum = 0;
        for (int i = 0; i < nt; ++i) {
            const double position = p[c] + v[c]*t[i] + a[c]*t2[i];
            uint64_t bits;
            std::memcpy(&bits, &position, sizeof(bits));
            bits >>= 4*first_nibble;
            const float* lut = table+(256*i)+16*first_nibble;
            float hit = 0;
            for (int nib = first_nibble; nib < 16; ++nib) {
                hit += lut[bits & 15];
                lut += 16;
                bits >>= 4;
            }
            sum += hit;
        }
        output[c] = sum;
    }
}
