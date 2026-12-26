#pragma once

#include <cstdint>

extern "C" volatile std::uint32_t gnash_uniform_mask_profile[3];

namespace gnash {
namespace h1 {

template<bool Trace>
inline void combineUniformMaskSpan(std::uint8_t* coverage, const std::uint8_t* mask, int length)
{
    // Both rows may start at any byte. The MIPS compiler emits an unaligned
    // word access without requiring extra padding at either end of the span.
    struct __attribute__((packed, may_alias)) Word { std::uint32_t value; };
    unsigned opaque = 0, clear = 0, mixed = 0;
    while (length >= 4) {
        const auto group = reinterpret_cast<const Word*>(mask)->value;
        if (group == 0xffffffffu) {
            if (Trace) ++opaque;
        } else if (group == 0) {
            reinterpret_cast<Word*>(coverage)->value = 0;
            if (Trace) ++clear;
        } else {
            for (unsigned i = 0; i < 4; ++i) coverage[i] = (coverage[i] * mask[i] + 255) >> 8;
            if (Trace) ++mixed;
        }
        coverage += 4;
        mask += 4;
        length -= 4;
    }
    for (; length; --length, ++coverage, ++mask) *coverage = (*coverage * *mask + 255) >> 8;
    if (Trace) {
        gnash_uniform_mask_profile[0] += opaque;
        gnash_uniform_mask_profile[1] += clear;
        gnash_uniform_mask_profile[2] += mixed;
    }
}

}
}
