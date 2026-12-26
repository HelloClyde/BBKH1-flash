#pragma once

#include "Geometry.h"
#include "SWFMatrix.h"
#include "raster_profile.h"
#include <array>
#include <vector>

namespace gnash {
namespace h1 {

// An immutable SWF subshape may appear at many positions. Cache only exact
// projections, including the full rounded stage and instance matrix.
class ProjectionCache {
public:
    using Paths = std::vector<Path>;

    struct Projection {
        Paths paths;
        geometry::Range2d<int> fillBounds;
    };

    const Projection& resolve(std::uint32_t identity, std::size_t edges,
                              const SWFMatrix& matrix, const Paths& paths, Projection& scratch)
    {
        if (!identity || edges > 128 || paths.size() > 8) {
            project(matrix, paths, scratch.paths);
            return scratch;
        }
        auto& entry = entries_[slot(identity, matrix)];
        if (entry.identity == identity && entry.matrix == matrix) {
            ++gnash_raster_profile[projected_path_hits];
            return entry.projection;
        }
        ++gnash_raster_profile[projected_path_misses];
        entry.identity = 0;
        project(matrix, paths, entry.projection.paths);
        entry.projection.fillBounds = fillBounds(entry.projection.paths);
        entry.matrix = matrix;
        entry.identity = identity;
        return entry.projection;
    }

    static void project(const SWFMatrix& matrix, const Paths& source, Paths& target)
    {
        RasterTimer timer(transform_paths);
        target = source;
        for (auto& path : target) path.transform(matrix);
    }

private:
    static geometry::Range2d<int> fillBounds(const Paths& paths)
    {
        geometry::Range2d<int> bounds;
        for (const auto& path : paths) {
            if (!path.m_fill0 && !path.m_fill1) continue;
            bounds.expandTo(path.ap.x, path.ap.y);
            for (const auto& edge : path.m_edges) {
                bounds.expandTo(edge.ap.x, edge.ap.y);
                if (!edge.straight()) bounds.expandTo(edge.cp.x, edge.cp.y);
            }
        }
        if (bounds.isNull()) return bounds;
        // Quadratic curves stay inside their control-point envelope. Two
        // pixels also cover division rounding and AGG's fill offset.
        return geometry::Range2d<int>(bounds.getMinX() / 20 - 2, bounds.getMinY() / 20 - 2,
                                      bounds.getMaxX() / 20 + 2, bounds.getMaxY() / 20 + 2);
    }

    struct Entry {
        std::uint32_t identity = 0;
        SWFMatrix matrix;
        Projection projection;
    };

    static constexpr std::size_t entry_count = 256;

    static std::size_t slot(std::uint32_t identity, const SWFMatrix& matrix)
    {
        std::uint32_t key = identity;
        for (auto component : {matrix.a(), matrix.b(), matrix.c(), matrix.d(), matrix.tx(), matrix.ty()}) {
            key = (key ^ static_cast<std::uint32_t>(component)) * 16777619u;
        }
        key ^= key >> 16;
        key *= 0x7feb352du;
        key ^= key >> 15;
        return key % entry_count;
    }

    std::array<Entry, entry_count> entries_{};
};

}
}
