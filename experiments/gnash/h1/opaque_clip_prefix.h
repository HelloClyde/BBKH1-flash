#pragma once

#include "Range2d.h"

namespace gnash {
namespace h1 {

using OpaquePrefixClip = geometry::Range2d<int>;

inline unsigned opaquePrefixArea(const OpaquePrefixClip& clip)
{
    return (clip.getMaxX() - clip.getMinX() + 1) *
           (clip.getMaxY() - clip.getMinY() + 1);
}

template<class Clips>
unsigned opaquePrefixStrips(const OpaquePrefixClip& dirty, const OpaquePrefixClip& cover, Clips& strips)
{
    if (!dirty.isFinite() || !cover.isFinite() ||
            cover.getMaxX() - cover.getMinX() < 4 || cover.getMaxY() - cover.getMinY() < 4) return 0;
    const auto area = opaquePrefixArea(dirty);
    if (area < 16000) return 0;
    // Leave the original rasterization active just inside the opaque edge.
    const OpaquePrefixClip inner(cover.getMinX() + 2, cover.getMinY() + 2,
                                 cover.getMaxX() - 2, cover.getMaxY() - 2);
    const auto cut = Intersection(dirty, inner);
    if (!cut.isFinite()) return 0;
    const auto removed = opaquePrefixArea(cut);
    if (removed < area * 3 / 4) return 0;

    strips.clear();
    const auto left = dirty.getMinX(), top = dirty.getMinY();
    const auto right = dirty.getMaxX(), bottom = dirty.getMaxY();
    if (top < cut.getMinY()) strips.emplace_back(left, top, right, cut.getMinY() - 1);
    if (cut.getMaxY() < bottom) strips.emplace_back(left, cut.getMaxY() + 1, right, bottom);
    if (left < cut.getMinX()) strips.emplace_back(left, cut.getMinY(), cut.getMinX() - 1, cut.getMaxY());
    if (cut.getMaxX() < right) strips.emplace_back(cut.getMaxX() + 1, cut.getMinY(), right, cut.getMaxY());
    return removed;
}

}
}
