#pragma once

#include "FillStyle.h"
#include "SWFCxForm.h"

#include <algorithm>
#include <array>
#include <cassert>
#include <cstdint>
#include <memory>

extern "C" {
extern bool gnash_gradient_lut_cache;
extern volatile std::uint32_t gnash_gradient_lut_profile[3];
}

namespace gnash {
namespace h1 {

template<class Lut>
class GradientLutCache {
public:
    struct Table {
        std::shared_ptr<const Lut> lut;
        bool premultiply;
    };

    Table resolve(const GradientFill& fill, const SWFCxForm& cx)
    {
        const auto count = fill.recordCount();
        assert(count > 1);
        if (!gnash_gradient_lut_cache || count < 2 || count > maxStops) {
            ++gnash_gradient_lut_profile[2];
            return build(count, [&](std::size_t i) { return transformed(fill.record(i), cx); });
        }

        std::array<Stop, maxStops> stops;
        std::uint32_t hash = 2166136261u;
        bool distinct = false;
        for (std::size_t i = 0; i < count; ++i) {
            const auto stop = transformed(fill.record(i), cx);
            stops[i] = stop;
            hash = (hash ^ stop.ratio) * 16777619u;
            hash = (hash ^ stop.rgba) * 16777619u;
            distinct |= (i != 0 && stop.ratio != stops[0].ratio);
        }

        // AGG does not populate a color table when duplicate stops leave
        // fewer than two distinct offsets. Keep that case out of the cache.
        auto source = [&](std::size_t i) { return stops[i]; };
        if (!distinct) {
            ++gnash_gradient_lut_profile[2];
            return build(count, source);
        }

        hash ^= hash >> 16;
        hash *= 0x7feb352du;
        hash ^= hash >> 15;
        auto& entry = entries_[hash % entries_.size()];
        if (entry.count == count && entry.hash == hash &&
                std::equal(stops.begin(), stops.begin() + count, entry.stops.begin())) {
            ++gnash_gradient_lut_profile[0];
            return entry.table;
        }

        auto value = build(count, source);
        std::copy_n(stops.begin(), count, entry.stops.begin());
        entry.count = count;
        entry.hash = hash;
        entry.table = value;
        ++gnash_gradient_lut_profile[1];
        return value;
    }

private:
    static constexpr unsigned maxStops = 16;

    struct Stop {
        unsigned ratio;
        std::uint32_t rgba;
        bool operator==(const Stop& right) const { return ratio == right.ratio && rgba == right.rgba; }
    };

    struct Entry {
        std::size_t count = 0;
        std::uint32_t hash = 0;
        std::array<Stop, maxStops> stops;
        Table table{};
    };

    static Stop transformed(const GradientRecord& record, const SWFCxForm& cx)
    {
        const rgba color = cx.transform(record.color);
        return {record.ratio, std::uint32_t(color.m_r) | (std::uint32_t(color.m_g) << 8) |
                              (std::uint32_t(color.m_b) << 16) | (std::uint32_t(color.m_a) << 24)};
    }

    template<class Source>
    static Table build(std::size_t count, Source source)
    {
        auto lut = std::make_shared<Lut>();
        lut->remove_all();
        bool premultiply = false;
        using Color = typename Lut::color_type;
        for (std::size_t i = 0; i < count; ++i) {
            const Stop stop = source(i);
            const auto color = stop.rgba;
            const unsigned alpha = color >> 24;
            premultiply |= alpha != 255;
            lut->add_color(stop.ratio / 255.0,
                           Color(color & 255, (color >> 8) & 255, (color >> 16) & 255, alpha));
        }
        lut->build_lut();
        return {std::move(lut), premultiply};
    }

    std::array<Entry, 32> entries_{};
};

}
}
