// Huffman decoding table of a JPEG (ITU-T T.81, C and F.2.2.3), shared by the strict check and the photo rebuilder.
#ifndef RX_HUFFMAN_HPP
#define RX_HUFFMAN_HPP

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <span>

namespace rx {

struct Huffman {
    bool defined = false;
    std::array<int32_t, 17> max_code{};  // largest code of each length, -1 when there is none
    std::array<int32_t, 17> value_at{};  // index of the first value of each length minus its first code
    std::array<uint8_t, 256> values{};
    std::array<uint16_t, 512> fast{};    // 9-bit prefix -> length << 8 | value; 0 = longer code

    // `lengths`: number of codes with 1..16 bits; `symbols`: their values. False when no such code can exist.
    bool build(std::span<const uint8_t, 16> lengths, std::span<const uint8_t> symbols) {
        *this = Huffman{};
        if (symbols.size() > values.size()) return false;
        std::copy(symbols.begin(), symbols.end(), values.begin());
        int32_t code = 0;
        int32_t index = 0;
        for (unsigned length = 1; length <= 16; ++length) {
            const int32_t n = lengths[length - 1];
            if (code + n > (1 << length) || index + n > static_cast<int32_t>(symbols.size())) return false;
            value_at[length] = index - code;
            max_code[length] = n ? code + n - 1 : -1;
            if (length <= 9) {
                for (int32_t k = 0; k < n; ++k) {
                    const unsigned first = static_cast<unsigned>(code + k) << (9 - length);
                    const auto entry = static_cast<uint16_t>(length << 8 | values[static_cast<size_t>(index + k)]);
                    std::fill_n(fast.begin() + first, 1u << (9 - length), entry);
                }
            }
            index += n;
            code = (code + n) << 1;
        }
        defined = true;
        return true;
    }
};

}  // namespace rx
#endif
