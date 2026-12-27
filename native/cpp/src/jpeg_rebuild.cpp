// See jpeg_rebuild.hpp. The input is untrusted: every read is bounded by `Bits`, every table index is checked, and
// memory and time are limited.

#include "jpeg_rebuild.hpp"

#include "huffman.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <queue>
#include <span>

namespace rx {
namespace {

constexpr size_t kProbeBytes = 8192;           // read at a possible joint before a cluster is accepted or refused
constexpr size_t kSample = 1024;               // bytes looked at to recognise text and empty space
constexpr size_t kKeepPerJoint = 16;           // best continuations of one joint that are followed
constexpr double kJointCost = 1.0;             // a photo in fewer pieces is more likely
constexpr double kTolerance = 1.75;            // how much rougher downwards than sideways a cluster may be at no cost
constexpr double kProgress = 1.5;              // expected cost of the whole way; what is still ahead counts in the order
constexpr double kAmbiguous = 1.5;             // a second, different photo this close means: do not guess
constexpr uint64_t kRivalSteps = 40;           // after a photo was found, look at least this long for a second one
constexpr size_t kMaxTail = 1 << 16;           // one picture block never needs more
constexpr size_t kMaxHeader = 4 << 20;
constexpr size_t kMaxNodeBytes = 384u << 20;
constexpr uint64_t kMaxPixels = 500'000'000;

enum class Status { more, bad, done };  // data used up / contradiction / complete picture

struct Cursor {
    size_t pos = 0;
    unsigned bit = 0;  // bits of data[pos] already used
};

// Bits of entropy-coded data. Unlike the reader of the strict check it knows the difference between "no more data yet"
// and "wrong data", and where in the raw bytes the next unread bit is.
class Bits {
public:
    Bits(const uint8_t *data, size_t size, Cursor at) : data_(data), size_(size), pos_(at.pos) {
        if (at.bit) {
            fill();
            if (count_ >= at.bit) count_ -= at.bit;
        }
    }

    bool get(unsigned n, unsigned &out) {
        out = 0;
        if (n == 0) return true;
        if (count_ < n) fill();
        if (count_ < n) return fail_short();
        count_ -= n;
        out = static_cast<unsigned>(buffer_ >> count_) & ((1u << n) - 1);
        return true;
    }

    bool symbol(const Huffman &t, unsigned &out) {
        if (count_ < 16) fill();
        const unsigned look = count_ >= 9 ? static_cast<unsigned>(buffer_ >> (count_ - 9)) & 511u
                                          : static_cast<unsigned>(buffer_ << (9 - count_)) & 511u;
        if (const uint16_t hit = t.fast[look]; hit != 0) {
            const unsigned length = hit >> 8;
            if (length > count_) return fail_short();
            count_ -= length;
            out = hit & 0xFFu;
            return true;
        }
        int32_t code = 0;
        for (unsigned length = 1; length <= 16; ++length) {
            if (length > count_) return fail_short();
            code = static_cast<int32_t>((buffer_ >> (count_ - length)) & ((1u << length) - 1));
            if (t.max_code[length] >= 0 && code <= t.max_code[length]) {
                const int32_t index = t.value_at[length] + code;
                if (index < 0 || index > 255) break;
                count_ -= length;
                out = t.values[static_cast<size_t>(index)];
                return true;
            }
        }
        failure_ = Status::bad;
        return false;
    }

    // Skip the padding bits and read the marker that must follow.
    bool marker(uint8_t expected) {
        fill();
        if (count_ >= 8 || (count_ == 0 && stop_ == Stop::none)) {
            failure_ = Status::bad;
            return false;
        }
        if (stop_ == Stop::end && pos_ >= size_) return fail_short();
        size_t at = pos_;
        while (at + 1 < size_ && data_[at] == 0xFF && data_[at + 1] == 0xFF) ++at;
        if (at + 1 >= size_) return data_[at] == 0xFF ? fail_short() : (failure_ = Status::bad, false);
        if (data_[at] != 0xFF || data_[at + 1] != expected) {
            failure_ = Status::bad;
            return false;
        }
        pos_ = at + 2;
        count_ = 0;
        stop_ = Stop::none;
        return true;
    }

    Cursor cursor() const {
        if (count_ == 0) return {pos_, 0};
        const unsigned bytes = (count_ + 7) / 8;
        return {raw_[(loaded_ - bytes) & 15u], (8 - count_ % 8) % 8};
    }

    Status failure() const { return failure_; }
    void refuse() { failure_ = Status::bad; }

private:
    enum class Stop { none, end, marker };

    bool fail_short() {
        failure_ = stop_ == Stop::end ? Status::more : Status::bad;
        return false;
    }

    void fill() {
        while (count_ <= 48 && stop_ == Stop::none) {
            if (pos_ >= size_) {
                stop_ = Stop::end;
                return;
            }
            const uint8_t b = data_[pos_];
            const size_t at = pos_;
            if (b == 0xFF) {
                if (pos_ + 1 >= size_) {
                    stop_ = Stop::end;
                    return;
                }
                if (data_[pos_ + 1] != 0) {
                    stop_ = Stop::marker;
                    return;
                }
                pos_ += 2;
            } else {
                pos_ += 1;
            }
            raw_[loaded_++ & 15u] = at;
            buffer_ = buffer_ << 8 | b;
            count_ += 8;
        }
    }

    const uint8_t *data_;
    size_t size_;
    size_t pos_;
    uint64_t buffer_ = 0;
    unsigned count_ = 0;
    unsigned loaded_ = 0;
    std::array<size_t, 16> raw_{};
    Stop stop_ = Stop::none;
    Status failure_ = Status::bad;
};

struct Component {
    unsigned id = 0, h = 1, v = 1, quant = 0;
    int32_t dc_step = 1;  // brightness steps per DC unit
    const Huffman *dc = nullptr;
    const Huffman *ac = nullptr;
};

struct Picture {
    std::vector<Component> components;
    std::array<Huffman, 4> dc{}, ac{};
    std::array<int32_t, 4> dc_quant{1, 1, 1, 1};
    uint32_t width = 0, height = 0, mcus_wide = 0;
    uint64_t mcus = 0;
    unsigned restart = 0;
    size_t data_start = 0;  // first byte of picture data
};

unsigned be16(std::span<const uint8_t> d, size_t at) { return static_cast<unsigned>(d[at]) << 8 | d[at + 1]; }

// Reads the headers. Returns "" when the picture is of the supported kind, else the reason; `cut` is set when the
// headers simply end too early.
std::string parse_headers(std::span<const uint8_t> d, Picture &p, bool &cut) {
    cut = false;
    const std::string ended = "the headers of the photo are not in one piece";
    if (d.size() < 4 || d[0] != 0xFF || d[1] != 0xD8) return "no JPEG header";
    size_t pos = 2;
    bool frame = false;
    for (;;) {
        if (pos + 4 > d.size()) return cut = true, ended;
        if (d[pos] != 0xFF) return cut = true, ended;
        const uint8_t marker = d[pos + 1];
        if (marker == 0xFF) {
            ++pos;
            continue;
        }
        if (marker == 0x00 || marker == 0x01 || (marker >= 0xD0 && marker <= 0xD9)) return cut = true, ended;
        const size_t length = be16(d, pos + 2);
        if (length < 2) return cut = true, ended;
        if (pos + 2 + length > d.size()) return cut = true, ended;
        const auto body = d.subspan(pos + 4, length - 2);
        pos += 2 + length;
        if (marker == 0xC4) {
            size_t at = 0;
            while (at < body.size()) {
                if (body.size() - at < 17) return cut = true, ended;
                const uint8_t info = body[at];
                size_t total = 0;
                for (size_t i = 1; i <= 16; ++i) total += body[at + i];
                if (info >> 4 > 1 || (info & 15u) > 3 || total > 256 || body.size() - at - 17 < total)
                    return cut = true, ended;
                Huffman &t = (info >> 4 ? p.ac : p.dc)[info & 15u];
                if (!t.build(body.subspan(at + 1).first<16>(), body.subspan(at + 17, total))) return cut = true, ended;
                at += 17 + total;
            }
        } else if (marker == 0xDB) {
            size_t at = 0;
            while (at < body.size()) {
                const unsigned wide = body[at] >> 4 ? 2 : 1, slot = body[at] & 15u;
                if (slot > 3 || body.size() - at - 1 < 64 * wide) return cut = true, ended;
                p.dc_quant[slot] = static_cast<int32_t>(wide == 2 ? be16(body, at + 1) : body[at + 1]);
                if (p.dc_quant[slot] == 0) return cut = true, ended;
                at += 1 + 64 * size_t{wide};
            }
        } else if (marker == 0xDD) {
            if (body.size() != 2) return cut = true, ended;
            p.restart = be16(body, 0);
        } else if (marker == 0xC0 || marker == 0xC1) {
            if (frame || body.size() < 6) return cut = true, ended;
            frame = true;
            const unsigned n = body[5];
            p.height = be16(body, 1);
            p.width = be16(body, 3);
            if (body[0] != 8) return "a photo with more than 8 bits per colour";
            if (p.width == 0 || p.height == 0 || n < 1 || n > 4 || body.size() != 6 + 3 * size_t{n})
                return cut = true, ended;
            if (uint64_t{p.width} * p.height > kMaxPixels) return "the photo is above the size limit";
            for (unsigned i = 0; i < n; ++i) {
                Component c;
                c.id = body[6 + 3 * i];
                c.h = body[7 + 3 * i] >> 4;
                c.v = body[7 + 3 * i] & 15u;
                c.quant = body[8 + 3 * i];
                if (c.h < 1 || c.h > 4 || c.v < 1 || c.v > 4 || c.quant > 3) return cut = true, ended;
                p.components.push_back(c);
            }
        } else if (marker == 0xC2) {
            return "a progressive photo";
        } else if (marker >= 0xC3 && marker <= 0xCF && marker != 0xC8) {
            return "a rare kind of JPEG";
        } else if (marker == 0xDA) {
            if (!frame || body.empty()) return cut = true, ended;
            const unsigned n = body[0];
            if (n != p.components.size()) return "a photo with separately stored colours";
            if (body.size() != 4 + 2 * size_t{n}) return cut = true, ended;
            unsigned h_max = 1, v_max = 1, blocks = 0;
            for (unsigned i = 0; i < n; ++i) {
                Component &c = p.components[i];
                const uint8_t tables = body[2 + 2 * i];
                if (body[1 + 2 * i] != c.id || tables >> 4 > 3 || (tables & 15u) > 3) return cut = true, ended;
                c.dc = &p.dc[tables >> 4];
                c.ac = &p.ac[tables & 15u];
                c.dc_step = p.dc_quant[c.quant];
                if (!c.dc->defined || !c.ac->defined) return "a photo without its own code tables";
                h_max = std::max(h_max, c.h);
                v_max = std::max(v_max, c.v);
                blocks += c.h * c.v;
            }
            if (n == 1) p.components[0].h = p.components[0].v = h_max = v_max = 1;  // stored block by block
            else if (blocks > 10) return cut = true, ended;
            p.mcus_wide = (p.width + 8 * h_max - 1) / (8 * h_max);
            p.mcus = uint64_t{p.mcus_wide} * ((p.height + 8 * v_max - 1) / (8 * v_max));
            p.data_start = pos;
            return "";
        }
    }
}

// Where decoding stands between two clusters.
struct State {
    uint64_t mcu = 0;
    std::array<int32_t, 4> prediction{};
    std::vector<uint8_t> tail;   // bytes from the start of the first incomplete picture block
    unsigned bit = 0;            // bits of tail[0] already used
    std::vector<int16_t> above;  // per column and colour: brightness of the lowest block row decoded last
};

struct Fit {  // sums of the brightness differences between neighbouring picture blocks of one cluster
    double down = 0, side = 0;
    uint32_t count = 0;
};

struct Decoded {
    Status status = Status::bad;
    size_t used = 0;  // done: bytes up to the end of the file; bad: where the contradiction is
};

class Decoder {
public:
    explicit Decoder(const Picture &p) : p_(p) {}

    // Decode as many whole picture blocks as `data` holds. `data` begins with s.tail. When the data is used up, `keep`
    // says whether the rest is stored in s.tail (not needed for a mere probe).
    Decoded run(State &s, const uint8_t *data, size_t size, Fit &fit, bool keep) const {
        Cursor start{0, s.bit};
        Bits bits(data, size, start);
        for (;;) {
            start = bits.cursor();
            std::array<int32_t, 4> prediction = s.prediction;
            if (s.mcu == p_.mcus) {
                if (bits.marker(0xD9)) return {Status::done, bits.cursor().pos};
                return stop(s, bits, start, data, size, keep);
            }
            if (p_.restart && s.mcu && s.mcu % p_.restart == 0) {
                if (!bits.marker(static_cast<uint8_t>(0xD0 + (s.mcu / p_.restart - 1) % 8)))
                    return stop(s, bits, start, data, size, keep);
                prediction.fill(0);
            }
            const size_t column = static_cast<size_t>(s.mcu % p_.mcus_wide), n = p_.components.size();
            std::array<int16_t, 4> bottom{};
            double step = 0;
            for (size_t i = 0; i < n; ++i) {
                const Component &c = p_.components[i];
                int32_t top_sum = 0, bottom_sum = 0;
                for (unsigned y = 0; y < c.v; ++y)
                    for (unsigned x = 0; x < c.h; ++x) {
                        if (!block(bits, c, prediction[i])) return stop(s, bits, start, data, size, keep);
                        if (y == 0) top_sum += prediction[i] * c.dc_step;
                        if (y + 1 == c.v) bottom_sum += prediction[i] * c.dc_step;
                    }
                const auto wide = static_cast<int32_t>(c.h);
                bottom[i] = static_cast<int16_t>(std::clamp(bottom_sum / wide, -32000, 32000));
                step += std::abs(top_sum / wide - s.above[column * n + i]) / 8.0;
            }
            if (s.mcu >= p_.mcus_wide && column && fit.count < p_.mcus_wide) {  // below that, wrong data fits itself
                double left = 0;
                for (size_t i = 0; i < n; ++i) left += std::abs(bottom[i] - s.above[(column - 1) * n + i]) / 8.0;
                fit.down += std::min(step, 200.0);
                fit.side += std::min(left, 200.0);
                ++fit.count;
            }
            std::copy_n(bottom.begin(), n, s.above.begin() + static_cast<std::ptrdiff_t>(column * n));
            s.prediction = prediction;
            ++s.mcu;
        }
    }

private:
    static Decoded stop(State &s, const Bits &bits, Cursor start, const uint8_t *data, size_t size, bool keep) {
        if (bits.failure() == Status::bad || size - std::min(size, start.pos) > kMaxTail)
            return {Status::bad, start.pos};
        if (keep) {
            std::vector<uint8_t> rest(data + std::min(size, start.pos), data + size);  // `data` may be s.tail itself
            s.tail = std::move(rest);
            s.bit = start.bit;
        }
        return {Status::more, start.pos};
    }

    static bool block(Bits &bits, const Component &c, int32_t &prediction) {
        unsigned size = 0, value = 0;
        if (!bits.symbol(*c.dc, size)) return false;
        if (size > 11) return refuse(bits);
        if (!bits.get(size, value)) return false;
        if (size) prediction += value < (1u << (size - 1)) ? static_cast<int32_t>(value) - (1 << size) + 1
                                                           : static_cast<int32_t>(value);
        // No 8-bit picture is brighter or darker than this; one step of rounding is allowed.
        if (std::abs(prediction) * c.dc_step > 8192 + c.dc_step) return refuse(bits);
        for (unsigned k = 1; k < 64; ++k) {
            unsigned symbol = 0;
            if (!bits.symbol(*c.ac, symbol)) return false;
            const unsigned run = symbol >> 4, bits_needed = symbol & 15u;
            if (bits_needed == 0) {
                if (run == 0) return true;
                if (run != 15) return refuse(bits);
                k += 15;
                if (k >= 64) return refuse(bits);
                continue;
            }
            k += run;
            if (k >= 64 || bits_needed > 10) return refuse(bits);
            if (!bits.get(bits_needed, value)) return false;
        }
        return true;
    }

    static bool refuse(Bits &bits) {
        bits.refuse();
        return false;
    }

    const Picture &p_;
};

// ------------------------------------------------------------------------------------------------ the search

struct Node {
    State state;
    uint32_t cluster = 0;    // the last cluster of the path
    uint32_t run_start = 0;  // first cluster of the piece it belongs to
    int64_t parent = -1;
    int64_t run_parent = -1; // last node of the piece before
    double cost = 0;
    size_t clusters = 0;     // length of the path
    size_t end = 0;          // done: bytes used of the last cluster
    bool done = false, joints_queued = false;
};

enum class Kind : uint8_t { visit, joints, finish };

struct Entry {
    double key;       // cost so far plus what is expected ahead
    uint64_t order;
    double cost;
    size_t node;
    int64_t cluster;  // visit: the cluster to append
    Kind kind;
    bool operator<(const Entry &o) const {  // std::priority_queue keeps the largest on top; we need the smallest key
        return key != o.key ? key > o.key : order > o.order;
    }
};

class Search {
public:
    Search(const RebuildJob &job, const ReadFn &read) : job_(job), read_(read), begin_(Clock::now()) {}

    RebuildResult run() {
        if (!load()) return result_;
        bool cut = false;
        const std::span<const uint8_t> from_header(bytes_.data() + header_ * job_.cluster,
                                                   std::min(kMaxHeader, bytes_.size() - header_ * job_.cluster));
        if (std::string problem = parse_headers(from_header, picture_, cut); !problem.empty())
            return end(cut ? RebuildOutcome::not_found : RebuildOutcome::unsupported, std::move(problem));
        classify();
        first_node();
        return search();
    }

private:
    using Clock = std::chrono::steady_clock;

    void push(double cost, size_t node, Kind kind, int64_t cluster = -1) {
        const double done = static_cast<double>(nodes_[node].state.mcu) / static_cast<double>(picture_.mcus);
        heap_.push({cost + kProgress * (1 - done), ++order_, cost, node, cluster, kind});
    }

    double elapsed() const { return std::chrono::duration<double>(Clock::now() - begin_).count(); }

    RebuildResult &end(RebuildOutcome outcome, std::string message) {
        result_.outcome = outcome;
        result_.message = std::move(message);
        return result_;
    }

    const uint8_t *data(size_t cluster) const { return bytes_.data() + cluster * job_.cluster; }

    bool load() {
        const uint32_t size = job_.cluster;
        uint64_t total = 0, last_end = 0;
        bool good = size >= 512 && size <= (32u << 20) && !job_.free.empty();
        for (const Piece &p : job_.free) {
            good = good && p.length && p.length % size == 0 && p.offset >= last_end && p.length <= kMaxSearchBytes
                   && p.offset <= UINT64_MAX - p.length;
            if (!good) break;
            last_end = p.offset + p.length;
            total += p.length;
            good = total <= kMaxSearchBytes;
        }
        if (!good) return end(RebuildOutcome::bad_job, "the list of free clusters is not usable"), false;
        bytes_.resize(static_cast<size_t>(total));
        size_t at = 0;
        bool found = false;
        for (const Piece &p : job_.free) {
            if (!read_(p.offset, bytes_.data() + at, static_cast<size_t>(p.length)))
                return end(RebuildOutcome::bad_job, "the image could not be read"), false;
            at += static_cast<size_t>(p.length);
            for (uint64_t k = 0; k < p.length / size; ++k) {
                if (p.offset + k * size == job_.header) {
                    header_ = offsets_.size();
                    found = true;
                }
                offsets_.push_back(p.offset + k * size);
            }
        }
        if (!found) return end(RebuildOutcome::bad_job, "the header is not at the start of a free cluster"), false;
        return true;
    }

    // Which clusters can hold picture data at all? In coded data FF is followed by 00 (or, if the photo has them, a
    // restart marker); text and empty clusters repeat a few byte values. This removes most nodes of the graph.
    void classify() {
        usable_.assign(offsets_.size(), false);
        for (size_t c = 0; c < offsets_.size(); ++c) {
            const uint8_t *d = data(c);
            size_t limit = job_.cluster;
            bool good = true;
            for (size_t i = 0; i + 1 < job_.cluster; ++i) {
                if (d[i] != 0xFF) continue;
                const uint8_t next = d[i + 1];
                if (next == 0 || next == 0xFF || (picture_.restart && next >= 0xD0 && next <= 0xD7)) continue;
                good = next == 0xD9;
                limit = i;
                break;
            }
            if (const size_t sample = std::min(limit, kSample); good && sample >= 256) {
                std::array<uint32_t, 256> count{};
                for (size_t i = 0; i < sample; ++i) ++count[d[i]];
                good = *std::max_element(count.begin(), count.end()) < sample / 4;
            }
            usable_[c] = good;
        }
    }

    void first_node() {
        const size_t skip = picture_.data_start / job_.cluster;
        Node root;
        root.cluster = static_cast<uint32_t>(header_ + skip);
        root.run_start = static_cast<uint32_t>(header_);
        root.clusters = skip + 1;
        root.state.above.assign(size_t{picture_.mcus_wide} * picture_.components.size(), 0);
        const size_t from = picture_.data_start % job_.cluster;
        node_bytes_ = sizeof(Node) + root.state.above.size() * sizeof(int16_t) + 256;
        if (root.cluster >= offsets_.size()) return;
        Fit fit;
        const Decoded d = Decoder(picture_).run(root.state, data(root.cluster) + from, job_.cluster - from, fit, true);
        if (d.status == Status::bad) return;
        root.done = d.status == Status::done;
        root.end = from + d.used;
        nodes_.push_back(std::move(root));
        follow(0);
    }

    // Put the next steps of a new node on the heap.
    void follow(size_t index) {
        const Node &n = nodes_[index];
        if (n.done) {
            if (!size_fits(index)) return;
            whole_.push_back(index);
            push(n.cost, index, Kind::finish);
            return;
        }
        // The next free cluster is the usual continuation: files are written to the next free place.
        if (n.cluster + 1u < offsets_.size())
            push(n.cost, index, Kind::visit, n.cluster + 1);
        else
            queue_joints(index);
    }

    // The data stopped making sense after `index`. Foreign data can go unnoticed for a while, so the joint is there or a
    // few clusters earlier.
    void queue_joints(size_t index) {
        const size_t reach = std::max<size_t>(12, (64u << 10) / job_.cluster);
        int64_t at = static_cast<int64_t>(index);
        for (size_t k = 0; k < reach && at >= 0; ++k) {
            Node &n = nodes_[static_cast<size_t>(at)];
            if (!n.joints_queued && !n.done) {
                n.joints_queued = true;
                push(n.cost + kJointCost + 1.2 * static_cast<double>(k) / static_cast<double>(reach),
                     static_cast<size_t>(at), Kind::joints);
            }
            at = n.parent;
        }
    }

    bool on_path(size_t index, uint32_t cluster) const {
        for (int64_t at = static_cast<int64_t>(index); at >= 0;) {
            const Node &n = nodes_[static_cast<size_t>(at)];
            if (cluster >= n.run_start && cluster <= n.cluster) return true;
            at = n.run_parent;
        }
        return false;
    }

    size_t max_clusters() const {
        const uint64_t bytes = job_.expected_size ? job_.expected_size : uint64_t{64} << 20;
        return static_cast<size_t>((bytes + job_.cluster - 1) / job_.cluster);
    }

    // 0 when the blocks fit the row above about as well as they fit each other; +1 for each doubling after that. Data in
    // the wrong place is a real picture too: smooth from left to right, but not where it meets the row above.
    static double misfit(const Fit &fit) {
        if (fit.count == 0) return 0;
        const double ratio = (fit.down / fit.count + 1) / (fit.side / fit.count + 1);
        const double cost = std::max(0.0, std::log2(ratio / kTolerance));
        return fit.count >= 8 ? cost : cost * fit.count / 8;
    }

    double joint_cost(uint32_t from, uint32_t to) const {
        const double gap = std::abs(static_cast<double>(to) - static_cast<double>(from));
        return kJointCost + 0.01 * std::log2(1 + gap) + (to < from ? 0.25 : 0.0);
    }

    // Append `cluster` to the path of node `index`.
    void visit(size_t index, uint32_t cluster) {
        const bool joint = cluster != nodes_[index].cluster + 1;
        if (nodes_[index].clusters >= max_clusters() || (!joint && on_path(index, cluster))) return;
        Node n;
        {
            const Node &from = nodes_[index];
            n.state = from.state;
            n.cost = from.cost + (joint ? joint_cost(from.cluster, cluster) : 0);
            n.clusters = from.clusters + 1;
            n.run_start = joint ? cluster : from.run_start;
            n.run_parent = joint ? static_cast<int64_t>(index) : from.run_parent;
        }
        n.cluster = cluster;
        n.parent = static_cast<int64_t>(index);
        const size_t tail = n.state.tail.size();
        buffer_.assign(n.state.tail.begin(), n.state.tail.end());
        buffer_.insert(buffer_.end(), data(cluster), data(cluster) + job_.cluster);
        Fit fit;
        const Decoded d = Decoder(picture_).run(n.state, buffer_.data(), buffer_.size(), fit, true);
        ++result_.steps;
        if (d.status == Status::bad) {
            queue_joints(index);
            return;
        }
        const double extra = misfit(fit);
        n.cost += extra;
        if (d.status == Status::done) {
            n.done = true;
            n.end = d.used > tail ? d.used - tail : 0;
        }
        nodes_.push_back(std::move(n));
        follow(nodes_.size() - 1);
        if (extra > 0) queue_joints(index);
    }

    // Try every usable cluster as the continuation of node `index` and keep the best ones.
    void try_joints(size_t index) {
        struct Option {
            double cost;
            uint32_t cluster;
        };
        const Node &from = nodes_[index];
        const State &before = from.state;
        const size_t tail = before.tail.size();
        std::vector<Option> options;
        State s;
        for (size_t c = 0; c < offsets_.size(); ++c) {
            if (!usable_[c] || c == from.cluster + 1u || on_path(index, static_cast<uint32_t>(c))) continue;
            if ((++result_.probes & 255u) == 0 && elapsed() > job_.seconds) return;
            const size_t take = std::min(kProbeBytes, bytes_.size() - c * job_.cluster);
            buffer_.assign(before.tail.begin(), before.tail.end());
            buffer_.insert(buffer_.end(), data(c), data(c) + take);
            s = before;
            Fit fit;
            const Decoded d = Decoder(picture_).run(s, buffer_.data(), buffer_.size(), fit, false);
            double cost = from.cost + joint_cost(from.cluster, static_cast<uint32_t>(c)) + misfit(fit);
            if (d.status == Status::bad) {
                if (d.used < tail + std::min<size_t>(job_.cluster, take)) continue;
                cost += 0.3;  // fine to the end of this cluster, which can be the whole piece
            }
            if (fit.count < 8 && d.status != Status::done) cost += 0.5;
            options.push_back({cost, static_cast<uint32_t>(c)});
        }
        const size_t keep = std::min(kKeepPerJoint, options.size());
        std::partial_sort(options.begin(), options.begin() + static_cast<std::ptrdiff_t>(keep), options.end(),
                          [](const Option &a, const Option &b) { return a.cost < b.cost; });
        for (size_t i = 0; i < keep; ++i)
            push(options[i].cost, index, Kind::visit, options[i].cluster);
    }

    std::vector<uint32_t> path(size_t index) const {
        std::vector<uint32_t> out;
        for (int64_t at = static_cast<int64_t>(index); at >= 0; at = nodes_[static_cast<size_t>(at)].parent)
            out.push_back(nodes_[static_cast<size_t>(at)].cluster);
        for (uint32_t c = out.back(); c > header_;) out.push_back(--c);  // the clusters of the headers
        std::reverse(out.begin(), out.end());
        return out;
    }

    uint64_t length(size_t index) const {
        return uint64_t{nodes_[index].clusters - 1} * job_.cluster + nodes_[index].end;
    }

    bool same_content(size_t a, size_t b) const {  // two copies of one photo on the card are no contradiction
        const auto pa = path(a), pb = path(b);
        if (length(a) != length(b) || pa.size() != pb.size()) return false;
        for (size_t i = 0; i < pa.size(); ++i) {
            const size_t n = i + 1 < pa.size() ? job_.cluster : nodes_[a].end;
            if (!std::equal(data(pa[i]), data(pa[i]) + n, data(pb[i]))) return false;
        }
        return true;
    }

    bool size_fits(size_t index) const {
        if (!job_.expected_size) return true;
        return length(index) <= job_.expected_size && nodes_[index].clusters == max_clusters();
    }

    // The best whole photo so far, if there is one and no other comes close to it.
    RebuildResult &out_of_time(const char *why) {
        if (whole_.empty()) return end(RebuildOutcome::limit, why);
        const size_t best = *std::min_element(whole_.begin(), whole_.end(), [this](size_t a, size_t b) {
            return nodes_[a].cost < nodes_[b].cost;
        });
        for (const size_t other : whole_)
            if (nodes_[other].cost <= nodes_[best].cost + kAmbiguous && !same_content(best, other))
                return end(RebuildOutcome::ambiguous, "several combinations of pieces fit equally well");
        return answer(best, "the time was used up before every other combination was compared");
    }

    RebuildResult &search() {
        int64_t best = -1;
        uint64_t last_step = 0;
        while (!heap_.empty()) {
            const Entry e = heap_.top();
            heap_.pop();
            if (best >= 0) {
                if (e.cost > nodes_[static_cast<size_t>(best)].cost + kAmbiguous) continue;
                if (result_.steps > last_step) break;
            }
            if (elapsed() > job_.seconds) return out_of_time("the time for this photo is used up");
            if (nodes_.size() * node_bytes_ > kMaxNodeBytes)
                return out_of_time("the search for this photo needs too much memory");
            if (e.kind == Kind::visit) {
                visit(e.node, static_cast<uint32_t>(e.cluster));
            } else if (e.kind == Kind::joints) {
                try_joints(e.node);
            } else if (best < 0) {
                best = static_cast<int64_t>(e.node);
                last_step = result_.steps + std::max(kRivalSteps, result_.steps);
            } else if (!same_content(static_cast<size_t>(best), e.node)) {
                return end(RebuildOutcome::ambiguous, "several combinations of pieces fit equally well");
            }
        }
        if (best < 0) return end(RebuildOutcome::not_found, "no combination of pieces gives a whole photo");
        return answer(static_cast<size_t>(best), "");
    }

    RebuildResult &answer(size_t index, const char *message) {
        const auto clusters = path(index);
        for (size_t i = 0; i < clusters.size(); ++i) {
            const uint64_t n = i + 1 < clusters.size() ? job_.cluster : nodes_[index].end;
            const uint64_t at = offsets_[clusters[i]];
            if (n == 0) continue;
            if (!result_.pieces.empty() && result_.pieces.back().offset + result_.pieces.back().length == at)
                result_.pieces.back().length += n;
            else
                result_.pieces.push_back({at, n});
        }
        result_.length = length(index);
        result_.cost = nodes_[index].cost;
        return end(RebuildOutcome::rebuilt, message);
    }

    const RebuildJob &job_;
    const ReadFn &read_;
    Clock::time_point begin_;
    RebuildResult result_;
    Picture picture_;
    std::vector<uint8_t> bytes_;     // the free clusters one after the other
    std::vector<uint64_t> offsets_;  // where each of them is in the image
    std::vector<bool> usable_;
    size_t header_ = 0;
    std::vector<Node> nodes_;
    std::priority_queue<Entry> heap_;
    uint64_t order_ = 0;
    std::vector<size_t> whole_;  // complete photos, also those whose turn in the heap has not come
    std::vector<uint8_t> buffer_;
    size_t node_bytes_ = sizeof(Node);
};

}  // namespace

RebuildResult rebuild_jpeg(const RebuildJob &job, const ReadFn &read) { return Search(job, read).run(); }

const char *outcome_name(RebuildOutcome outcome) {
    switch (outcome) {
        case RebuildOutcome::rebuilt: return "rebuilt";
        case RebuildOutcome::not_found: return "not_found";
        case RebuildOutcome::ambiguous: return "ambiguous";
        case RebuildOutcome::unsupported: return "unsupported";
        case RebuildOutcome::limit: return "limit";
        case RebuildOutcome::bad_job: break;
    }
    return "bad_job";
}

}  // namespace rx
