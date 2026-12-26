// Strict JPEG check: decodes every Huffman-coded coefficient and compares the result with what the headers promise.
//
// Ordinary decoders are built to show a picture whatever happens: they paint grey or shifted blocks over damaged data
// and report success. For recovery that is the wrong answer. This check fails when a code does not exist, a
// coefficient lies outside its block, a restart marker is missing, or the data ends before or after the last block.
// Bytes of another file in the middle of a photo usually cause one of these. Zeros can be valid codes, so the caller
// looks for empty areas separately (recoverx/validation/jpeg_strict.py).
//
// The input is untrusted. All reads go through `Reader` and `Bits`, which check their bounds; all table and block
// indexes are checked before use; memory is limited by kMaxPixels.
//
// References: ITU-T T.81 (JPEG), sections B (markers), F (sequential) and G (progressive).

#include "rx_media.h"

#include <algorithm>
#include <array>
#include <cstdio>
#include <cstring>
#include <memory>
#include <new>
#include <vector>

namespace {

constexpr uint64_t kMaxPixels = 500'000'000;
constexpr unsigned kCancelInterval = 4096;

struct Stop {
    int32_t verdict;
    size_t offset;
    const char *message;
};

[[noreturn]] void damaged(size_t offset, const char *message) { throw Stop{RX_DAMAGED, offset, message}; }
[[noreturn]] void unsupported(size_t offset, const char *message) { throw Stop{RX_UNSUPPORTED, offset, message}; }

class Reader {
public:
    Reader(const uint8_t *data, size_t size) : data_(data), size_(size) {}
    size_t size() const { return size_; }
    uint8_t at(size_t i) const {
        if (i >= size_) damaged(size_, "the data ends inside the JPEG structure");
        return data_[i];
    }
    bool has(size_t i) const { return i < size_; }
    unsigned be16(size_t i) const { return static_cast<unsigned>(at(i)) << 8 | at(i + 1); }

private:
    const uint8_t *data_;
    size_t size_;
};

struct Huffman {
    bool defined = false;
    std::array<int32_t, 17> max_code{};  // largest code of each length, -1 when there is none
    std::array<int32_t, 17> value_at{};  // index of the first value of each length minus its first code
    std::array<uint8_t, 256> values{};
    std::array<uint16_t, 512> fast{};    // 9-bit prefix -> length << 8 | value; 0 = longer code
};

// Bits of one entropy-coded segment. Stops at the first marker; stuffed zero bytes are removed.
class Bits {
public:
    Bits(const Reader &in, size_t pos) : in_(in), pos_(pos) {}

    unsigned get(unsigned n) {
        if (n == 0) return 0;
        need(n);
        count_ -= n;
        return static_cast<unsigned>(buffer_ >> count_) & ((1u << n) - 1);
    }

    unsigned symbol(const Huffman &t) {
        if (count_ < 16) fill();
        const unsigned look = count_ >= 9 ? static_cast<unsigned>(buffer_ >> (count_ - 9)) & 511u
                                          : static_cast<unsigned>(buffer_ << (9 - count_)) & 511u;
        if (const uint16_t hit = t.fast[look]; hit != 0) {
            const unsigned length = hit >> 8;
            if (length > count_) damaged(pos_, "the picture data ends too early");
            count_ -= length;
            return hit & 0xFFu;
        }
        int32_t code = 0;
        for (unsigned length = 1; length <= 16; ++length) {
            code = code << 1 | static_cast<int32_t>(get(1));
            if (t.max_code[length] >= 0 && code <= t.max_code[length]) {
                const int32_t index = t.value_at[length] + code;
                if (index < 0 || index > 255) break;
                return t.values[static_cast<size_t>(index)];
            }
        }
        damaged(pos_, "the picture data contains a code that does not exist");
    }

    // Finish the segment: fewer than 8 padding bits may be left. Returns the position of the marker.
    size_t finish() {
        fill();
        if (count_ >= 8) damaged(pos_ - count_ / 8, "there is more picture data than the picture has blocks");
        return pos_;
    }

    size_t position() const { return pos_; }

private:
    void need(unsigned n) {
        if (count_ < n) fill();
        if (count_ < n) damaged(pos_, "the picture data ends too early");
    }

    void fill() {
        while (count_ <= 48 && in_.has(pos_)) {
            const uint8_t b = in_.at(pos_);
            if (b == 0xFF) {
                if (!in_.has(pos_ + 1) || in_.at(pos_ + 1) != 0) return;  // a marker (or the end of the data)
                pos_ += 2;
            } else {
                pos_ += 1;
            }
            buffer_ = buffer_ << 8 | b;
            count_ += 8;
        }
    }

    const Reader &in_;
    size_t pos_;
    uint64_t buffer_ = 0;
    unsigned count_ = 0;
};

struct Component {
    unsigned id = 0, h = 1, v = 1;
    uint32_t blocks_wide = 0, blocks_high = 0;  // blocks that carry picture data (scans of one component)
    uint32_t stride = 0, rows = 0;              // blocks including the padding of interleaved scans
    std::vector<uint64_t> nonzero;              // progressive only: which coefficients of a block are not zero yet
    std::array<int8_t, 64> precision{};         // progressive only: lowest bit received per coefficient, -1 = none
    bool scanned = false;
};

struct ScanComponent {
    Component *c = nullptr;
    const Huffman *dc = nullptr;
    const Huffman *ac = nullptr;
    int32_t prediction = 0;
};

class JpegCheck {
public:
    JpegCheck(const uint8_t *data, size_t size, const volatile int32_t *cancel, rx_jpeg_report &report)
        : in_(data, size), cancel_(cancel), report_(report) {}

    void run() {
        if (in_.size() < 4 || in_.at(0) != 0xFF || in_.at(1) != 0xD8) damaged(0, "no JPEG header");
        size_t pos = 2;
        for (;;) {
            if (in_.at(pos) != 0xFF) damaged(pos, "a marker was expected");
            while (in_.at(pos) == 0xFF) ++pos;  // fill bytes
            const uint8_t marker = in_.at(pos++);
            if (marker == 0xD9) return finish(pos);
            if (marker == 0x01) continue;
            if (marker == 0x00 || (marker >= 0xD0 && marker <= 0xD8)) damaged(pos - 2, "a marker in the wrong place");
            const size_t length = in_.be16(pos);
            if (length < 2) damaged(pos, "a segment with an impossible length");
            const size_t body = pos + 2, end = pos + length;
            if (end > in_.size()) damaged(in_.size(), "a segment runs past the end of the data");
            switch (marker) {
                case 0xC4: huffman_tables(body, end); break;
                case 0xC0: case 0xC1: case 0xC2: frame(marker, body, end); break;
                case 0xC3: case 0xC5: case 0xC6: case 0xC7: case 0xC9: case 0xCA: case 0xCB: case 0xCD: case 0xCE:
                case 0xCF: unsupported(pos, "lossless, hierarchical or arithmetic-coded JPEG"); break;
                case 0xCC: unsupported(pos, "arithmetic-coded JPEG"); break;
                case 0xDC: unsupported(pos, "JPEG with a line count after the first scan"); break;
                case 0xDD:
                    if (end - body != 2) damaged(body, "a restart interval segment of the wrong size");
                    restart_interval_ = in_.be16(body);
                    break;
                case 0xDA: pos = scan(body, end); continue;
                default: break;  // application data, comments, quantisation tables: no effect on this check
            }
            pos = end;
        }
    }

private:
    void huffman_tables(size_t pos, size_t end) {
        while (pos < end) {
            if (end - pos < 17) damaged(pos, "a Huffman table is cut off");
            const uint8_t info = in_.at(pos);
            const unsigned slot = info & 15u;
            if (info >> 4 > 1 || slot > 3) damaged(pos, "a Huffman table with an impossible number");
            Huffman t;
            std::array<unsigned, 17> count{};
            unsigned total = 0;
            for (unsigned i = 1; i <= 16; ++i) total += count[i] = in_.at(pos + i);
            pos += 17;
            if (total > 256 || end - pos < total) damaged(pos, "a Huffman table is cut off");
            for (unsigned i = 0; i < total; ++i) t.values[i] = in_.at(pos + i);
            pos += total;
            int32_t code = 0;
            int32_t index = 0;
            for (unsigned length = 1; length <= 16; ++length) {
                const auto n = static_cast<int32_t>(count[length]);
                if (code + n > (1 << length)) damaged(pos, "a Huffman table with impossible codes");
                t.value_at[length] = index - code;
                t.max_code[length] = n ? code + n - 1 : -1;
                if (length <= 9) {
                    for (int32_t k = 0; k < n; ++k) {
                        const unsigned first = static_cast<unsigned>(code + k) << (9 - length);
                        const unsigned span = 1u << (9 - length);
                        const auto entry = static_cast<uint16_t>(length << 8 | t.values[static_cast<size_t>(index + k)]);
                        std::fill_n(t.fast.begin() + first, span, entry);
                    }
                }
                index += n;
                code = (code + n) << 1;
            }
            t.defined = true;
            (info >> 4 ? ac_ : dc_)[slot] = t;
        }
    }

    void frame(uint8_t marker, size_t pos, size_t end) {
        if (!components_.empty()) damaged(pos, "a second picture header");
        if (end - pos < 6) damaged(pos, "the picture header is cut off");
        precision_ = in_.at(pos);
        height_ = in_.be16(pos + 1);
        width_ = in_.be16(pos + 3);
        const unsigned n = in_.at(pos + 5);
        progressive_ = marker == 0xC2;
        report_.width = width_;
        report_.height = height_;
        report_.progressive = progressive_;
        if (precision_ != 8 && precision_ != 12) damaged(pos, "an impossible sample precision");
        if (width_ == 0 || n == 0 || n > 4 || end - pos != 6 + 3 * size_t{n}) damaged(pos, "an impossible picture header");
        if (height_ == 0) unsupported(pos, "JPEG with a line count after the first scan");
        if (uint64_t{width_} * height_ > kMaxPixels) throw Stop{RX_LIMIT, pos, "the picture is above the size limit"};
        components_.resize(n);
        for (unsigned i = 0; i < n; ++i) {
            Component &c = components_[i];
            c.id = in_.at(pos + 6 + 3 * i);
            const uint8_t sampling = in_.at(pos + 7 + 3 * i);
            c.h = sampling >> 4;
            c.v = sampling & 15u;
            if (c.h < 1 || c.h > 4 || c.v < 1 || c.v > 4) damaged(pos, "impossible sampling factors");
            for (unsigned k = 0; k < i; ++k)
                if (components_[k].id == c.id) damaged(pos, "two colour components with the same number");
            h_max_ = std::max(h_max_, c.h);
            v_max_ = std::max(v_max_, c.v);
        }
        mcus_wide_ = divide_up(width_, 8 * h_max_);
        mcus_high_ = divide_up(height_, 8 * v_max_);
        for (Component &c : components_) {
            c.blocks_wide = divide_up(divide_up(width_ * c.h, h_max_), 8);
            c.blocks_high = divide_up(divide_up(height_ * c.v, v_max_), 8);
            c.stride = mcus_wide_ * c.h;
            c.rows = mcus_high_ * c.v;
            c.precision.fill(-1);
            if (progressive_) c.nonzero.assign(size_t{c.stride} * c.rows, 0);
        }
    }

    size_t scan(size_t pos, size_t end) {
        if (components_.empty()) damaged(pos, "picture data before the picture header");
        const unsigned n = in_.at(pos);
        if (n < 1 || n > components_.size() || end - pos != 4 + 2 * size_t{n}) damaged(pos, "an impossible scan header");
        const size_t tail = pos + 1 + 2 * size_t{n};
        band_first_ = in_.at(tail);
        band_last_ = in_.at(tail + 1);
        high_ = in_.at(tail + 2) >> 4;
        low_ = in_.at(tail + 2) & 15u;
        check_band(pos, n);

        std::vector<ScanComponent> parts(n);
        unsigned blocks_per_mcu = 0;
        for (unsigned i = 0; i < n; ++i) {
            const unsigned id = in_.at(pos + 1 + 2 * i);
            const uint8_t tables = in_.at(pos + 2 + 2 * i);
            const auto found = std::find_if(components_.begin(), components_.end(),
                                            [id](const Component &c) { return c.id == id; });
            if (found == components_.end()) damaged(pos, "a scan of an unknown colour component");
            for (unsigned k = 0; k < i; ++k)
                if (parts[k].c == &*found) damaged(pos, "a scan names a colour component twice");
            if (tables >> 4 > 3 || (tables & 15u) > 3) damaged(pos, "a scan with an impossible table number");
            parts[i].c = &*found;
            parts[i].dc = &dc_[tables >> 4];
            parts[i].ac = &ac_[tables & 15u];
            const bool needs_dc = band_first_ == 0 && high_ == 0, needs_ac = band_last_ > 0;
            if ((needs_dc && !parts[i].dc->defined) || (needs_ac && !parts[i].ac->defined))
                unsupported(pos, "JPEG without its own Huffman tables");
            blocks_per_mcu += found->h * found->v;
            progression(pos, *found);
        }
        if (n > 1 && blocks_per_mcu > 10) damaged(pos, "too many blocks per picture unit");

        const bool interleaved = n > 1;
        const uint32_t wide = interleaved ? mcus_wide_ : parts[0].c->blocks_wide;
        const uint32_t high = interleaved ? mcus_high_ : parts[0].c->blocks_high;
        const uint64_t units = uint64_t{wide} * high;
        report_.units = units;
        report_.units_ok = 0;

        size_t at = end;
        uint64_t done = 0;
        unsigned next_restart = 0;
        while (done < units) {
            const uint64_t stop = restart_interval_ ? std::min(units, done + restart_interval_) : units;
            Bits bits(in_, at);
            for (ScanComponent &p : parts) p.prediction = 0;
            end_of_band_run_ = 0;
            for (; done < stop; ++done) {
                report_.units_ok = done;
                if (cancel_ && done % kCancelInterval == 0 && *cancel_)
                    throw Stop{RX_CANCELLED, bits.position(), "cancelled"};
                const auto row = static_cast<uint32_t>(done / wide), column = static_cast<uint32_t>(done % wide);
                if (!interleaved) {
                    block(bits, parts[0], row, column);
                    continue;
                }
                for (ScanComponent &p : parts)
                    for (unsigned y = 0; y < p.c->v; ++y)
                        for (unsigned x = 0; x < p.c->h; ++x) block(bits, p, row * p.c->v + y, column * p.c->h + x);
            }
            if (end_of_band_run_) damaged(bits.position(), "the picture data ends inside a run of empty blocks");
            at = bits.finish();
            if (done < units) {
                while (in_.at(at) == 0xFF && in_.at(at + 1) == 0xFF) ++at;
                if (in_.at(at) != 0xFF || in_.at(at + 1) != 0xD0 + next_restart)
                    damaged(at, "a restart marker is missing or out of order");
                next_restart = (next_restart + 1) & 7u;
                at += 2;
            }
        }
        report_.units_ok = done;
        return at;
    }

    void check_band(size_t pos, unsigned n) {
        if (!progressive_) {
            // Some encoders leave these fields at 0; decoders ignore them for sequential pictures.
            band_first_ = 0;
            band_last_ = 63;
            high_ = low_ = 0;
            return;
        }
        const bool bad = band_first_ > band_last_ || band_last_ > 63 || (band_first_ == 0 && band_last_ != 0)
                         || (band_first_ > 0 && n != 1) || low_ > 13 || (high_ != 0 && low_ != high_ - 1);
        if (bad) damaged(pos, "impossible progressive scan parameters");
    }

    // Each scan must continue where the earlier scans of the same coefficients stopped.
    void progression(size_t pos, Component &c) const {
        if (!progressive_) {
            if (c.scanned) damaged(pos, "a colour component is stored twice");
            c.scanned = true;
            return;
        }
        if (band_first_ > 0 && c.precision[0] < 0) damaged(pos, "progressive scans in an impossible order");
        for (unsigned k = band_first_; k <= band_last_; ++k) {
            const int expected = high_ == 0 ? -1 : static_cast<int>(high_);
            if (c.precision[k] != expected) damaged(pos, "progressive scans in an impossible order");
            c.precision[k] = static_cast<int8_t>(low_);
        }
        c.scanned = true;
    }

    void block(Bits &bits, ScanComponent &p, uint32_t row, uint32_t column) {
        if (!progressive_) return sequential(bits, p);
        if (band_first_ == 0) return high_ == 0 ? first_dc(bits, p) : static_cast<void>(bits.get(1));
        const size_t index = size_t{row} * p.c->stride + column;
        if (index >= p.c->nonzero.size()) damaged(bits.position(), "a block outside the picture");
        uint64_t &nonzero = p.c->nonzero[index];
        if (high_ == 0) return first_ac(bits, *p.ac, nonzero);
        refine_ac(bits, *p.ac, nonzero);
    }

    void first_dc(Bits &bits, ScanComponent &p) {
        const unsigned size = bits.symbol(*p.dc);
        if (size > precision_ + 4u) damaged(bits.position(), "an impossible brightness step");
        p.prediction += signed_value(bits.get(size), size);
        const int32_t limit = 1 << (precision_ + 3);  // twice the largest value a picture can contain
        if (p.prediction * (1 << low_) > limit || p.prediction * (1 << low_) < -limit)
            damaged(bits.position(), "a brightness value no picture can contain");
    }

    void sequential(Bits &bits, ScanComponent &p) {
        first_dc(bits, p);
        for (unsigned k = 1; k < 64; ++k) {
            const unsigned symbol = bits.symbol(*p.ac), run = symbol >> 4, size = symbol & 15u;
            if (size == 0) {
                if (run == 0) return;
                if (run != 15) damaged(bits.position(), "a code that is not used in this kind of picture");
                k += 15;
                if (k >= 64) damaged(bits.position(), "a value outside its picture block");
                continue;
            }
            k += run;
            if (k >= 64) damaged(bits.position(), "a value outside its picture block");
            if (size > precision_ + 3u) damaged(bits.position(), "an impossible detail value");
            bits.get(size);
        }
    }

    void first_ac(Bits &bits, const Huffman &table, uint64_t &nonzero) {
        if (end_of_band_run_) {
            --end_of_band_run_;
            return;
        }
        for (unsigned k = band_first_; k <= band_last_; ++k) {
            const unsigned symbol = bits.symbol(table), run = symbol >> 4, size = symbol & 15u;
            if (size == 0) {
                if (run != 15) {
                    end_of_band_run_ = (1u << run) + bits.get(run) - 1;
                    return;
                }
                k += 15;
                if (k > band_last_) damaged(bits.position(), "a value outside its picture block");
                continue;
            }
            k += run;
            if (k > band_last_) damaged(bits.position(), "a value outside its picture block");
            if (size > precision_ + 3u) damaged(bits.position(), "an impossible detail value");
            bits.get(size);
            nonzero |= uint64_t{1} << k;
        }
    }

    void refine_ac(Bits &bits, const Huffman &table, uint64_t &nonzero) {
        unsigned k = band_first_;
        if (end_of_band_run_ == 0) {
            for (; k <= band_last_; ++k) {
                const unsigned symbol = bits.symbol(table), size = symbol & 15u;
                unsigned run = symbol >> 4;
                if (size > 1) damaged(bits.position(), "an impossible refinement value");
                if (size == 1) {
                    bits.get(1);
                } else if (run != 15) {
                    end_of_band_run_ = (1u << run) + bits.get(run);
                    break;
                }
                for (; k <= band_last_; ++k) {
                    if (nonzero >> k & 1u) {
                        bits.get(1);
                    } else if (run-- == 0) {
                        break;
                    }
                }
                if (size == 1) {
                    if (k > band_last_) damaged(bits.position(), "a value outside its picture block");
                    nonzero |= uint64_t{1} << k;
                }
            }
        }
        if (end_of_band_run_) {
            for (; k <= band_last_; ++k)
                if (nonzero >> k & 1u) bits.get(1);
            --end_of_band_run_;
        }
    }

    void finish(size_t pos) const {
        if (components_.empty()) damaged(pos, "the file ends before the picture header");
        for (const Component &c : components_)
            if (!c.scanned || (progressive_ && c.precision[0] < 0))
                damaged(pos, "the file ends before all colour components were stored");
    }

    static uint32_t divide_up(uint32_t a, uint32_t b) { return (a + b - 1) / b; }

    static int32_t signed_value(unsigned bits, unsigned size) {
        if (size == 0) return 0;
        const auto value = static_cast<int32_t>(bits);
        return value < (1 << (size - 1)) ? value - (1 << size) + 1 : value;
    }

    Reader in_;
    const volatile int32_t *cancel_;
    rx_jpeg_report &report_;
    std::array<Huffman, 4> dc_{}, ac_{};
    std::vector<Component> components_;
    unsigned precision_ = 8, h_max_ = 1, v_max_ = 1, restart_interval_ = 0;
    uint32_t width_ = 0, height_ = 0, mcus_wide_ = 0, mcus_high_ = 0;
    bool progressive_ = false;
    unsigned band_first_ = 0, band_last_ = 63, high_ = 0, low_ = 0;
    uint32_t end_of_band_run_ = 0;
};

int32_t set(rx_jpeg_report &report, int32_t verdict, size_t offset, const char *message) {
    report.verdict = verdict;
    report.offset = offset;
    std::snprintf(report.message, sizeof report.message, "%s", message);
    return verdict;
}

}  // namespace

extern "C" uint32_t rx_media_abi(void) { return RX_MEDIA_ABI; }

extern "C" int32_t rx_check_jpeg(const uint8_t *data, size_t size, const volatile int32_t *cancel,
                                 rx_jpeg_report *report) {
    rx_jpeg_report unused;
    rx_jpeg_report &out = report ? *report : unused;
    std::memset(&out, 0, sizeof out);
    if (!data) return set(out, RX_DAMAGED, 0, "no data");
    try {
        const auto check = std::make_unique<JpegCheck>(data, size, cancel, out);
        check->run();
        return set(out, RX_INTACT, size, "every picture block decoded");
    } catch (const Stop &stop) {
        return set(out, stop.verdict, stop.offset, stop.message);
    } catch (const std::bad_alloc &) {
        return set(out, RX_LIMIT, 0, "not enough memory for the check");
    } catch (...) {
        return set(out, RX_LIMIT, 0, "the check stopped unexpectedly");
    }
}
