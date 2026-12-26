// Signature search: finds the places in a block of bytes where a file of a known type may start.
//
// This is the same search as the regular expressions in recoverx/engines/carving/carver.py, written for speed. It
// reports exactly what those expressions report: the same positions, and per type no match that overlaps the
// previous match of that type. Python checks this equality in tests/test_native_scan.py. The search only finds
// candidates; walking the file structure and judging validity stays in Python.
//
// The input is untrusted. Every read is checked against `size` before it happens.

#include "rx_media.h"

#include <cstring>

namespace {

constexpr size_t kTypes = 6;
constexpr size_t kLength[kTypes] = {4, 8, 5, 5, 8, 12};  // bytes a match occupies, indexed by rx_signature_type

bool in_range(uint8_t b, uint8_t lo, uint8_t hi) { return b >= lo && b <= hi; }

// "ftyp" followed by a video or audio brand (the 4 size bytes before "ftyp" are checked by the caller in Python).
bool mp4_brand(const uint8_t *p) {
    const uint8_t a = p[0], b = p[1], c = p[2], d = p[3];
    if (a == 'i' && b == 's' && c == 'o') return d == 'm' || in_range(d, '2', '9');  // isom, iso2..iso9
    if (a == 'm' && b == 'p' && c == '4') return d == '1' || d == '2';
    if (a == 'a' && b == 'v' && c == 'c') return d == '1';
    if (a == 'M' && b == '4' && c == 'V') return d == ' ' || d == 'H' || d == 'P';
    if (a == 'M' && b == '4') return (c == 'A' || c == 'B') && d == ' ';
    if (a == 'q' && b == 't') return c == ' ' && d == ' ';
    if (a == '3' && b == 'g' && c == 'p') return in_range(d, '4', '9');
    if (a == '3' && b == 'g' && c == '2') return in_range(d, 'a', 'c');
    if (a == 'd' && b == 'a' && c == 's') return d == 'h';
    if (a == 'M' && b == 'S' && c == 'N') return d == 'V';
    if (a == 'f' && b == '4' && c == 'v') return d == ' ';
    if (a == 'X' && b == 'A' && c == 'V') return d == 'C';
    if (a == 'm' && b == 'm' && c == 'p') return d == '4';
    return false;
}

// Does a header of type `t` start at p? `left` is the number of readable bytes from p on.
bool matches(int32_t t, const uint8_t *p, size_t left) {
    if (left < kLength[t]) return false;
    switch (t) {
    case RX_SIG_JPEG: return p[1] == 0xD8 && p[2] == 0xFF && in_range(p[3], 0xC0, 0xFE);
    case RX_SIG_PNG: return std::memcmp(p, "\x89PNG\r\n\x1a\n", 8) == 0;
    case RX_SIG_PDF: return std::memcmp(p, "%PDF-", 5) == 0;
    case RX_SIG_ZIP: return p[1] == 'K' && p[2] == 0x03 && p[3] == 0x04 && p[4] <= 0x3F;
    case RX_SIG_MP4: return std::memcmp(p, "ftyp", 4) == 0 && mp4_brand(p + 4);
    case RX_SIG_WAV: return std::memcmp(p, "RIFF", 4) == 0 && std::memcmp(p + 8, "WAVE", 4) == 0;
    default: return false;
    }
}

// The type whose header can start with this byte, or -1. The first bytes of the six types are all different.
struct FirstByte {
    int8_t type[256];
    constexpr FirstByte() : type() {
        for (auto &t : type) t = -1;
        type[0xFF] = RX_SIG_JPEG;
        type[0x89] = RX_SIG_PNG;
        type['%'] = RX_SIG_PDF;
        type['P'] = RX_SIG_ZIP;
        type['f'] = RX_SIG_MP4;
        type['R'] = RX_SIG_WAV;
    }
};
constexpr FirstByte kFirst;

}  // namespace

extern "C" {

RX_API int32_t rx_find_signatures(const uint8_t *data, size_t size, size_t limit, uint32_t type_mask,
                                  rx_signature_hit *hits, size_t capacity, size_t *count) {
    if (count == nullptr || (data == nullptr && size != 0) || (hits == nullptr && capacity != 0)) return RX_SCAN_BAD_ARGUMENT;
    *count = 0;
    if (limit > size) limit = size;
    size_t next_free[kTypes] = {};  // a match of one type may not start inside the previous match of that type
    size_t found = 0;
    for (size_t i = 0; i < limit; ++i) {
        const int32_t t = kFirst.type[data[i]];
        if (t < 0 || !((type_mask >> t) & 1U) || i < next_free[t] || !matches(t, data + i, size - i)) continue;
        next_free[t] = i + kLength[t];
        if (found < capacity) hits[found] = rx_signature_hit{i, t, 0};
        ++found;
    }
    *count = found;
    return found > capacity ? RX_SCAN_FULL : RX_SCAN_OK;
}

}  // extern "C"
