// Put a photo together again whose pieces lie in different places of a memory card.
//
// The free clusters are the nodes of a graph; an edge means "this cluster can follow that one". Its weight says how
// badly the picture fits at the joint. The cheapest path from the photo's header to its last picture block is searched
// with the A* algorithm (Dijkstra's, but paths that got further come first) and a binary heap. See docs/31-photo-rebuild.md.
#ifndef RX_JPEG_REBUILD_HPP
#define RX_JPEG_REBUILD_HPP

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace rx {

struct Piece {
    uint64_t offset;
    uint64_t length;
};

struct RebuildJob {
    uint32_t cluster = 0;       // bytes per cluster
    uint64_t header = 0;        // offset of the photo's first byte; the start of a free cluster
    std::vector<Piece> free;    // free clusters to search, in ascending order; whole clusters only
    uint64_t expected_size = 0; // file size from the deleted record, 0 = not known
    double seconds = 10;        // time limit
};

enum class RebuildOutcome { rebuilt, not_found, ambiguous, unsupported, limit, bad_job };

struct RebuildResult {
    RebuildOutcome outcome = RebuildOutcome::not_found;
    std::string message;        // for `rebuilt`: empty, or why a better combination is not ruled out
    std::vector<Piece> pieces;  // of the photo, in file order; only for `rebuilt`
    uint64_t length = 0;
    double cost = 0;
    uint64_t probes = 0;        // clusters tried at a joint
    uint64_t steps = 0;         // nodes of the graph that were visited
};

// Fills `out` with `size` bytes from `offset`; false when they cannot be read.
using ReadFn = std::function<bool(uint64_t offset, uint8_t *out, size_t size)>;

RebuildResult rebuild_jpeg(const RebuildJob &job, const ReadFn &read);

const char *outcome_name(RebuildOutcome outcome);

constexpr uint64_t kMaxSearchBytes = 256u << 20;

}  // namespace rx
#endif
