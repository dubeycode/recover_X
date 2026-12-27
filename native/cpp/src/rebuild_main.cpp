// rx_rebuild: put one photo together again. A program of its own, so that damaged data can never take RecoverX down.
//
// The job comes as text lines on standard input, the answer goes to standard output:
//
//     image <path, UTF-8>          status rebuilt | not_found | ambiguous | unsupported | limit | bad_job
//     cluster <bytes>              message <text>
//     header <offset>              length <bytes>
//     size <bytes, 0 = unknown>    piece <offset> <length>      (one line per piece, in file order)
//     seconds <limit>              work <clusters visited> <joints tried>
//     free <offset> <length>       end
//     end
//
// The image is opened for reading only.

#include "jpeg_rebuild.hpp"

#include <cstdio>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <new>
#include <sstream>
#include <string>

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

namespace {

void answer(const rx::RebuildResult &r) {
    std::printf("status %s\n", rx::outcome_name(r.outcome));
    if (!r.message.empty()) std::printf("message %s\n", r.message.c_str());
    std::printf("length %llu\n", static_cast<unsigned long long>(r.length));
    for (const rx::Piece &p : r.pieces)
        std::printf("piece %llu %llu\n", static_cast<unsigned long long>(p.offset),
                    static_cast<unsigned long long>(p.length));
    std::printf("cost %.3f\nwork %llu %llu\nend\n", r.cost, static_cast<unsigned long long>(r.steps),
                static_cast<unsigned long long>(r.probes));
}

int refuse(const char *why) {
    rx::RebuildResult r;
    r.outcome = rx::RebuildOutcome::bad_job;
    r.message = why;
    answer(r);
    return 2;
}

int run() {
    rx::RebuildJob job;
    std::string line, image;
    bool complete = false;
    while (std::getline(std::cin, line)) {
        const size_t space = line.find(' ');
        const std::string key = line.substr(0, space), rest = space == std::string::npos ? "" : line.substr(space + 1);
        std::istringstream in(rest);
        rx::Piece piece{};
        if (key == "end") {
            complete = true;
            break;
        }
        if (key == "image") image = rest;
        else if (key == "cluster") in >> job.cluster;
        else if (key == "header") in >> job.header;
        else if (key == "size") in >> job.expected_size;
        else if (key == "seconds") in >> job.seconds;
        else if (key == "free" && in >> piece.offset >> piece.length) job.free.push_back(piece);
        else return refuse("a line of the job is not understood");
        if (in.fail()) return refuse("a number of the job is not understood");
    }
    if (!complete || image.empty()) return refuse("the job is not complete");
    std::ifstream file(std::filesystem::path(std::u8string(image.begin(), image.end())), std::ios::binary);
    if (!file) return refuse("the image could not be opened");
    answer(rx::rebuild_jpeg(job, [&file](uint64_t offset, uint8_t *out, size_t size) {
        file.seekg(static_cast<std::streamoff>(offset));
        file.read(reinterpret_cast<char *>(out), static_cast<std::streamsize>(size));
        return static_cast<bool>(file);
    }));
    return 0;
}

}  // namespace

int main() {
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    try {
        return run();
    } catch (const std::bad_alloc &) {
        return refuse("not enough memory");
    } catch (const std::exception &) {
        return refuse("unexpected problem");
    }
}
