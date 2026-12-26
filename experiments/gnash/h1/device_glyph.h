/* Opaque H1 device glyphs from the bundled 16-dot font. GPL-3.0-or-later. */
#pragma once

#include <algorithm>
#include <array>
#include <cstdint>

namespace gnash {
namespace h1 {

struct DeviceGlyphBitmap {
    static constexpr int side = 16;
    static constexpr int unit = 64;
    static constexpr int baseline = 14;
    std::array<std::uint16_t, side> rows;
    unsigned width;
};

// First pixel whose center is on or after a boundary in output twips.
inline int glyphPixelBoundary(int twips)
{
    const int whole = twips / 20, fraction = twips % 20;
    return whole + (fraction > 10) - (fraction <= -10);
}

template<class Span>
unsigned copyDeviceGlyph(const DeviceGlyphBitmap& glyph,
                         const std::array<int, 17>& x, const std::array<int, 17>& y,
                         int left, int top, int right, int bottom, Span span)
{
    unsigned spans = 0;
    for (int row = 0; row < DeviceGlyphBitmap::side; ++row) {
        const int firstY = std::max(top, y[row]), endY = std::min(bottom, y[row + 1]);
        if (firstY >= endY || !glyph.rows[row]) continue;
        unsigned column = 0;
        const auto bits = glyph.rows[row];
        while (column < glyph.width) {
            if (!(bits & (0x8000u >> column))) {
                ++column;
                continue;
            }
            const int firstX = std::max(left, x[column]);
            do { ++column; } while (column < glyph.width && (bits & (0x8000u >> column)));
            const int endX = std::min(right, x[column]);
            if (firstX >= endX) continue;
            for (int pixelY = firstY; pixelY < endY; ++pixelY) {
                span(firstX, pixelY, endX - firstX);
                ++spans;
            }
        }
    }
    return spans;
}

}
}
