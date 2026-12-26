#pragma once

#include "SWFMatrix.h"
#include "agg_rasterizer_sl_clip.h"
#include "audio.h"
#include <array>
#include <cstdint>
#include <limits>

namespace gnash {
namespace h1 {

// Cache the integer vertices produced by the original AGG curves before
// clipping. Each key names an immutable source path and its exact projection.
class ExactCurveCache {
public:
    template<class Raster, class ProduceCurve>
    bool draw(Raster& raster, std::uint32_t identity, unsigned path, const SWFMatrix& matrix,
              ProduceCurve produceCurve, volatile std::uint32_t* profile)
    {
        const Key key{{identity, path, static_cast<std::uint32_t>(matrix.a()),
            static_cast<std::uint32_t>(matrix.b()), static_cast<std::uint32_t>(matrix.c()),
            static_cast<std::uint32_t>(matrix.d()), static_cast<std::uint32_t>(matrix.tx()),
            static_cast<std::uint32_t>(matrix.ty())}};
        if (profile) ++profile[0];
        auto& entry = entries_[slot(key)];
        if (entry.key == key) {
            if (!entry.count) return false;
            for (unsigned i = 0; i < entry.count; ++i) {
                if ((i & 63u) == 63u) serviceAudioDuringEdges();
                const auto offset = entry.offsets[i];
                emit(raster, entry.originX + offset.x, entry.originY + offset.y, entry.command(i));
            }
            if (profile) {
                ++profile[1];
                profile[5] += entry.count;
            }
            return true;
        }

        entry.key = key;
        entry.count = 0;
        bool overflow = false;
        produceCurve([&](auto& curve) {
            double x = 0, y = 0;
            curve.rewind(0);
            unsigned command, count = 0;
            while (!agg::is_stop(command = curve.vertex(&x, &y))) {
                if ((++count & 63u) == 0) serviceAudioDuringEdges();
                if (!agg::is_vertex(command) && !agg::is_close(command)) continue;
                const auto kind = agg::is_move_to(command) ? move : agg::is_vertex(command) ? line : close;
                const int screenX = kind == close ? 0 : agg::ras_conv_int::upscale(x);
                const int screenY = kind == close ? 0 : agg::ras_conv_int::upscale(y);
                emit(raster, screenX, screenY, kind);
                if (!overflow) overflow = !entry.store(screenX, screenY, kind);
            }
        });
        if (overflow) entry.count = 0;
        if (profile) ++profile[overflow ? 3 : 2];
        return true;
    }

private:
    using Key = std::array<std::uint32_t, 8>;
    enum Command : unsigned { move, line, close };
    struct Offset { std::int16_t x, y; };
    struct Entry {
        static constexpr unsigned capacity = 192;
        static constexpr unsigned commandsPerWord = 16;
        Key key{};
        unsigned count = 0;
        int originX, originY;
        std::array<Offset, capacity> offsets;
        std::array<std::uint32_t, capacity / commandsPerWord> commands;

        Command command(unsigned i) const
        {
            return static_cast<Command>((commands[i / commandsPerWord] >>
                (2 * (i % commandsPerWord))) & 3u);
        }

        bool store(int x, int y, Command kind)
        {
            if (count == capacity) return false;
            if (!count) {
                originX = x;
                originY = y;
            }
            // Offsets are measured from the first point in original AGG subpixels.
            const auto dx = kind == close ? 0 : std::int64_t(x) - originX;
            const auto dy = kind == close ? 0 : std::int64_t(y) - originY;
            constexpr auto min = std::numeric_limits<std::int16_t>::min();
            constexpr auto max = std::numeric_limits<std::int16_t>::max();
            if (dx < min || dx > max || dy < min || dy > max) return false;
            auto& word = commands[count / commandsPerWord];
            const auto offset = 2 * (count % commandsPerWord);
            if (offset == 0) word = 0;
            word |= static_cast<unsigned>(kind) << offset;
            offsets[count++] = {static_cast<std::int16_t>(dx), static_cast<std::int16_t>(dy)};
            return true;
        }
    };

    template<class Raster>
    static void emit(Raster& raster, int x, int y, Command kind)
    {
        if (kind == move) raster.move_to(x, y);
        else if (kind == line) raster.line_to(x, y);
        else raster.add_vertex(0, 0, agg::path_cmd_end_poly | agg::path_flags_close);
    }

    static unsigned slot(const Key& key)
    {
        unsigned hash = 2166136261u;
        for (auto part : key) hash = (hash ^ part) * 16777619u;
        return (hash ^ (hash >> 16)) & (entryCount - 1);
    }

    static constexpr unsigned entryCount = 128;
    std::array<Entry, entryCount> entries_;
};

}
}
