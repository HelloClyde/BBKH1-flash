#pragma once

#include "raster_profile.h"
#include <array>
#include <cstring>

namespace gnash {
namespace h1 {

// AGG computes round-join and cap samples from local normals. The center
// doesn't enter those calculations. Cache the double offsets before adding it.
class StrokeArcCache {
public:
    template<class Emit, class Generate>
    static void draw(bool cap, double dx1, double dy1, double dx2, double dy2,
                     double width, double scale, double x, double y,
                     Emit emit, Generate generate)
    {
        const Key key{{bits(dx1), bits(dy1), bits(dx2), bits(dy2),
                       bits(width), bits(scale), cap}};
        auto& entry = instance().entries_[index(key)];
        if (entry.valid && entry.key == key) {
            ++gnash_raster_profile[stroke_arc_hits];
            gnash_raster_profile[stroke_arc_reused_points] += entry.count;
            for (unsigned i = 0; i < entry.count; ++i) {
                emit(x + entry.offsets[i].x, y + entry.offsets[i].y);
            }
            return;
        }

        ++gnash_raster_profile[stroke_arc_misses];
        unsigned count = 0;
        generate([&](double ox, double oy) {
            if (count < entry.offsets.size()) entry.offsets[count] = {ox, oy};
            ++count;
            emit(x + ox, y + oy);
        });
        entry.valid = count <= entry.offsets.size();
        if (entry.valid) {
            entry.key = key;
            entry.count = count;
        }
    }

private:
    using Key = std::array<std::uint64_t, 7>;

    struct Offset {
        double x, y;
    };

    struct Entry {
        Key key{};
        std::array<Offset, 6> offsets{};
        unsigned count = 0;
        bool valid = false;
    };

    static constexpr unsigned capacity = 512;
    std::array<Entry, capacity> entries_{};

    static StrokeArcCache& instance()
    {
        static StrokeArcCache cache;
        return cache;
    }

    static std::uint64_t bits(double value)
    {
        std::uint64_t result;
        static_assert(sizeof(result) == sizeof(value), "AGG requires 64-bit doubles");
        std::memcpy(&result, &value, sizeof(result));
        return result;
    }

    static unsigned index(const Key& key)
    {
        std::uint32_t hash = 2166136261u;
        for (auto part : key) {
            hash = (hash ^ static_cast<std::uint32_t>(part)) * 16777619u;
            hash = (hash ^ static_cast<std::uint32_t>(part >> 32)) * 16777619u;
        }
        hash ^= hash >> 16;
        hash *= 0x7feb352du;
        hash ^= hash >> 15;
        return hash % capacity;
    }
};

}
}
