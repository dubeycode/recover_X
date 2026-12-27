// Test of the photo rebuilder with grey pictures from a tiny encoder: pieces in order, pieces mixed, a missing piece,
// pictures that are hard to tell apart, and random damage. Run it from a sanitizer build (RX_SANITIZE=ON) to look for memory errors.

#include "../src/jpeg_rebuild.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <random>
#include <vector>

namespace {

using Bytes = std::vector<uint8_t>;
constexpr uint32_t kCluster = 1024;

class BitWriter {
public:
    explicit BitWriter(Bytes &out) : out_(out) {}
    void put(unsigned value, unsigned bits) {
        for (unsigned i = bits; i-- > 0;) {
            byte_ = static_cast<uint8_t>(byte_ << 1 | ((value >> i) & 1u));
            if (++used_ == 8) flush();
        }
    }
    void finish() {
        while (used_) put(1, 1);
    }

private:
    void flush() {
        out_.push_back(byte_);
        if (byte_ == 0xFF) out_.push_back(0);
        byte_ = 0;
        used_ = 0;
    }
    Bytes &out_;
    uint8_t byte_ = 0;
    unsigned used_ = 0;
};

void value(BitWriter &w, int v, unsigned size) {
    w.put(static_cast<unsigned>(v >= 0 ? v : v + (1 << size) - 1), size);
}

unsigned size_of(int v) {
    unsigned size = 0;
    for (int a = std::abs(v); a; a >>= 1) ++size;
    return size;
}

// 4-bit codes 0..11 for the brightness sizes; for the details 4-bit codes: end of block, then run 0 with 1..7 bits.
// `smooth`: how slowly the picture changes from top to bottom. 9 is like a photo; with 5 it changes faster downwards than
// sideways, which breaks the assumption of the search.
Bytes encode(unsigned seed, unsigned columns, unsigned rows, double smooth = 9.0) {
    std::mt19937 random(seed);
    const auto phase = [&random] { return static_cast<double>(random() % 628) / 100; };
    const double a = phase(), b = phase(), c = phase();
    const Bytes start{0xFF, 0xD8, 0xFF, 0xDB, 0, 67, 0};
    Bytes out(start.size() + 64, 8);  // 64 steps of the brightness table
    std::copy(start.begin(), start.end(), out.begin());
    const unsigned height = rows * 8, width = columns * 8;
    const Bytes frame{0xFF, 0xC0, 0, 11, 8, static_cast<uint8_t>(height >> 8), static_cast<uint8_t>(height),
                      static_cast<uint8_t>(width >> 8), static_cast<uint8_t>(width), 1, 1, 0x11, 0};
    out.insert(out.end(), frame.begin(), frame.end());
    const Bytes dc{0xFF, 0xC4, 0, 31, 0x00, 0, 0, 0, 12, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11};
    const Bytes ac{0xFF, 0xC4, 0, 27, 0x10, 0, 0, 0, 8, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7};
    out.insert(out.end(), dc.begin(), dc.end());
    out.insert(out.end(), ac.begin(), ac.end());
    const Bytes scan{0xFF, 0xDA, 0, 8, 1, 1, 0x00, 0, 63, 0};
    out.insert(out.end(), scan.begin(), scan.end());
    BitWriter w(out);
    int before = 0;
    for (unsigned y = 0; y < rows; ++y)
        for (unsigned x = 0; x < columns; ++x) {
            const int level = static_cast<int>(50 * std::sin(x / 7.0 + a) + 45 * std::cos(y / smooth + b) + 25 * std::sin((x + y) / 9.0 + c));
            const unsigned size = size_of(level - before);
            w.put(size, 4);
            value(w, level - before, size);
            before = level;
            for (unsigned k = 0; k < 24; ++k) {
                const int detail = static_cast<int>(random() % 61) - 30;
                const unsigned bits = std::max(1u, size_of(detail));
                w.put(bits, 4);
                value(w, detail ? detail : 1, bits);
            }
            w.put(0, 4);
        }
    w.finish();
    out.push_back(0xFF);
    out.push_back(0xD9);
    return out;
}

std::vector<Bytes> clusters(const Bytes &photo) {
    std::vector<Bytes> out;
    for (size_t at = 0; at < photo.size(); at += kCluster) {
        Bytes c(photo.begin() + static_cast<std::ptrdiff_t>(at),
                photo.begin() + static_cast<std::ptrdiff_t>(std::min(photo.size(), at + kCluster)));
        c.resize(kCluster);
        out.push_back(std::move(c));
    }
    return out;
}

struct Card {
    Bytes bytes;
    void add(const std::vector<Bytes> &c, size_t from, size_t to) {
        for (size_t i = from; i < to; ++i) bytes.insert(bytes.end(), c[i].begin(), c[i].end());
    }
    rx::RebuildResult search(uint64_t header, double seconds = 20) const {
        rx::RebuildJob job;
        job.cluster = kCluster;
        job.header = header;
        job.free = {{0, bytes.size()}};
        job.seconds = seconds;
        return rx::rebuild_jpeg(job, [this](uint64_t offset, uint8_t *out, size_t size) {
            if (offset > bytes.size() || size > bytes.size() - offset) return false;
            std::copy_n(bytes.begin() + static_cast<std::ptrdiff_t>(offset), size, out);
            return true;
        });
    }
    bool holds(const rx::RebuildResult &r, const Bytes &photo) const {
        Bytes got;
        for (const rx::Piece &p : r.pieces)
            got.insert(got.end(), bytes.begin() + static_cast<std::ptrdiff_t>(p.offset),
                       bytes.begin() + static_cast<std::ptrdiff_t>(p.offset + p.length));
        return r.outcome == rx::RebuildOutcome::rebuilt && got == photo;
    }
};

int failures = 0;

void expect(bool ok, const char *what, const rx::RebuildResult &r) {
    if (ok) return;
    ++failures;
    std::printf("FAILED: %s (%s, %zu pieces, cost %.2f) %s\n", what, rx::outcome_name(r.outcome), r.pieces.size(), r.cost,
                r.message.c_str());
}

}  // namespace

int main() {
    for (unsigned seed = 1; seed <= 4; ++seed) {
        const Bytes one = encode(seed, 40, 30), two = encode(seed + 100, 40, 30);
        const auto a = clusters(one), b = clusters(two);
        if (a.size() < 14 || b.size() < 14) return std::printf("FAILED: test pictures too small\n"), 1;

        Card whole;
        whole.add(a, 0, a.size());
        const auto r0 = whole.search(0);
        expect(whole.holds(r0, one) && r0.pieces.size() == 1, "photo in one piece", r0);

        Card turns;
        turns.add(a, 0, 6);
        turns.add(b, 0, 5);
        turns.add(a, 6, a.size());
        turns.add(b, 5, b.size());
        const auto r1 = turns.search(0), r2 = turns.search(6 * kCluster);
        expect(turns.holds(r1, one), "first of two photos written in turns", r1);
        expect(turns.holds(r2, two), "second of two photos written in turns", r2);

        Card mixed;
        mixed.add(a, 9, a.size());
        mixed.bytes.resize(mixed.bytes.size() + kCluster);
        mixed.add(a, 0, 5);
        mixed.bytes.resize(mixed.bytes.size() + kCluster);
        mixed.add(a, 5, 9);
        const auto r3 = mixed.search((a.size() - 9 + 1) * kCluster);
        expect(mixed.holds(r3, one), "pieces in the wrong order", r3);

        Card lost;
        lost.add(a, 0, 6);
        lost.add(b, 6, 9);
        lost.add(a, 9, a.size());
        const auto r4 = lost.search(0, 5);
        expect(r4.outcome != rx::RebuildOutcome::rebuilt, "a photo with a missing piece must not be called whole", r4);
    }

    // Here a mixture of both photos can fit better than the right one. No answer is fine, a wrong one is not.
    unsigned found = 0;
    for (unsigned seed = 1; seed <= 12; ++seed) {
        const Bytes one = encode(seed, 40, 30, 5.0), two = encode(seed + 100, 40, 30, 5.0);
        const auto a = clusters(one), b = clusters(two);
        Card turns;
        turns.add(a, 0, 6);
        turns.add(b, 0, 5);
        turns.add(a, 6, a.size());
        turns.add(b, 5, b.size());
        const auto r1 = turns.search(0, 5), r2 = turns.search(6 * kCluster, 5);
        const auto fine = [](const rx::RebuildResult &r, bool right) {
            return right || r.outcome != rx::RebuildOutcome::rebuilt || !r.message.empty();
        };
        const bool right1 = turns.holds(r1, one), right2 = turns.holds(r2, two);
        expect(fine(r1, right1), "a mixture was given as the first photo", r1);
        expect(fine(r2, right2), "a mixture was given as the second photo", r2);
        found += unsigned{right1} + unsigned{right2};
    }
    std::printf("hard pictures: %u of 24 put together, the others refused\n", found);

    const Bytes small = encode(7, 20, 12);
    std::mt19937 random(1);
    for (int round = 0; round < 1500; ++round) {
        Card c;
        c.add(clusters(small), 0, clusters(small).size());
        const size_t range = round % 2 ? c.bytes.size() : 170;
        for (auto k = random() % 10 + 1; k > 0; --k) c.bytes[random() % range] = static_cast<uint8_t>(random());
        c.search(0, 0.2);
    }
    Card none;
    const auto r5 = none.search(0);
    expect(r5.outcome == rx::RebuildOutcome::bad_job, "a job without clusters", r5);
    if (failures == 0) std::printf("all checks passed\n");
    return failures ? 1 : 0;
}
