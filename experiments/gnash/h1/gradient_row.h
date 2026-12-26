#pragma once

#include <cstdint>

namespace gnash {
namespace h1 {

// The affine X coordinate is independent of screen X for a vertical linear
// gradient. Evaluate it at the same half-pixel and round to AGG's 1/256 pixel.
inline bool verticalGradientSubpixel(int y, int slope, int offset, int& x)
{
    if (y < -32768 || y > 32767) return false;
    const std::int64_t numerator = std::int64_t(slope) * (2 * y + 1) +
                                   std::int64_t(offset) * 131072;
    const std::int64_t rounded = (numerator + (numerator < 0 ? -256 : 256)) / 512;
    if (rounded < INT32_MIN || rounded > INT32_MAX) return false;
    x = static_cast<int>(rounded);
    return true;
}

}
}
