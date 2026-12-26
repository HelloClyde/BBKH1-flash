#pragma once

#include <cstdint>

namespace gnash {
namespace h1 {

enum RasterMetric {
    clock_available, clock_fault, clock_wraps, clock_samples,
    render_total, transform_paths, prepare_paths, prepare_styles,
    fill_edges, fill_scanlines, stroke_edges, stroke_scanlines,
    mask_render, background_clear, same_shape_replacements,
    stroke_cache_hits, stroke_cache_misses, stroke_cache_bypasses,
    prepared_subshapes, prepared_paths, prepared_draws, display_bounds,
    shape_bounds, select_bounds, stroke_construction, stroke_raster_feed,
    stroke_combined, projected_path_hits, projected_path_misses,
    long_stroke_hits, long_stroke_misses, stroke_arc_hits,
    stroke_arc_misses, stroke_arc_reused_points, fill_coverage_hits,
    fill_coverage_misses, fill_coverage_overflows, fill_coverage_normalized,
    fill_clip_rejected, metric_count
};

extern "C" volatile std::uint32_t gnash_raster_profile[metric_count];
extern "C" volatile std::uint32_t gnash_detail_timing;
std::uint32_t rasterTicks();

class RasterTimer {
public:
    explicit RasterTimer(RasterMetric metric)
        : metric_(metric), active_(metric == render_total || gnash_detail_timing != 0),
          start_(active_ ? rasterTicks() : 0) {}
    ~RasterTimer()
    {
        if (active_) gnash_raster_profile[metric_] += rasterTicks() - start_;
    }

    RasterTimer(const RasterTimer&) = delete;
    RasterTimer& operator=(const RasterTimer&) = delete;

private:
    const RasterMetric metric_;
    const bool active_;
    const std::uint32_t start_;
};

}
}
