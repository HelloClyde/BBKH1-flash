#pragma once

#include <cstdint>

extern "C" volatile std::uint32_t gnash_compound_group_profile[3];

namespace gnash {
namespace h1 {

template<class Color>
inline void addSolidLayerPixel(Color& pixel, std::uint8_t& used, unsigned cover, const Color& color)
{
    const unsigned remaining = 255u - used;
    if (cover > remaining) cover = remaining;
    if (cover) {
        pixel.add(color, cover);
        used += cover;
    }
}

// The compound renderer clears both arrays before adding any styles.
// A zero coverage byte therefore also identifies a transparent mix pixel.
template<bool Trace, class Color>
inline void addSolidLayer(Color* pixels, std::uint8_t* used, const std::uint8_t* covers,
                          int length, const Color& color)
{
    struct __attribute__((packed, may_alias)) Word { std::uint32_t value; };
    unsigned copied = 0, saturated = 0, mixed = 0;
    while (length >= 4) {
        auto* usedGroup = reinterpret_cast<Word*>(used);
        const auto assigned = usedGroup->value;
        if (assigned == 0xffffffffu) {
            if (Trace) ++saturated;
        } else if (!assigned && reinterpret_cast<const Word*>(covers)->value == 0xffffffffu) {
            pixels[0] = color;
            pixels[1] = color;
            pixels[2] = color;
            pixels[3] = color;
            usedGroup->value = 0xffffffffu;
            if (Trace) ++copied;
        } else {
            for (unsigned i = 0; i < 4; ++i) addSolidLayerPixel(pixels[i], used[i], covers[i], color);
            if (Trace) ++mixed;
        }
        pixels += 4;
        used += 4;
        covers += 4;
        length -= 4;
    }
    for (; length; --length, ++pixels, ++used, ++covers) addSolidLayerPixel(*pixels, *used, *covers, color);
    if (Trace) {
        gnash_compound_group_profile[0] += copied;
        gnash_compound_group_profile[1] += saturated;
        gnash_compound_group_profile[2] += mixed;
    }
}

}
}
