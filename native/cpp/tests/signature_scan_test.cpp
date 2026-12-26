// Test of the signature search through its C interface. Run it from a sanitizer build (RX_SANITIZE=ON) too.

#include "rx_media.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <random>
#include <string>
#include <vector>

namespace {

int failures = 0;

void check(bool ok, const char *what) {
    if (!ok) {
        std::printf("FAILED: %s\n", what);
        ++failures;
    }
}

std::vector<rx_signature_hit> find(const std::vector<uint8_t> &data, size_t limit, uint32_t mask = 0x3F,
                                   int32_t *result = nullptr, size_t capacity = 4096) {
    std::vector<rx_signature_hit> hits(capacity);
    size_t count = 0;
    const int32_t r = rx_find_signatures(data.data(), data.size(), limit, mask, hits.data(), capacity, &count);
    if (result) *result = r;
    hits.resize(count < capacity ? count : capacity);
    return hits;
}

void put(std::vector<uint8_t> &d, size_t at, const std::string &bytes) {
    std::memcpy(d.data() + at, bytes.data(), bytes.size());
}

void test_each_type() {
    std::vector<uint8_t> d(200, 0);
    put(d, 0, std::string("\xff\xd8\xff\xe0", 4));
    put(d, 10, "\x89PNG\r\n\x1a\n");
    put(d, 20, "%PDF-");
    put(d, 30, std::string("PK\x03\x04\x14", 5));
    put(d, 40, "ftypisom");
    put(d, 50, std::string("RIFF\0\0\0\0WAVE", 12));
    const auto h = find(d, d.size());
    check(h.size() == 6, "six headers found");
    const uint64_t at[6] = {0, 10, 20, 30, 40, 50};
    const int32_t type[6] = {RX_SIG_JPEG, RX_SIG_PNG, RX_SIG_PDF, RX_SIG_ZIP, RX_SIG_MP4, RX_SIG_WAV};
    for (size_t i = 0; i < h.size() && i < 6; ++i) check(h[i].offset == at[i] && h[i].type == type[i], "offset and type");
}

void test_near_misses() {
    std::vector<uint8_t> d(100, 0);
    put(d, 0, std::string("\xff\xd8\xff\xbf", 4));  // marker byte below C0
    put(d, 10, std::string("\xff\xd8\xff\xff", 4));  // marker byte above FE
    put(d, 20, std::string("PK\x03\x04\x40", 5));    // version byte above 3F
    put(d, 30, "ftypheic");                          // image brand, not video
    put(d, 40, "%PDF");                              // dash missing
    put(d, 50, std::string("RIFF\0\0\0\0WAVF", 12));
    check(find(d, d.size()).empty(), "near misses are not headers");
}

void test_brands() {
    const char *good[] = {"isom", "iso2", "iso9", "mp41", "mp42", "avc1", "M4V ", "M4VH", "M4VP", "M4A ", "M4B ",
                          "qt  ", "3gp4", "3gp9", "3g2a", "3g2c", "dash", "MSNV", "f4v ", "XAVC", "mmp4"};
    const char *bad[] = {"iso1", "isoa", "mp43", "avc2", "M4VX", "M4C ", "qt \0", "3gp3", "3g2d", "dasx", "f4vx", "heic"};
    for (const char *b : good) {
        std::vector<uint8_t> d(16, 0);
        put(d, 2, std::string("ftyp") + b);
        check(find(d, d.size()).size() == 1, b);
    }
    for (const char *b : bad) {
        std::vector<uint8_t> d(16, 0);
        put(d, 2, std::string("ftyp") + b);
        check(find(d, d.size()).empty(), b);
    }
}

void test_overlap_like_a_regular_expression() {
    // FF D8 FF D8 FF E0: the match at 0 uses bytes 0..3, so the header that would begin at 2 is not reported.
    std::vector<uint8_t> d = {0xFF, 0xD8, 0xFF, 0xD8, 0xFF, 0xE0, 0, 0};
    const auto h = find(d, d.size());
    check(h.size() == 1 && h[0].offset == 0, "overlapping match is skipped");
}

void test_limit_and_end_of_data() {
    std::vector<uint8_t> d(64, 0);
    put(d, 30, "%PDF-");
    put(d, 61, std::string("\xff\xd8\xff", 3));  // cut off by the end of the data
    check(find(d, d.size()).size() == 1, "header cut off by the end is not reported");
    check(find(d, 30).empty(), "header at `limit` belongs to the next block");
    check(find(d, 31).size() == 1, "header before `limit` is reported");
    std::vector<uint8_t> e(64, 0);
    put(e, 29, "%PDF-");
    const auto h = find(e, 30);  // starts before `limit`, ends after it: read up to `size`
    check(h.size() == 1 && h[0].offset == 29, "header may extend past `limit`");
}

void test_mask_capacity_and_arguments() {
    std::vector<uint8_t> d(100, 0);
    put(d, 0, "%PDF-");
    put(d, 10, "%PDF-");
    put(d, 20, std::string("\xff\xd8\xff\xe0", 4));
    check(find(d, d.size(), 1U << RX_SIG_PDF).size() == 2, "mask selects types");
    check(find(d, d.size(), 0).empty(), "empty mask");
    int32_t r = 0;
    const auto h = find(d, d.size(), 0x3F, &r, 1);
    check(r == RX_SCAN_FULL && h.size() == 1, "capacity exceeded is reported");
    size_t count = 0;
    check(rx_find_signatures(d.data(), d.size(), d.size(), 0x3F, nullptr, 0, &count) == RX_SCAN_FULL && count == 3,
          "count without a buffer");
    check(rx_find_signatures(d.data(), d.size(), d.size(), 0x3F, nullptr, 0, nullptr) == RX_SCAN_BAD_ARGUMENT, "no count");
    check(rx_find_signatures(nullptr, 5, 5, 0x3F, nullptr, 0, &count) == RX_SCAN_BAD_ARGUMENT, "no data");
    check(rx_find_signatures(nullptr, 0, 0, 0x3F, nullptr, 0, &count) == RX_SCAN_OK && count == 0, "no data, size 0");
}

void test_random_data_stays_in_bounds() {
    std::mt19937 rng(7);
    for (int round = 0; round < 300; ++round) {
        std::vector<uint8_t> d(1 + rng() % 4000);
        for (auto &b : d) {
            static const uint8_t likely[] = {0xFF, 0xD8, 0x89, 'P', 'N', 'G', '%', 'K', 3, 4, 'f', 't', 'y', 'p', 'R'};
            b = rng() % 3 ? likely[rng() % sizeof likely] : static_cast<uint8_t>(rng());
        }
        const auto h = find(d, rng() % (d.size() + 10));
        uint64_t last = 0;
        for (size_t i = 0; i < h.size(); ++i) {
            check(h[i].offset < d.size() && (i == 0 || h[i].offset >= last), "hits are in range and in order");
            last = h[i].offset;
        }
    }
}

}  // namespace

int main() {
    check(rx_media_abi() == RX_MEDIA_ABI, "interface version");
    test_each_type();
    test_near_misses();
    test_brands();
    test_overlap_like_a_regular_expression();
    test_limit_and_end_of_data();
    test_mask_capacity_and_arguments();
    test_random_data_stays_in_bounds();
    if (failures == 0) std::printf("signature_scan_test: all passed\n");
    return failures == 0 ? 0 : 1;
}
