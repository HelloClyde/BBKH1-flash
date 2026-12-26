#pragma once

#include "agg_path_storage.h"
#include "agg_rasterizer_scanline_aa.h"
#include "raster_profile.h"
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <vector>

namespace gnash {
namespace h1 {

// Cache projected outlines; clipping, AA and blending still happen per draw.
class StrokeCache {
public:
    enum class Outcome { hit, miss, bypass };

    template<class Stroke>
    Outcome add(agg::rasterizer_scanline_aa<>& raster,
                const agg::path_storage& path, Stroke& stroke)
    {
        const unsigned count = path.total_vertices();
        if (count > max_input) {
            RasterTimer timer(stroke_combined);
            raster.add_path(stroke);
            return Outcome::bypass;
        }
        const bool large = count > small_input;
        const unsigned limit = large ? max_outline : small_outline;

        const Parameters parameters = {{
            binary(stroke.width()), binary(stroke.miter_limit()),
            binary(stroke.inner_miter_limit()), binary(stroke.approximation_scale()),
            binary(stroke.shorten()), stroke.line_cap(), stroke.line_join(), stroke.inner_join(),
        }};
        std::uint32_t hash = 2166136261u;
        for (const auto value : parameters) hashWord(hash, value);
        for (unsigned i = 0; i < count; ++i) {
            double x = 0, y = 0;
            const unsigned command = path.vertex(i, &x, &y);
            const Source source{command, agg::is_vertex(command) ? binary(x) : 0,
                                         agg::is_vertex(command) ? binary(y) : 0};
            input_[i] = source;
            hashWord(hash, source.command);
            hashWord(hash, source.x);
            hashWord(hash, source.y);
        }
        // Fixed-point screen coordinates frequently have zero low mantissa
        // bits. Mix the full key before choosing a cache slot.
        hash ^= hash >> 16;
        hash *= 0x7feb352du;
        hash ^= hash >> 15;
        auto& entry = large ? largeCache_[hash % largeCache_.size()] : cache_[hash % cache_.size()];
        if (entry.valid && entry.hash == hash && entry.parameters == parameters &&
            entry.input.size() == count &&
            std::equal(entry.input.begin(), entry.input.end(), input_.begin())) {
            if (large) ++gnash_raster_profile[long_stroke_hits];
            emit(raster, entry.outline);
            return Outcome::hit;
        }

        entry.valid = false;
        entry.outline.clear();
        {
            RasterTimer timer(stroke_construction);
            stroke.rewind(0);
            while (entry.outline.size() <= limit) {
                double x = 0, y = 0;
                const unsigned command = stroke.vertex(&x, &y);
                if (agg::is_stop(command)) break;
                Outline point{0, 0, command};
                if (agg::is_vertex(command)) {
                    point.x = agg::ras_conv_int::upscale(x);
                    point.y = agg::ras_conv_int::upscale(y);
                }
                entry.outline.push_back(point);
            }
        }
        emit(raster, entry.outline);
        if (entry.outline.size() > limit) {
            // The generated prefix was already submitted. Stream the tail
            // without expanding the cache or restarting the outline.
            RasterTimer timer(stroke_combined);
            for (;;) {
                double x = 0, y = 0;
                const auto command = stroke.vertex(&x, &y);
                if (agg::is_stop(command)) break;
                raster.add_vertex(x, y, command);
            }
            return Outcome::bypass;
        }

        entry.input.assign(input_.begin(), input_.begin() + count);
        entry.parameters = parameters;
        entry.hash = hash;
        entry.valid = true;
        if (large) ++gnash_raster_profile[long_stroke_misses];
        return Outcome::miss;
    }

private:
    using Parameters = std::array<std::uint64_t, 8>;
    static constexpr unsigned small_input = 96;
    static constexpr unsigned small_outline = 384;
    static constexpr unsigned max_input = 512;
    static constexpr unsigned max_outline = 4096;

    struct Source {
        unsigned command;
        std::uint64_t x, y;

        bool operator==(const Source& other) const
        {
            return command == other.command && x == other.x && y == other.y;
        }
    };

    struct Outline {
        int x, y;
        unsigned command;
    };

    struct Entry {
        Parameters parameters{};
        std::vector<Source> input;
        std::vector<Outline> outline;
        std::uint32_t hash = 0;
        bool valid = false;
    };

    static std::uint64_t binary(double value)
    {
        std::uint64_t bits;
        static_assert(sizeof(bits) == sizeof(value), "AGG requires 64-bit doubles");
        std::memcpy(&bits, &value, sizeof(bits));
        return bits;
    }

    static void hashWord(std::uint32_t& hash, std::uint64_t value)
    {
        hash = (hash ^ static_cast<std::uint32_t>(value)) * 16777619u;
        hash = (hash ^ static_cast<std::uint32_t>(value >> 32)) * 16777619u;
    }

    static void draw(agg::rasterizer_scanline_aa<>& raster, const Outline& point)
    {
        if (agg::is_move_to(point.command)) raster.move_to(point.x, point.y);
        else if (agg::is_vertex(point.command)) raster.line_to(point.x, point.y);
        else if (agg::is_close(point.command)) raster.close_polygon();
    }

    static void emit(agg::rasterizer_scanline_aa<>& raster, const std::vector<Outline>& outline)
    {
        RasterTimer timer(stroke_raster_feed);
        for (const auto& point : outline) draw(raster, point);
    }

    std::array<Source, max_input> input_{};
    std::array<Entry, 64> cache_{};
    std::array<Entry, 8> largeCache_{};
};

}
}
