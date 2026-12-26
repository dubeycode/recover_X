/* RecoverX media checks: plain C interface of the C++ library.
 *
 * A C interface keeps the library independent of the Python version and of the compiler that built Python, and the
 * caller (ctypes) releases the Python interpreter lock while a check runs.
 *
 * All functions only read `data`. None of them throws, allocates memory the caller has to free, or keeps a pointer.
 */
#ifndef RX_MEDIA_H
#define RX_MEDIA_H

#include <stddef.h>
#include <stdint.h>

#if defined(_WIN32)
#define RX_API __declspec(dllexport)
#else
#define RX_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* Raise this number whenever the structs or the meaning of a value change. Python refuses any other number. */
#define RX_MEDIA_ABI 1

enum rx_verdict {
    RX_INTACT = 0,      /* every coded picture block was decoded and the data ends exactly where it must */
    RX_DAMAGED = 1,     /* the coded data contradicts itself; `offset` says where that was noticed */
    RX_UNSUPPORTED = 2, /* a valid but rare JPEG variant this check does not implement */
    RX_CANCELLED = 3,
    RX_LIMIT = 4        /* the picture is larger than the safety limit, or memory ran out */
};

typedef struct rx_jpeg_report {
    int32_t verdict;
    uint32_t width;
    uint32_t height;
    int32_t progressive;
    uint64_t offset;    /* byte offset of the problem */
    uint64_t units_ok;  /* picture blocks (MCUs) decoded in the scan where the problem was noticed */
    uint64_t units;     /* picture blocks that scan has */
    char message[160];  /* English, NUL-terminated */
} rx_jpeg_report;

RX_API uint32_t rx_media_abi(void);

/* Decode the entropy-coded data of a JPEG completely, without producing pixels.
 * `cancel` may be NULL; a non-zero value stops the check. Returns the verdict, also stored in `report`. */
RX_API int32_t rx_check_jpeg(const uint8_t *data, size_t size, const volatile int32_t *cancel,
                             rx_jpeg_report *report);

#ifdef __cplusplus
}
#endif
#endif
