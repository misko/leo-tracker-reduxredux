// Score X(t) = Xmid + Vx*t against binary64 coordinate-bit soft measurements.
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <limits>
#include <omp.h>

namespace {
constexpr int arms = 4;
constexpr int quarters = 4;
constexpr int fits = quarters + 1;
constexpr int tile_size = 64;
constexpr int byte_values = 256;
static_assert(sizeof(double) == sizeof(std::uint64_t)
              && std::numeric_limits<double>::is_iec559);
}

// The caller supplies finite inputs, n_bins > 0, and quarter labels 0 through 3.
// lut[j, byte, value, arm] sums the contributions of the retained bits of that byte.
// Grouping nearby X candidates keeps each frame's small lookup tables in cache.
extern "C" void scan(int n, int nv, int nx, double xmin, double dx,
                     const double* t, const int* fold, const double* velocities,
                     const double* lut, int* x_indices, double* sums,
                     int n_bins, double* profile) {
    const int workers = std::max(1, std::min({6, nv, omp_get_max_threads()}));
    const double empty = -std::numeric_limits<double>::infinity();
    #pragma omp parallel for num_threads(workers) schedule(static)
    for (int iv = 0; iv < nv; ++iv) {
        int* indices = x_indices + static_cast<std::size_t>(iv) * fits * arms;
        double* best = sums + static_cast<std::size_t>(iv) * fits * arms;
        double* bins = profile + static_cast<std::size_t>(iv) * n_bins * arms;
        std::fill_n(indices, fits * arms, -1);
        std::fill_n(best, fits * arms, empty);
        std::fill_n(bins, static_cast<std::size_t>(n_bins) * arms, empty);
        for (int base = 0; base < nx; base += tile_size) {
            const int count = std::min(tile_size, nx - base);
            double xmid[tile_size];
            for (int i = 0; i < count; ++i) xmid[i] = xmin + (base + i) * dx;
            alignas(32) double partial[quarters][tile_size][arms] = {};
            for (int j = 0; j < n; ++j) {
                const double shift = velocities[iv] * t[j];
                const double* frame = lut + static_cast<std::size_t>(j) * 4 * byte_values * arms;
                auto& group = partial[fold[j]];
                for (int i = 0; i < count; ++i) {
                    const double x = xmid[i] + shift;
                    std::uint64_t bits;
                    std::memcpy(&bits, &x, sizeof(bits));
                    const double* b0 = frame + ((bits >> 32) & 255u) * arms;
                    const double* b1 = frame + (byte_values + ((bits >> 40) & 255u)) * arms;
                    const double* b2 = frame + (2 * byte_values + ((bits >> 48) & 255u)) * arms;
                    const double* b3 = frame + (3 * byte_values + (bits >> 56)) * arms;
                    for (int a = 0; a < arms; ++a)
                        group[i][a] += b0[a] + b1[a] + b2[a] + b3[a];
                }
            }
            for (int i = 0; i < count; ++i) {
                const int ix = base + i;
                const auto bin = static_cast<std::int64_t>(ix) * n_bins / nx;
                for (int a = 0; a < arms; ++a) {
                    const double q0 = partial[0][i][a], q1 = partial[1][i][a];
                    const double q2 = partial[2][i][a], q3 = partial[3][i][a];
                    // The held-out observations do not participate even in training arithmetic.
                    const double values[fits] = {q1 + q2 + q3, q0 + q2 + q3,
                                                 q0 + q1 + q3, q0 + q1 + q2,
                                                 q0 + q1 + q2 + q3};
                    for (int k = 0; k < fits; ++k) {
                        const int offset = k * arms + a;
                        // Increasing index and a strict comparison choose the first tied maximum.
                        if (values[k] > best[offset]) {
                            best[offset] = values[k];
                            indices[offset] = ix;
                        }
                    }
                    bins[bin * arms + a] = std::max(bins[bin * arms + a], values[quarters]);
                }
            }
        }
    }
}
