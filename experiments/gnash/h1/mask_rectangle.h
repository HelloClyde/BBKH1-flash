#pragma once

#include <algorithm>
#include <initializer_list>

namespace gnash {
namespace h1 {

struct PixelMaskRectangle {
    int left, top, right, bottom;
};

struct MaskRectangle {
    int left, top, right, bottom;
    bool roundCoverageUp;
};

template<class Path>
bool getMaskRectangle(const Path& path, MaskRectangle& rectangle)
{
    const auto& edges = path.m_edges;
    if (edges.size() != 4 || (path.m_fill0 == 0) == (path.m_fill1 == 0) ||
            !std::all_of(edges.begin(), edges.end(), [](const auto& edge) { return edge.straight(); })) {
        return false;
    }
    const auto& start = path.ap;
    const auto& first = edges[0].ap;
    const auto& opposite = edges[1].ap;
    const auto& third = edges[2].ap;
    const auto& end = edges[3].ap;
    if (start.x != end.x || start.y != end.y || start.x == opposite.x ||
            start.y == opposite.y) return false;
    const bool horizontal = first.x == opposite.x && first.y == start.y &&
                            third.x == start.x && third.y == opposite.y;
    const bool vertical = first.x == start.x && first.y == opposite.y &&
                          third.x == opposite.x && third.y == start.y;
    if (!horizontal && !vertical) return false;

    constexpr int limit = 655360;
    for (int coordinate : {start.x, start.y, opposite.x, opposite.y}) {
        if (coordinate < -limit || coordinate > limit) return false;
    }
    const bool sameDirection = (opposite.x > start.x) == (opposite.y > start.y);
    const bool clockwise = horizontal == sameDirection;
    rectangle = {std::min(start.x, opposite.x), std::min(start.y, opposite.y),
                 std::max(start.x, opposite.x), std::max(start.y, opposite.y),
                 clockwise == (path.m_fill0 != 0)};
    return true;
}

template<class Renderer>
bool paintMaskRectangle(Renderer& renderer, const MaskRectangle& rectangle, int width,
                        int height, bool allowFractions, PixelMaskRectangle& pixels)
{
    constexpr int twipsPerPixel = 20;
    constexpr int subpixelScale = 256;
    const bool aligned = rectangle.left % twipsPerPixel == 0 && rectangle.top % twipsPerPixel == 0 &&
                         rectangle.right % twipsPerPixel == 0 && rectangle.bottom % twipsPerPixel == 0;
    if (!aligned && !allowFractions) return false;
    const typename Renderer::color_type white(255);
    if (aligned) {
        pixels = {std::max(0, rectangle.left / twipsPerPixel), std::max(0, rectangle.top / twipsPerPixel),
                  std::min(width, rectangle.right / twipsPerPixel), std::min(height, rectangle.bottom / twipsPerPixel)};
        if (pixels.left < pixels.right && pixels.top < pixels.bottom)
            renderer.copy_bar(pixels.left, pixels.top, pixels.right - 1, pixels.bottom - 1, white);
        return true;
    }

    const auto subpixel = [](int twips) {
        const int scaled = twips * 64;
        return (scaled + (scaled < 0 ? -2 : 2)) / 5;
    };
    const int x0 = std::max(0, subpixel(rectangle.left));
    const int y0 = std::max(0, subpixel(rectangle.top));
    const int x1 = std::min(width * subpixelScale, subpixel(rectangle.right));
    const int y1 = std::min(height * subpixelScale, subpixel(rectangle.bottom));
    if (x0 >= x1 || y0 >= y1) {
        pixels = {};
        return true;
    }
    const int firstFull = (x0 + subpixelScale - 1) / subpixelScale;
    const int pastFull = x1 / subpixelScale;
    pixels = {x0 / subpixelScale, y0 / subpixelScale, (x1 + subpixelScale - 1) / subpixelScale,
              (y1 + subpixelScale - 1) / subpixelScale};
    // The original AGG rasterizer shifts a signed area before taking its
    // absolute value. Negative areas therefore round up at partial pixels.
    const int rounding = rectangle.roundCoverageUp ? subpixelScale - 1 : 0;
    for (int y = pixels.top; y < pixels.bottom; ++y) {
        const int dy = std::min(y1, (y + 1) * subpixelScale) - std::max(y0, y * subpixelScale);
        const auto paint = [&](int left, int right, int dx) {
            const int cover = std::min(255, (dx * dy + rounding) / subpixelScale);
            if (cover) renderer.blend_hline(left, y, right, white, cover);
        };
        if (pixels.left < firstFull)
            paint(pixels.left, pixels.left, std::min(x1, firstFull * subpixelScale) - x0);
        if (firstFull < pastFull) paint(firstFull, pastFull - 1, subpixelScale);
        if (pastFull < pixels.right && pastFull >= firstFull)
            paint(pastFull, pastFull, x1 - pastFull * subpixelScale);
    }
    return true;
}

}
}
