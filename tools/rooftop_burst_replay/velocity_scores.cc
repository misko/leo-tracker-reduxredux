// Sum training-frame signed RF projections for each binary64 linear trajectory.
#include <cstdint>
#include <cstring>
#include <limits>

static_assert(sizeof(double) == sizeof(std::uint64_t) && std::numeric_limits<double>::is_iec559);

extern "C" void score_tracks(int nc, int nt, const double* x, const double* v,
                             const double* times, const int* train, const float* table,
                             double* score) {
    for (int c = 0; c < nc; ++c) {
        double sum = 0.0;
        for (int i = 0; i < nt; ++i) {
            const int j = train[i];
            const double position = x[c] + v[c] * times[j];
            std::uint64_t word;
            std::memcpy(&word, &position, sizeof(word));
            const float* row = table + j * 13 * 16;
            // Fraction bits 0..51 inform motion. Sign and exponent anchor position.
            for (int nibble = 0; nibble < 13; ++nibble) {
                sum += row[16 * nibble + (word & 15)];
                word >>= 4;
            }
        }
        score[c] = sum / nt;
    }
}
