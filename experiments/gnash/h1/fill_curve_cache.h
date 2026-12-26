#pragma once

#include "SWFMatrix.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <vector>

extern "C" {
extern bool gnash_fill_curve_cache;
extern volatile std::uint32_t gnash_fill_curve_profile[4];
}

namespace gnash {
namespace h1 {

// Keep quantized curve vertices before clipping, so a hit can be reused
// for a different dirty rectangle. Each entry belongs to one immutable path.
class FillCurveCache {
public:
    static constexpr int coordinateLimit = 1 << 18;

    struct Bounds {
        int left = coordinateLimit, top = coordinateLimit;
        int right = -coordinateLimit, bottom = -coordinateLimit;

        void include(int x, int y)
        {
            left = std::min(left, x);
            top = std::min(top, y);
            right = std::max(right, x);
            bottom = std::max(bottom, y);
        }
    };

    template<class Raster, class Feed>
    bool draw(Raster& raster, std::uint32_t identity, std::size_t path,
              const SWFMatrix* projection, int limit, Feed feed)
    {
        if (!gnash_fill_curve_cache || !identity || !projection) return feed(raster, nullptr);

        const Key key{{identity, static_cast<std::uint32_t>(path),
            static_cast<std::uint32_t>(projection->a()), static_cast<std::uint32_t>(projection->b()),
            static_cast<std::uint32_t>(projection->c()), static_cast<std::uint32_t>(projection->d()),
            phase(projection->tx()), phase(projection->ty()), static_cast<std::uint32_t>(limit)}};
        auto& entry = entries_[slot(key)];
        const std::int64_t dx = std::int64_t(projection->tx()) - entry.x;
        const std::int64_t dy = std::int64_t(projection->ty()) - entry.y;

        if (entry.key == key && canShift(entry.bounds.left, entry.bounds.right, dx) &&
                canShift(entry.bounds.top, entry.bounds.bottom, dy)) {
            if (entry.points.empty()) return feed(raster, nullptr);
            const int x = static_cast<int>(dx) / 5 * 64;
            const int y = static_cast<int>(dy) / 5 * 64;
            const auto& first = entry.points.front();
            raster.move_to(first.x + x, first.y + y);
            for (std::size_t i = 1; i < entry.points.size(); ++i) {
                const auto& point = entry.points[i];
                raster.line_to(point.x + x, point.y + y);
            }
            ++gnash_fill_curve_profile[0];
            gnash_fill_curve_profile[2] += (x || y);
            gnash_fill_curve_profile[3] += entry.points.size();
            return true;
        }

        ++gnash_fill_curve_profile[1];
        entry.key = {};
        entry.bounds = {};
        entry.points.clear();
        Capture<Raster> capture{raster, entry.points};
        if (!feed(capture, &entry.bounds)) return false;
        if (capture.overflow) entry.points.clear();
        entry.key = key;
        entry.x = projection->tx();
        entry.y = projection->ty();
        return true;
    }

private:
    using Key = std::array<std::uint32_t, 9>;

    struct Point { int x, y; };
    struct Entry {
        Key key{};
        Bounds bounds;
        int x = 0, y = 0;
        std::vector<Point> points;
    };

    template<class Raster>
    struct Capture {
        Raster& raster;
        std::vector<Point>& points;
        bool overflow = false;

        void move_to(int x, int y)
        {
            raster.move_to(x, y);
            append(x, y);
        }

        void line_to(int x, int y)
        {
            raster.line_to(x, y);
            append(x, y);
        }

        void append(int x, int y)
        {
            constexpr std::size_t vertexLimit = 512;
            if (points.size() < vertexLimit) points.push_back({x, y});
            else overflow = true;
        }
    };

    static unsigned phase(int translation)
    {
        const int remainder = translation % 5;
        return remainder < 0 ? remainder + 5 : remainder;
    }

    static bool canShift(int lower, int upper, std::int64_t delta)
    {
        if (!delta) return true;
        const auto low = lower + delta, high = upper + delta;
        if (low < -coordinateLimit || high > coordinateLimit) return false;
        // Quantization is translation invariant on the same five-twip phase.
        // Midpoints round toward zero, so a shifted axis must keep all
        // control points on the same side of the -1 twip pixel-rounding origin.
        return (lower >= -1 && low >= -1) || (upper <= -1 && high <= -1);
    }

    static std::size_t slot(const Key& key)
    {
        std::uint32_t hash = 2166136261u;
        for (auto word : key) hash = (hash ^ word) * 16777619u;
        hash ^= hash >> 16;
        hash *= 0x7feb352du;
        hash ^= hash >> 15;
        return hash % 96;
    }

    std::array<Entry, 96> entries_{};
};

}
}
