// Sum training-frame signed RF projections for each binary64 linear trajectory.
#include <cstdint>
#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <vector>

static_assert(sizeof(double) == sizeof(std::uint64_t) && std::numeric_limits<double>::is_iec559);

// Evaluate the one-second position grid at fixed jerk. At each spatial
// resolution the caller supplies at most five adjacent fraction-bit indices.
extern "C" void step_trajectory(int degree, const double* times, const double* evidence,
                                int n, int low, int high, double step, double* state) {
    const unsigned patterns = 1U << (high - low + 1);
    std::vector<float> lookup(static_cast<std::size_t>(n) * patterns);
    std::vector<double> quadratic(n), cubic(n);
    for (int i = 0; i < n; ++i) {
        const double t = times[i];
        quadratic[i] = 0.5 * t * t;
        cubic[i] = (state[3] / 6) * t * t * t;
        for (unsigned pattern = 0; pattern < patterns; ++pattern) {
            double score = 0;
            for (int b = low; b <= high; ++b) {
                score += (pattern >> (b - low) & 1 ? -1 : 1) * evidence[64 * i + b];
            }
            lookup[static_cast<std::size_t>(i) * patterns + pattern] = static_cast<float>(score);
        }
    }
    double best = -std::numeric_limits<double>::infinity();
    int distance = std::numeric_limits<int>::max();
    double winner[3] = {state[0], state[1], state[2]};
    const int accel_steps = degree == 1 ? 0 : 4;
    for (int ix = -4; ix <= 4; ++ix) {
        for (int iv = -4; iv <= 4; ++iv) {
            for (int ia = -accel_steps; ia <= accel_steps; ++ia) {
                const double x = state[0] + ix * step;
                const double v = state[1] + iv * (2 * step);
                const double a = state[2] + ia * (8 * step);
                if (std::abs(x) > 8000000 || std::abs(v) > 8000 || std::abs(a) > 12) continue;
                double score = 0;
                for (int i = 0; i < n; ++i) {
                    const double position = x + (v * times[i] + a * quadratic[i] + cubic[i]);
                    std::uint64_t word;
                    std::memcpy(&word, &position, sizeof(word));
                    const unsigned pattern = (word >> low) & (patterns - 1);
                    score += lookup[static_cast<std::size_t>(i) * patterns + pattern];
                }
                const int d = ix * ix + iv * iv + ia * ia;
                if (score > best || (score == best && d < distance)) {
                    best = score;
                    distance = d;
                    winner[0] = x;
                    winner[1] = v;
                    winner[2] = a;
                }
            }
        }
    }
    std::copy(winner, winner + 3, state);
}

// Training-only local refinement of an ECEF (position, velocity, acceleration) tuple.
// The FS02 lattice and floating-point operation order specify the binary64 sign forecasts.
extern "C" void fit_acceleration_grid(const double* times, const double* evidence, int n,
                                      int first_bit, int last_bit, double half_span,
                                      double step, double physical_accel, double* state) {
    double best_score = -std::numeric_limits<double>::infinity();
    int best_distance = std::numeric_limits<int>::max();
    double winner[3] = {state[0], state[1], state[2]};
    for (int ix = -4; ix <= 4; ++ix) {
        for (int iv = -4; iv <= 4; ++iv) {
            for (int ia = -4; ia <= 4; ++ia) {
                const double x = state[0] + ix * step;
                const double v = state[1] + iv * step / half_span;
                const double a = state[2] + 2 * ia * step / (half_span * half_span);
                if (std::abs(a - physical_accel) > 3 || std::abs(v) > 8000 ||
                    std::abs(x) > 8000000) continue;
                double score = 0;
                for (int j = 0; j < n; ++j) {
                    const double t = times[j];
                    const double position = x + (v * t + 0.5 * a * t * t);
                    std::uint64_t word;
                    std::memcpy(&word, &position, sizeof(word));
                    word >>= first_bit;
                    const double* row = evidence + j * 64;
                    for (int b = first_bit; b <= last_bit; ++b, word >>= 1) {
                        score += (word & 1) ? -row[b] : row[b];
                    }
                }
                const int distance = ix * ix + iv * iv + ia * ia;
                if (score > best_score || (score == best_score && distance < best_distance)) {
                    best_score = score;
                    best_distance = distance;
                    winner[0] = x;
                    winner[1] = v;
                    winner[2] = a;
                }
            }
        }
    }
    std::copy(winner, winner + 3, state);
}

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
