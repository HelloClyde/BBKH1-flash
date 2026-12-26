#pragma once

#include <algorithm>
#include <cstdint>

namespace gnash {
namespace h1 {

// Opaque grayscale grain can be flattened to its mean without changing
// fill coverage. Inspect every texel before applying the approximation.
inline bool meanGrayTexture(const std::uint8_t* pixels, unsigned width, unsigned height,
                            int stride, std::uint8_t& mean)
{
    if (!pixels || width < 8 || width > 32 || height < 8 || height > 32 ||
            stride < static_cast<int>(width * 3)) return false;
    unsigned low = 255, high = 0, sum = 0;
    for (unsigned y = 0; y < height; ++y) {
        const auto* pixel = pixels + y * stride;
        for (unsigned x = 0; x < width; ++x, pixel += 3) {
            const unsigned gray = pixel[0];
            if (gray != pixel[1] || gray != pixel[2]) return false;
            low = std::min(low, gray);
            high = std::max(high, gray);
            sum += gray;
        }
    }
    if (high - low > 40) return false;
    const unsigned area = width * height;
    mean = static_cast<std::uint8_t>((sum + area / 2) / area);
    return true;
}

}
}
