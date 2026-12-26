#pragma once

#include "audio.h"
#include "mask_rectangle.h"
#include <cstdint>

namespace gnash {
namespace h1 {

// AGG keeps fractional edge cells in the span even when their cover rounds
// to zero. The bitmap sampler uses that full span to round its coordinates.
template<class DrawSpan>
bool paintBitmapRectangle(const MaskRectangle& rectangle, const PixelMaskRectangle& clip,
                          DrawSpan drawSpan)
{
    constexpr int scale = 256;
    const auto subpixel = [](int twips) {
        const int units = (twips + 1) * 64;
        return (units + (units < 0 ? -2 : 2)) / 5;
    };
    const int x0 = std::max(clip.left * scale, subpixel(rectangle.left));
    const int y0 = std::max(clip.top * scale, subpixel(rectangle.top));
    const int x1 = std::min(clip.right * scale, subpixel(rectangle.right));
    const int y1 = std::min(clip.bottom * scale, subpixel(rectangle.bottom));
    if (x0 >= x1 || y0 >= y1) return true;

    const int left = x0 / scale;
    const int right = (x1 + scale - 1) / scale;
    const int top = y0 / scale;
    const int bottom = (y1 + scale - 1) / scale;
    const int len = right - left;
    std::uint8_t covers[32];
    if (len > static_cast<int>(sizeof covers)) return false;

    const int leftWidth = std::min(x1, (left + 1) * scale) - x0;
    const int rightWidth = x1 - (right - 1) * scale;
    const int rounding = rectangle.roundCoverageUp ? scale - 1 : 0;
    int lastHeight = 0;
    for (int y = top; y < bottom; ++y) {
        if (((y - top + 1) & 15) == 0) serviceAudioDuringWork();
        const int height = std::min(y1, (y + 1) * scale) - std::max(y0, y * scale);
        if (height != lastHeight) {
            const auto cover = [&](int width) {
                return std::min(255, (width * height + rounding) / scale);
            };
            std::fill_n(covers, len, cover(scale));
            covers[0] = cover(leftWidth);
            if (len > 1) covers[len - 1] = cover(rightWidth);
            lastHeight = height;
        }
        drawSpan(left, y, len, covers);
    }
    return true;
}

}
}
