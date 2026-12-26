/* Independent H1 Gnash runtime diagnostic. GPL-3.0-or-later. */
#include "gnashconfig.h"
#include "Renderer_agg.h"
#include "Movie.h"
#include "MovieFactory.h"
#include "MovieClip.h"
#include "RunResources.h"
#include "StreamProvider.h"
#include "VirtualClock.h"
#include "movie_root.h"
#include "parser/movie_definition.h"
#include "parser/SWFMovieDefinition.h"
#include "swf/DefaultTagLoaders.h"
#include "swf/TagLoadersTable.h"
#include "rc.h"
#include "log.h"
#include "GnashKey.h"
#include "h1_sdk.h"
#include "src/platform/game_input.h"
#include "src/platform/profile_clock.h"
#include "src/platform/touch.h"
#include "raster_profile.h"
#include "gnash_sidecar.h"
#include "audio.h"
#include "jpeg_ipu.h"
#include "keyboard_tap.h"
#include "SDL_timer.h"
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <iconv.h>
#include <iterator>
#include <memory>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

extern "C" {
volatile uint32_t gnash_exit_dialog = 0; // hidden, waiting for release, native dialog
volatile int gnash_exit_result = 0;
volatile uint32_t flash_core_result[64] = {0x53544431, 1};
// Largest intervals paired across both clocks, followed by cumulative TCU time.
volatile std::uint32_t gnash_pacing_profile[6][5] = {};
// Token, direction (up = 1, down = 2), x, two y coordinates, before and after RGB strips.
volatile std::uint32_t gnash_motion_request[69] = {};
// The token is published last, after the result and its phase timings.
volatile std::uint32_t gnash_motion_result[12] = {};
// Poll during long work every two H1 ticks (50 ms). Zero is the test control.
volatile std::uint32_t gnash_work_keyboard_spacing = 2;
volatile std::uint32_t gnash_work_keyboard_profile[2] = {};
volatile std::uint32_t gnash_direction_repeat_mode = 1;
volatile std::uint32_t gnash_direction_repeat_count = 0;
volatile std::uint32_t gnash_filter_stationary_touch_move = 1;
volatile std::uint32_t gnash_associative_fill_coverage = 0;
volatile std::uint32_t gnash_reuse_keyboard_levels = 0;
volatile std::uint32_t gnash_native_keyboard_scans = 0;
volatile std::uint32_t gnash_fine_playback_clock = 0;
volatile std::uint32_t gnash_minimum_logic_spacing = 0;
volatile std::uint32_t gnash_discarded_frame_deadlines = 0;
volatile std::uint32_t gnash_fast_stroke_projection_lookup = 0;
volatile std::uint32_t gnash_rect_mask_fast_path = 0;
#ifdef GNASH_H1_DIAG_BITMAP_SPANS
volatile std::uint32_t gnash_bitmap_span_mode = 0;
volatile std::uint32_t gnash_bitmap_span_profile[8] = {};
#endif
// Trusted RTC reads, coarse fallbacks while requested, and worst clock difference.
volatile std::uint32_t gnash_playback_clock_profile[3] = {};
// Synthetic moves sent/skipped, firmware moves sent, and TCU ticks for move/click dispatch.
volatile std::uint32_t gnash_touch_move_profile[5] = {};
bool gnash_defer_jpeg2 = true;
bool gnash_bound_long_mp3_pcm = true;
extern bool gnash_checkpoint_glyphs_enabled;
extern volatile std::uint32_t h1ns_heap_reserved, h1ns_heap_blocks;
// First parsed tag reaching each MiB of the source, with its application heap state.
volatile std::uint32_t gnash_loader_heap_samples[16][4] = {};
// Bytes and frames at initial display, then current bytes, frames and parser passes.
volatile std::uint32_t gnash_progressive_load[5] = {};
bool gnash_progressive_loading = false;
bool gnash_share_cws_assets = false;
bool gnash_defer_sprite_timelines = false;
// Vertex and table hits, exhausted reserves, peak live vertices and tables.
volatile std::uint32_t gnash_path_block_pool[5] = {};
volatile std::uint32_t gnash_deferred_jpeg2[3] = {};
volatile std::uint32_t gnash_deferred_jpeg3[3] = {};
// Completed interval samples indexed by the logic and visible frame sequences.
volatile std::uint32_t gnash_interval_count[2] = {};
volatile std::uint32_t gnash_interval_tcu[2][1024] = {};
volatile std::uint32_t gnash_slow_visible_count = 0;
volatile std::uint32_t gnash_slow_visible_work[64][47] = {};
volatile std::uint32_t gnash_render_cost_mode = 0;
volatile std::uint32_t gnash_render_cost_count = 0;
volatile std::uint32_t gnash_render_cost_draws[64][14] = {};
volatile std::uint32_t gnash_trace_slow_frame = 0;
volatile std::uint32_t gnash_slow_frame_min_ticks = 32768u * 3 / 10;
std::uint32_t gnash_frame_action_depth = 0;
std::uint32_t gnash_frame_action_peak[7] = {};
std::uint32_t gnash_frame_invalidation_peak[8] = {};
std::uint32_t gnash_frame_action_totals[2] = {};
std::uint32_t gnash_frame_nested_rewinds[3] = {};
extern volatile std::uint32_t gnash_vm_profile[12];
bool gnash_trace_root_rewind = false;
bool gnash_local_rewind_damage = true;
volatile std::uint32_t gnash_local_script_remove = 1;
volatile std::uint32_t gnash_script_remove_profile[2] = {};
bool gnash_had_dynamic_mask = false;
// Calls, frame tag replay ticks, and display list merge ticks.
volatile std::uint32_t gnash_root_rewind_profile[3] = {};
// Pixel-equivalent shapes, local changes, and removals from a scratch list.
volatile std::uint32_t gnash_rewind_damage_profile[3] = {};
// Visible intervals containing a root rewind, and total, max and last LCD comparisons.
volatile std::uint32_t gnash_rewind_present_profile[4] = {};
bool gnash_fast_instance_names = true;
volatile std::uint32_t gnash_instance_name_profile[2] = {};
bool gnash_packed_characters = true;
extern bool flash_pcm_bulk_buffers;
extern bool gnash_reuse_mix_scratch;
extern bool gnash_service_audio_edges;
// Registrations, repeat registrations, initialization attempts, and export lookups.
volatile std::uint32_t gnash_character_profile[4] = {};
// Compared pixels, screen rows, audited frames, and audits requiring a full copy.
volatile std::uint32_t gnash_present_damage[4] = {};
volatile std::uint32_t gnash_precise_damage_mode = 1;
// Collections, collection ticks, screen clips, clipped pixel area.
volatile std::uint32_t gnash_damage_regions_profile[4] = {};
volatile std::uint32_t gnash_damage_audit_mode = 0;
volatile std::uint32_t gnash_damage_outside_profile[2] = {};
volatile std::uint32_t gnash_nested_damage_mode = 1;
volatile std::uint32_t gnash_nested_damage_profile[5] = {};
volatile std::uint32_t gnash_opaque_cover_mode = 1;
volatile std::uint32_t gnash_opaque_cover_profile[2] = {};
volatile std::uint32_t gnash_opaque_cover_audit_every = 0;
volatile std::uint32_t gnash_opaque_cover_audit_profile[8] = {};
volatile std::uint32_t gnash_opaque_trim_mode = 1;
volatile std::uint32_t gnash_opaque_trim_profile[4] = {};
volatile std::uint32_t gnash_opaque_trim_audit_every = 0;
volatile std::uint32_t gnash_opaque_trim_audit_profile[8] = {};
volatile std::uint32_t gnash_opaque_trim_pixel_difference[6] = {};
volatile std::uint32_t gnash_exact_curve_mode = 0;
volatile std::uint32_t gnash_exact_curve_audit_every = 0;
// Pairs, differing frames/pixels, on-first/off-second/off-first/on-second
// TCU durations and number of pairs that started with the cache on.
volatile std::uint32_t gnash_exact_curve_audit_profile[8] = {};
volatile std::uint32_t gnash_glyph_coverage_mode = 1;
volatile std::uint32_t gnash_glyph_coverage_audit_every = 0;
volatile std::uint32_t gnash_glyph_coverage_audit_profile[8] = {};
volatile std::uint32_t gnash_detail_timing_audit_every = 0;
volatile std::uint32_t gnash_detail_timing_audit_profile[8] = {};
volatile std::uint32_t gnash_direct_curve_mode = 1;
volatile std::uint32_t gnash_direct_curve_audit_every = 0;
volatile std::uint32_t gnash_direct_curve_audit_profile[8] = {};
volatile std::uint32_t gnash_flat_tile_mode = 1;
volatile std::uint32_t gnash_flat_tile_count = 0;
volatile std::uint32_t gnash_flat_tile_audit_every = 0;
volatile std::uint32_t gnash_flat_tile_audit_profile[8] = {};
// Maximum RGB error, total RGB error (low/high), pixels exceeding 32.
volatile std::uint32_t gnash_flat_tile_error[4] = {};
volatile std::uint32_t gnash_large_fill_coverage_mode = 1;
volatile std::uint32_t gnash_large_fill_coverage_profile[9] = {};
volatile std::uint32_t gnash_large_fill_coverage_audit_every = 0;
volatile std::uint32_t gnash_large_fill_coverage_audit_profile[8] = {};
// Checked frames, differing frames, differing pixels, most pixels in one frame.
volatile std::uint32_t gnash_damage_audit_profile[4] = {};
bool gnash_single_style_raster = true;
bool gnash_direct_single_style = true;
bool gnash_case_key_cache = true;
bool gnash_constant_gradient_rows = true;
bool gnash_integer_gradient_rows = true;
volatile std::uint32_t gnash_integer_gradient_profile[2] = {};
bool gnash_gradient_lut_cache = true;
volatile std::uint32_t gnash_gradient_lut_profile[3] = {};
bool gnash_opaque_spans = true;
bool gnash_packed_fill_spans = true;
volatile std::uint32_t gnash_packed_fill_rows = 0;
unsigned gnash_bgra_span_mode = 1;
bool gnash_fast_opaque_coverage = true;
bool gnash_fill_curve_cache = false;
// Reused paths, builds, translated path hits, and replayed vertices.
volatile std::uint32_t gnash_fill_curve_profile[4] = {};
// Eligible spans and pixels, then MXU calls and blended pixels.
volatile std::uint32_t gnash_bgra_span_profile[4] = {};
volatile std::uint32_t gnash_opaque_span_profile[3] = {};
volatile std::uint32_t gnash_varying_coverage_mode = 0;
// Observed spans and pixels, spans in range, dense spans and pixels, MXU calls and pixels.
volatile std::uint32_t gnash_varying_coverage_profile[7] = {};
// Opaque rows blended directly, materialized constant spans, and their pixels.
volatile std::uint32_t gnash_gradient_row_profile[3] = {};
volatile std::uint32_t gnash_single_style_rows = 0;
bool gnash_fast_strokes = false;
#ifdef GNASH_H1_DIRECT_UNCLIPPED_EDGES
volatile std::uint32_t gnash_direct_unclipped_edges = 0;
volatile std::uint32_t gnash_direct_unclipped_edge_count = 0;
#endif
int gnash_fast_curve_limit = 128;
bool gnash_mxu_masks = false;
bool gnash_aligned_mxu_masks_only = false;
bool gnash_uniform_mask_spans = true;
bool gnash_trace_uniform_mask_groups = false;
bool gnash_group_compound_solid = false;
volatile std::uint32_t gnash_compound_group_profile[3] = {};
bool gnash_trace_actions = false;
std::uint32_t gnash_gc_gap = 0;
extern uint32_t h1ns_heap_peak, h1ns_heap_live, h1ns_heap_integrity;
extern uint32_t h1ns_log_size;
extern char h1ns_log[];
uint32_t h1ns_time_ms();
std::size_t h1ns_sdk_heap_limit();
void h1_cpp_finish();
void h1ns_io_release();
void h1ns_heap_release();
void flash_player_emergency_close();
}

namespace gnash {
namespace h1 {

extern "C" {
volatile std::uint32_t gnash_raster_profile[metric_count] = {};
volatile std::uint32_t gnash_detail_timing = 0;
}

std::uint32_t rasterTicks()
{
    if (!pc_owned) return 0;
    const auto now = pc_now();
    gnash_raster_profile[clock_fault] = pc_fault;
    gnash_raster_profile[clock_wraps] = pc_wraps;
    ++gnash_raster_profile[clock_samples];
    return now;
}

}
}

namespace {

#if defined(__mips__)
// AGG's short-lived paths use blocks of 64 vertices. Keep those allocations
// independent of the long-lived SWF data that can fragment the application heap.
template<class T, unsigned Count>
class AggPathReserve {
public:
    static constexpr std::size_t slot_size = Count * sizeof(T);

    void* take(volatile std::uint32_t& hits, volatile std::uint32_t& peak)
    {
        const std::uint32_t free_slots = ~_used;
        if (!free_slots) return nullptr;
        const unsigned index = __builtin_ctz(free_slots);
        _used |= std::uint32_t(1) << index;
        ++hits;
        if (++_live > peak) peak = _live;
        return _blocks[index];
    }

    bool release(const void* memory)
    {
        const auto address = reinterpret_cast<std::uintptr_t>(memory);
        const auto base = reinterpret_cast<std::uintptr_t>(_blocks);
        const auto offset = address - base;
        if (offset >= sizeof(_blocks) || offset % slot_size) return false;
        const auto bit = std::uint32_t(1) << (offset / slot_size);
        if (_used & bit) {
            _used &= ~bit;
            --_live;
        }
        return true;
    }

private:
    T _blocks[32][Count];
    std::uint32_t _used = 0;
    std::uint32_t _live = 0;
};

AggPathReserve<double, 64 * 2 + 64 / sizeof(double)> agg_vertex_reserve;
AggPathReserve<double*, 64 * 2> agg_table_reserve;
#endif
constexpr int width = 480, height = 272;

// One foreground movie owns the two surfaces for the duration of play().
// Keep large contiguous allocations out of the same heap as SWF objects.
alignas(64) std::uint32_t pixels[width * height]
    __attribute__((section(".flash_workspace.pixels")));
alignas(64) std::uint32_t previousPixels[width * height]
    __attribute__((section(".flash_workspace.previous")));
constexpr int pen_up = 8, pen_down = 11, pen_move = 12;
constexpr unsigned input_limit = 64;

class KeyboardWorkSampler;
KeyboardWorkSampler* playbackKeyboard = nullptr;

class KeyboardWorkSampler {
public:
    KeyboardWorkSampler(const unsigned* scans, const gnash::key::code* pressed,
                        gnash::h1::KeyboardTap* taps, unsigned count)
        : scans_(scans), pressed_(pressed), taps_(taps), count_(count)
    {
        playbackKeyboard = this;
    }

    ~KeyboardWorkSampler() { playbackKeyboard = nullptr; }

    void sampled(std::uint32_t tick) { tick_ = tick; }

    void capture(std::uint32_t tick)
    {
        const auto spacing = gnash_work_keyboard_spacing;
        if (!spacing) return;
        if (tick - tick_ < spacing) return;
        sampled(tick);
        const bool trace = flash_core_result[50] != 0;
        const auto start = trace ? gnash::h1::rasterTicks() : 0;
        // Poll hardware without re-entering ActionScript during a frame.
        for (unsigned i = 0; i < count_; ++i) {
            if (pressed_[i] == gnash::key::INVALID && h1_game_code_down(scans_[i])) {
                taps_[i].capture();
            }
        }
        if (trace) {
            ++gnash_work_keyboard_profile[0];
            gnash_work_keyboard_profile[1] += gnash::h1::rasterTicks() - start;
        }
    }

private:
    const unsigned* scans_;
    const gnash::key::code* pressed_;
    gnash::h1::KeyboardTap* taps_;
    unsigned count_;
    std::uint32_t tick_ = 0;
};
bool window_open;

// Cached movie definitions retain references to the run resources used to load
// them. Destroy their sound definitions before releasing those resources.
struct MovieLibraryScope {
    ~MovieLibraryScope() { gnash::MovieFactory::clear(); }
};

constexpr std::uint32_t visibleColorBits = 0x00f8fcf8u;

enum PacingPhase { inputPhase, logicPhase, drawPhase, presentPhase, logicInterval, visibleInterval };

void recordPacing(PacingPhase phase, std::uint32_t firmwareTicks, std::uint32_t rtcTicks)
{
    auto& record = gnash_pacing_profile[phase];
    record[4] += rtcTicks;
    if (firmwareTicks > record[0]) {
        record[0] = firmwareTicks;
        record[1] = rtcTicks;
    }
    if (rtcTicks > record[2]) {
        record[2] = rtcTicks;
        record[3] = firmwareTicks;
    }
    if (phase >= logicInterval) {
        const unsigned interval = phase - logicInterval;
        const std::uint32_t count = gnash_interval_count[interval];
        gnash_interval_tcu[interval][count % 1024] = rtcTicks;
        gnash_interval_count[interval] = count + 1;
    }
}

class DirectionRepeat {
public:
    static constexpr unsigned count = 4;

    unsigned key() const { return key_; }

    void press(unsigned key, std::uint32_t now)
    {
        key_ = key;
        last_ = now;
        delay_ = 32768u * 300 / 1000;
    }

    void release(unsigned key)
    {
        if (key_ == key) key_ = count;
    }

    bool take(std::uint32_t now)
    {
        if (key_ == count || now - last_ < delay_) return false;
        // A slow frame can miss a deadline. Resume spacing from this delivery.
        last_ = now;
        delay_ = 32768u * 110 / 1000;
        return true;
    }

private:
    unsigned key_ = count;
    std::uint32_t last_ = 0;
    std::uint32_t delay_ = 0;
};

class DirectionMotionProbe {
public:
    bool begin(gnash::key::code keyCode, const std::uint32_t* pixels)
    {
        using namespace gnash;
        const auto token = gnash_motion_request[0];
        if (!token || token == token_) return false;
        const unsigned direction = keyCode == key::UP ? 1 : keyCode == key::DOWN ? 2 : 0;
        if (!direction || direction != gnash_motion_request[1]) return false;

        token_ = token;
        pending_ = false;
        const unsigned x = gnash_motion_request[2];
        const unsigned top = gnash_motion_request[3], bottom = gnash_motion_request[4];
        if (x > width - stripWidth || top >= height || bottom >= height || top == bottom) {
            publish(2);
            return false;
        }
        offsets_[0] = top * width + x;
        offsets_[1] = bottom * width + x;
        const auto initial = scores(pixels);
        gnash_motion_result[8] = initial.before;
        gnash_motion_result[9] = initial.after;
        if (initial.before * 2 >= initial.after) {
            publish(3);
            return false;
        }
        baseline_[0] = gnash_pacing_profile[logicPhase][4];
        baseline_[1] = gnash_pacing_profile[drawPhase][4];
        baseline_[2] = gnash_pacing_profile[presentPhase][4];
        advance_ = flash_core_result[16];
        started_ = h1::rasterTicks();
        pending_ = true;
        return true;
    }

    void dispatched() { dispatchDone_ = gnash::h1::rasterTicks(); }

    void presented(const std::uint32_t* pixels, std::uint32_t timestamp)
    {
        if (!pending_) return;
        if (gnash_motion_request[0] != token_) {
            pending_ = false;
            return;
        }
        const auto final = scores(pixels);
        if (final.after * 2 >= final.before) return;

        gnash_motion_result[2] = timestamp - started_;
        gnash_motion_result[3] = dispatchDone_ - started_;
        gnash_motion_result[4] = gnash_pacing_profile[logicPhase][4] - baseline_[0];
        gnash_motion_result[5] = gnash_pacing_profile[drawPhase][4] - baseline_[1];
        gnash_motion_result[6] = gnash_pacing_profile[presentPhase][4] - baseline_[2];
        gnash_motion_result[7] = flash_core_result[16] - advance_;
        gnash_motion_result[10] = final.before;
        gnash_motion_result[11] = final.after;
        publish(1);
        pending_ = false;
    }

private:
    static constexpr unsigned stripWidth = 16;
    struct Scores { unsigned before = 0, after = 0; };

    Scores scores(const std::uint32_t* pixels) const
    {
        const auto distance = [](std::uint32_t a, std::uint32_t b) {
            a &= visibleColorBits;
            b &= visibleColorBits;
            unsigned total = 0;
            for (unsigned shift = 0; shift < 24; shift += 8) {
                const int difference = int((a >> shift) & 255) - int((b >> shift) & 255);
                total += difference < 0 ? -difference : difference;
            }
            return total;
        };
        Scores result;
        unsigned signature = 0;
        for (unsigned offset : offsets_) {
            for (unsigned i = 0; i < stripWidth; ++i, ++signature) {
                const auto pixel = pixels[offset + i];
                result.before += distance(pixel, gnash_motion_request[5 + signature]);
                result.after += distance(pixel, gnash_motion_request[5 + 2 * stripWidth + signature]);
            }
        }
        return result;
    }

    void publish(std::uint32_t status) const
    {
        gnash_motion_result[1] = status;
        gnash_motion_result[0] = token_;
    }

    unsigned offsets_[2] = {};
    std::uint32_t token_ = 0, started_ = 0, dispatchDone_ = 0, advance_ = 0;
    std::uint32_t baseline_[3] = {};
    bool pending_ = false;
};

class VisibleIntervalWork {
public:
    void presented(std::uint32_t elapsed, std::uint32_t frame, std::uint32_t rootFrame,
                   std::uint32_t clips, bool rootInvalidated)
    {
        using namespace gnash::h1;
        const std::uint32_t current[] = {
            gnash_pacing_profile[inputPhase][4], gnash_pacing_profile[logicPhase][4],
            gnash_pacing_profile[drawPhase][4], gnash_pacing_profile[presentPhase][4],
            gnash_raster_profile[fill_scanlines], gnash_raster_profile[stroke_edges],
            gnash_raster_profile[stroke_scanlines], gnash_raster_profile[mask_render],
            gnash_present_damage[0], flash_core_result[16],
            gnash_root_rewind_profile[0], gnash_root_rewind_profile[1],
            gnash_root_rewind_profile[2],
        };
        const bool trace = gnash_trace_slow_frame != 0;
        const std::uint32_t attribution[] = {
            flash_core_result[32], flash_core_result[33],
            trace ? gnash_vm_profile[6] : 0, trace ? gnash_vm_profile[8] : 0,
            trace ? gnash_vm_profile[9] : 0,
            trace ? gnash_vm_profile[10] + gnash_vm_profile[11] : 0,
        };
        if (frame > 1 && current[10] != previous_[10]) {
            const std::uint32_t comparedPixels = current[8] - previous_[8];
            ++gnash_rewind_present_profile[0];
            gnash_rewind_present_profile[1] += comparedPixels;
            if (comparedPixels > gnash_rewind_present_profile[2]) {
                gnash_rewind_present_profile[2] = comparedPixels;
            }
            gnash_rewind_present_profile[3] = comparedPixels;
        }
        const auto minTicks = trace ? gnash_slow_frame_min_ticks : 32768u * 3 / 10;
        if (frame > 1 && elapsed >= minTicks) {
            const auto count = gnash_slow_visible_count;
            auto& sample = gnash_slow_visible_work[count % 64];
            sample[0] = frame;
            sample[1] = elapsed;
            static_assert(sizeof(current) == sizeof(previous_), "Visible interval metric count changed");
            for (unsigned i = 0; i < sizeof(current) / sizeof(current[0]); ++i) {
                sample[i + 2] = current[i] - previous_[i];
            }
            sample[15] = trace;
            if (trace) {
                sample[16] = current[9];
                sample[17] = previousRootFrame_;
                sample[18] = rootFrame;
                for (unsigned i = 0; i < sizeof(attribution) / sizeof(attribution[0]); ++i) {
                    sample[19 + i] = attribution[i] - previousAttribution_[i];
                }
                sample[25] = clips;
                sample[26] = rootInvalidated;
                std::copy(std::begin(gnash_frame_action_peak), std::end(gnash_frame_action_peak), &sample[27]);
                std::copy(std::begin(gnash_frame_invalidation_peak), std::end(gnash_frame_invalidation_peak), &sample[34]);
                std::copy(std::begin(gnash_frame_action_totals), std::end(gnash_frame_action_totals), &sample[42]);
                std::copy(std::begin(gnash_frame_nested_rewinds), std::end(gnash_frame_nested_rewinds), &sample[44]);
            }
            gnash_slow_visible_count = count + 1;
        }
        std::copy(std::begin(current), std::end(current), std::begin(previous_));
        if (trace) {
            std::copy(std::begin(attribution), std::end(attribution), std::begin(previousAttribution_));
            previousRootFrame_ = rootFrame;
            std::fill(std::begin(gnash_frame_action_peak), std::end(gnash_frame_action_peak), 0);
            std::fill(std::begin(gnash_frame_invalidation_peak), std::end(gnash_frame_invalidation_peak), 0);
            std::fill(std::begin(gnash_frame_action_totals), std::end(gnash_frame_action_totals), 0);
            std::fill(std::begin(gnash_frame_nested_rewinds), std::end(gnash_frame_nested_rewinds), 0);
        }
    }

private:
    std::uint32_t previous_[13] = {};
    std::uint32_t previousAttribution_[6] = {};
    std::uint32_t previousRootFrame_ = 0;
};

std::uint32_t lcdColor(std::uint32_t bgra)
{
    return bgra & visibleColorBits;
}

extern "C" unsigned flash_lcd_span(const std::uint32_t* pixels, std::uint32_t* previous,
                                   volatile std::uint32_t* lcd, std::size_t count, unsigned first);

bool updateLcdSpan(const std::uint32_t* pixels, std::uint32_t* previous,
                   volatile std::uint32_t* lcd, std::size_t count, bool first)
{
    gnash_present_damage[0] += count;
    return flash_lcd_span(pixels, previous, lcd, count, first) != 0;
}

bool updateLcd(const std::uint32_t* pixels, std::uint32_t* previous,
               volatile std::uint32_t* lcd, bool first,
               const std::vector<gnash::geometry::Range2d<int>>& clips,
               bool& clipOutput, bool audit)
{
    static_assert(width % 4 == 0, "The H1 screen rows use groups of four pixels");
    if (first || !clipOutput) {
        gnash_present_damage[1] += height;
        return updateLcdSpan(pixels, previous, lcd, width * height, first);
    }

    struct RowSpan { int left = width, right = 0; };
    RowSpan spans[height];
    for (const auto& clip : clips) {
        // Include the neighboring antialias pixel and round to whole compare groups.
        const int left = std::max(0, clip.getMinX() - 1) & ~3;
        const int right = std::min(width, (clip.getMaxX() + 5) & ~3);
        const int top = std::max(0, clip.getMinY() - 1);
        const int bottom = std::min(height, clip.getMaxY() + 2);
        for (int y = top; y < bottom; ++y) {
            spans[y].left = std::min(spans[y].left, left);
            spans[y].right = std::max(spans[y].right, right);
        }
    }

    bool changed = false;
    for (int y = 0; y < height; ++y) {
        const auto& span = spans[y];
        if (span.right <= span.left) continue;
        ++gnash_present_damage[1];
        const int offset = y * width + span.left;
        changed |= updateLcdSpan(pixels + offset, previous + offset, lcd + offset,
                                 span.right - span.left, false);
    }
    if (audit) {
        ++gnash_present_damage[2];
        if (updateLcdSpan(pixels, previous, lcd, width * height, false)) {
            ++gnash_present_damage[3];
            // A renderer path escaped the known clips. Finish this movie using
            // full comparisons and retain the fault count for diagnostics.
            clipOutput = false;
            changed = true;
        }
    }
    return changed;
}

bool updateLcdHalfSize(const std::uint32_t* pixels, std::uint32_t* previous,
                       volatile std::uint32_t* lcd, bool first)
{
    constexpr int renderWidth = width / 2;
    constexpr int renderHeight = height / 2;
    bool changed = false;
    for (int y = 0; y < renderHeight; ++y) {
        auto* top = lcd + 2 * y * width;
        auto* bottom = top + width;
        for (int x = 0; x < renderWidth; ++x) {
            const auto color = pixels[y * renderWidth + x];
            auto& old = previous[y * renderWidth + x];
            if (!first && !((color ^ old) & visibleColorBits)) continue;
            old = color;
            const auto pixel = lcdColor(color);
            top[2 * x] = pixel;
            top[2 * x + 1] = pixel;
            bottom[2 * x] = pixel;
            bottom[2 * x + 1] = pixel;
            changed = true;
        }
    }
    return changed;
}

template<class Function>
Function gui(unsigned offset)
{
    return reinterpret_cast<Function>(h1_runtime_entry(h1_runtime_table(H1_RUNTIME_GUI_TABLE_SLOT), offset));
}

void display_open()
{
    window_open = gui<int(*)()>(0x84c)() != 0;
}

void releaseDisplay()
{
    if (window_open) {
        gui<void(*)()>(0x850)();
        window_open = false;
    }
}

void display_close()
{
    pc_stop();
    releaseDisplay();
}

volatile std::uint32_t* openGameLcd()
{
    display_open();
    uint16_t info[6] = {};
    auto lcd = window_open ? gui<volatile uint32_t*(*)(uint16_t*, void*)>(0x8f4)(info, nullptr) : nullptr;
    if (!lcd || info[1] != width || info[2] != height || info[3] != width * 4 || info[5] != 32)
        throw std::runtime_error("H1 LCD format");
    return lcd;
}

// Keep the opening press and the native dialog's closing press out of the
// next input loop. H1 maps Escape/Back and Enter/Confirm to shared scans.
void drainDialogKeys()
{
    const auto back = h1_game_key_code(H1_KEY_BACK);
    const auto enter = h1_game_key_code(H1_KEY_ENTER);
    const auto left = h1_game_key_code(H1_KEY_LEFT);
    const auto right = h1_game_key_code(H1_KEY_RIGHT);
    for (;;) {
        h1_power_poll();
        pc_now();
        int event = -1, value = -1;
        h1_event_fetch_raw(&event, &value);
        if (event != -1 || value != -1) continue;
        if (!h1_game_code_down(back) && !h1_game_code_down(enter) &&
            !h1_game_code_down(left) && !h1_game_code_down(right)) return;
    }
}

// The GUI and the direct game surface use different pixel formats. Give
// the native dialog the paused frame as its background, eight rows at a time.
void presentPausedFrame(bool halfSize)
{
    constexpr int rows = 8;
    static_assert(height % rows == 0, "Complete LCD strips");
    h1_u16 strip[rows * width];
    for (int y = 0; y < height; y += rows) {
        for (int row = 0; row < rows; ++row) {
            const auto* src = pixels + (halfSize ? (y + row) / 2 * (width / 2) : (y + row) * width);
            for (int x = 0; x < width; ++x) {
                const auto rgb = src[halfSize ? x / 2 : x];
                strip[row * width + x] = ((rgb >> 8) & 0xf800u) |
                                         ((rgb >> 5) & 0x07e0u) | ((rgb >> 3) & 0x1fu);
            }
        }
        h1_blit_rgb565(0, y, width, rows, strip);
    }
    h1_present_full_screen();
}

bool confirmExit(volatile std::uint32_t*& lcd, bool halfSize)
{
    // Only explicit confirmation exits. No, Back and unknown results resume.
    constexpr char question[] = "\xcd\xcb\xb3\xf6\xd3\xce\xcf\xb7\xc2\xf0\xa3\xbf"; // 退出游戏吗？ (GBK)
    gnash_exit_dialog = 1;
    drainDialogKeys();
    // While the game owns the LCD, the GUI can process a message box
    // without displaying it. Hand the window back, keeping the RTC running.
    releaseDisplay();
    presentPausedFrame(halfSize);
    gnash_exit_dialog = 2;
    const int choice = h1_message_box(0, question, "FLASH", H1_MB_YES_NO_DEFAULT_NO);
    gnash_exit_result = choice;
    lcd = openGameLcd();
    drainDialogKeys();
    gnash_exit_dialog = 0;
    if (choice == H1_MB_RESULT_YES) return true;

    // The native GUI owns the screen during the modal call. Restore even
    // unchanged pixels, since the following game frame may only draw a clip.
    if (halfSize) updateLcdHalfSize(pixels, previousPixels, lcd, true);
    else updateLcdSpan(pixels, previousPixels, lcd, width * height, true);
    return false;
}

class LoadingScreen;
LoadingScreen* loadingScreen = nullptr;

class LoadingScreen {
public:
    explicit LoadingScreen(volatile std::uint32_t* lcd) : lcd_(lcd)
    {
        // Fixed subset of the GNU Unifont glyphs used in FONT.BIN.
        constexpr std::uint16_t title[][16] = {
            {0, 0x7ffc, 0x0100, 0x0100, 0x0100, 0x0100, 0x1100, 0x11f8,
             0x1100, 0x1100, 0x1100, 0x1100, 0x1100, 0x1100, 0xfffe, 0}, // 正
            {0x0200, 0x0200, 0x0400, 0xfffe, 0x0800, 0x0840, 0x1040, 0x3040,
             0x57fc, 0x9040, 0x1040, 0x1040, 0x1040, 0x1040, 0x1ffe, 0x1000}, // 在
            {0x1000, 0x1000, 0x1000, 0x107c, 0xfe44, 0x1244, 0x1244, 0x1244,
             0x1244, 0x1244, 0x1244, 0x1244, 0x2244, 0x227c, 0x4a44, 0x8400}, // 加
            {0x0820, 0x0828, 0x7f24, 0x0820, 0xfffe, 0x1020, 0x1024, 0xff24,
             0x2024, 0x4828, 0x7f28, 0x0810, 0x0f12, 0xf82a, 0x0846, 0x0882}, // 载
        };
        fill(0, 0, width, height, background);
        for (int i = 0; i < 4; ++i) glyph(174 + 34 * i, 86, title[i], 2);
        fill(barLeft - 1, barTop - 1, barWidth + 2, barHeight + 2, 0x00505868);
        fill(barLeft, barTop, barWidth, barHeight, 0x00283040);
        show(0);
        flash_core_result[1] = 3;
    }

    ~LoadingScreen() { if (loadingScreen == this) loadingScreen = nullptr; }

    void track(const gnash::movie_definition& movie)
    {
        movie_ = &movie;
        total_ = movie.get_bytes_total();
        nextByte_ = (total_ * updateStep + 99u) / 100u;
        loadingScreen = this;
    }

    void update(const gnash::movie_definition* movie, std::size_t bytes)
    {
        if (movie != movie_ || !total_ || bytes < nextByte_) return;
        const auto percent = static_cast<unsigned>(std::min<std::uint64_t>(99, bytes * 100ull / total_));
        show(percent);
        nextByte_ = (total_ * (percent + updateStep) + 99u) / 100u;
    }

    void loaded()
    {
        loadingScreen = nullptr;
        show(100);
    }

private:
    static constexpr int barWidth = 256, barHeight = 10;
    static constexpr int barLeft = (width - barWidth) / 2, barTop = 140;
    static constexpr unsigned updateStep = 5;
    static constexpr std::uint32_t background = 0x00101820;

    void fill(int x, int y, int w, int h, std::uint32_t color)
    {
        for (int row = 0; row < h; ++row)
            std::fill_n(lcd_ + (y + row) * width + x, w, color);
    }

    template<class Row, std::size_t rows>
    void glyph(int x, int y, const Row (&bitmap)[rows], int scale)
    {
        constexpr int columns = sizeof(Row) * 8;
        for (std::size_t row = 0; row < rows; ++row)
            for (int col = 0; col < columns; ++col)
                if (bitmap[row] & (1u << (columns - 1 - col)))
                    fill(x + col * scale, y + row * scale, scale, scale, 0x00f8fcf8);
    }

    void show(unsigned percent)
    {
        // Unifont digits and percent sign, with blank rows trimmed.
        constexpr std::uint8_t digits[][10] = {
            {0x18, 0x24, 0x42, 0x46, 0x4a, 0x52, 0x62, 0x42, 0x24, 0x18},
            {0x08, 0x18, 0x28, 0x08, 0x08, 0x08, 0x08, 0x08, 0x08, 0x3e},
            {0x3c, 0x42, 0x42, 0x02, 0x0c, 0x10, 0x20, 0x40, 0x40, 0x7e},
            {0x3c, 0x42, 0x42, 0x02, 0x1c, 0x02, 0x02, 0x42, 0x42, 0x3c},
            {0x04, 0x0c, 0x14, 0x24, 0x44, 0x44, 0x7e, 0x04, 0x04, 0x04},
            {0x7e, 0x40, 0x40, 0x40, 0x7c, 0x02, 0x02, 0x02, 0x42, 0x3c},
            {0x1c, 0x20, 0x40, 0x40, 0x7c, 0x42, 0x42, 0x42, 0x42, 0x3c},
            {0x7e, 0x02, 0x02, 0x04, 0x04, 0x04, 0x08, 0x08, 0x08, 0x08},
            {0x3c, 0x42, 0x42, 0x42, 0x3c, 0x42, 0x42, 0x42, 0x42, 0x3c},
            {0x3c, 0x42, 0x42, 0x42, 0x3e, 0x02, 0x02, 0x02, 0x04, 0x38},
            {0x31, 0x4a, 0x4a, 0x34, 0x08, 0x08, 0x16, 0x29, 0x29, 0x46},
        };
        const int filled = barWidth * percent / 100;
        const int previous = barWidth * percent_ / 100;
        fill(barLeft + previous, barTop, filled - previous, barHeight, 0x00e83038);
        fill(width / 2 - 32, 165, 64, 20, background);
        char label[5];
        const int length = std::snprintf(label, sizeof label, "%u%%", percent);
        for (int i = 0; i < length; ++i)
            glyph(width / 2 - length * 8 + i * 16, 165, digits[label[i] == '%' ? 10 : label[i] - '0'], 2);
        percent_ = percent;
        flash_core_result[45] = percent;
        ++flash_core_result[46];
        h1_power_poll();
    }

    volatile std::uint32_t* lcd_;
    const gnash::movie_definition* movie_ = nullptr;
    std::uint64_t total_ = 0, nextByte_ = 0;
    unsigned percent_ = 0;
};

class DeviceClock : public gnash::VirtualClock {
public:
    unsigned long elapsed() const override
    {
        if (!started_) return 0;
        const std::uint32_t coarse = h1ns_time_ms() - start_;
        const bool fineRequested = gnash_fine_playback_clock != 0;
        if (!fineRequested && !fineWasUsed_) {
            published_ = coarse;
            return coarse;
        }

        std::uint32_t candidate = coarse;
        if (fineRequested) {
            if (pc_owned && !pc_fault) {
                const std::uint32_t ticks = pc_now() - startRtc_;
                // 1000 / 32768 is exactly 125 / 4096. Split before multiplying.
                const std::uint32_t fine = (ticks >> 12) * 125 +
                    (((ticks & 4095u) * 125) >> 12);
                const auto difference = std::min(fine - coarse, coarse - fine);
                if (difference > gnash_playback_clock_profile[2]) {
                    gnash_playback_clock_profile[2] = difference;
                }
                // The RTC channel only extends a wrap that it observes. Stay
                // on firmware time if a long stall or clock fault loses one.
                if (!pc_fault && difference <= 50) {
                    candidate = fine;
                    ++gnash_playback_clock_profile[0];
                } else {
                    ++gnash_playback_clock_profile[1];
                }
            } else {
                ++gnash_playback_clock_profile[1];
            }
            fineWasUsed_ = true;
        }
        // Switching back to the quantized clock can briefly yield an older
        // value. Keep elapsed monotonic, including through uint32 wrap.
        if (candidate - published_ < 0x80000000u) published_ = candidate;
        return published_;
    }

    void restart() override
    {
        start_ = h1ns_time_ms();
        startRtc_ = pc_now();
        published_ = 0;
        fineWasUsed_ = false;
    }

    void excludePause(std::uint32_t startMs, std::uint32_t startRtc)
    {
        start_ += h1ns_time_ms() - startMs;
        startRtc_ += pc_now() - startRtc;
    }

    void startPlayback()
    {
        restart();
        started_ = true;
    }

private:
    uint32_t start_ = 0;
    std::uint32_t startRtc_ = 0;
    mutable std::uint32_t published_ = 0;
    mutable bool fineWasUsed_ = false;
    bool started_ = false;
};

void play(const char* url, const char* nativePath, bool halfSize, bool audioEnabled)
{
    using namespace gnash;
    auto* lcd = openGameLcd();
    LoadingScreen loading(lcd);
    h1::gnash_raster_profile[h1::clock_available] = pc_start();
    const auto loadStarted = h1::rasterTicks();
    h1::SidecarSession saves(nativePath);
    RunResources resources;
    const auto audio = audioEnabled ? h1::installAudio(resources) : nullptr;
    const MovieLibraryScope library{};
    auto renderer = std::shared_ptr<Renderer_agg_base>(create_Renderer_agg("BGRA32"));
    if (!renderer) throw std::runtime_error("AGG renderer");
    const URL origin(url);
    const auto& path = origin.path();
    RcInitFile::getDefaultInstance().setLocalSandboxPath({path.substr(0, path.rfind('/') + 1)});
    resources.setRenderer(renderer);
    auto loaders = std::make_shared<SWF::TagLoadersTable>();
    addDefaultLoaders(*loaders);
    resources.setTagLoaders(loaders);
    resources.setStreamProvider(std::make_shared<StreamProvider>(origin, origin,
                               std::make_unique<IncrementalRename>(origin)));
    auto definition = MovieFactory::makeMovie(origin, resources, nullptr, false);
    if (!definition) throw std::runtime_error("SWF open or header");
    loading.track(*definition);
    // The SWF header reports the expanded length, including for CWS files.
    // Decide before reading tags so all assets share the same loading policy.
    if (definition->get_bytes_total() > h1ns_sdk_heap_limit() &&
            dynamic_cast<SWFMovieDefinition*>(definition.get())) {
        gnash_progressive_loading = true;
        gnash_share_cws_assets = true;
        gnash_defer_sprite_timelines = true;
    }
    auto* progressive = gnash_progressive_loading
        ? dynamic_cast<SWFMovieDefinition*>(definition.get()) : nullptr;
    if (!(progressive ? progressive->startH1ProgressiveLoad() : definition->completeLoad())) {
        throw std::runtime_error("SWF loading");
    }
    flash_core_result[12] = definition->get_bytes_loaded();
    flash_core_result[13] = definition->get_bytes_total();
    flash_core_result[14] = definition->get_frame_count();
    flash_core_result[15] = definition->get_frame_rate() * 256;

    const int outputScale = halfSize ? 2 : 1;
    const int renderWidth = width / outputScale, renderHeight = height / outputScale;
    const std::size_t pixelCount = renderWidth * renderHeight;
    // First presentation overwrites the entire shadow in either resolution.
    std::fill_n(pixels, pixelCount, 0u);
    std::vector<uint32_t> auditBeforeDraw, auditCandidate;
    unsigned cacheAuditSequence = 0;
    renderer->init_buffer(reinterpret_cast<unsigned char*>(pixels), pixelCount * 4,
                          renderWidth, renderHeight, renderWidth * 4);
    const float film_width = definition->get_width_pixels(), film_height = definition->get_height_pixels();
    if (film_width <= 0 || film_height <= 0) throw std::runtime_error("SWF dimensions");
    const float scale = std::min(width / film_width, height / film_height);
    const float x_offset = (width - film_width * scale) * 0.5f;
    const float y_offset = (height - film_height * scale) * 0.5f;
    const float renderScale = scale / outputScale;
    renderer->set_scale(renderScale, renderScale);
    renderer->set_translation(x_offset / outputScale, y_offset / outputScale);

    DeviceClock clock;
    movie_root root(clock, resources);
    root.setDimensions(width, height);
    root.init(definition.get(), {});
    // Firmware PCM initialization is blocking. Keep it on the loading screen
    // for movies that declared audio before their first frame.
    if (audio) h1::prepareStartupAudio(*audio);
    // Initialization runs first-frame actions before playback owes any frames.
    clock.startPlayback();
    flash_core_result[1] = 5;
    const bool tracePacing = flash_core_result[50] != 0;
    bool clipOutput = (flash_core_result[51] & 1) != 0;
    const bool auditClips = (flash_core_result[51] & 2) != 0;
    uint32_t last_logic = 0, last_changed = 0;
    uint32_t last_logic_rtc = 0, last_changed_rtc = 0;
    bool redraw = true;
    struct KeyBinding {
        unsigned native;
        key::code flash;
        key::code symbol = key::INVALID;
    };
    constexpr KeyBinding keys[] = {
        {H1_KEY_LEFT, key::LEFT}, {H1_KEY_RIGHT, key::RIGHT},
        {H1_KEY_UP, key::UP}, {H1_KEY_DOWN, key::DOWN},
        {H1_KEY_ENTER, key::ENTER}, {H1_KEY_SPACE, key::SPACE},
        {H1_KEY_A, key::A}, {H1_KEY_B, key::B}, {H1_KEY_C, key::C},
        {H1_KEY_D, key::D}, {H1_KEY_E, key::E, key::_3}, {H1_KEY_F, key::F},
        {H1_KEY_G, key::G}, {H1_KEY_H, key::H}, {H1_KEY_I, key::I, key::_8},
        {H1_KEY_J, key::J}, {H1_KEY_K, key::K}, {H1_KEY_L, key::L},
        {H1_KEY_M, key::M}, {H1_KEY_N, key::N}, {H1_KEY_O, key::O, key::_9},
        {H1_KEY_P, key::P, key::_0}, {H1_KEY_Q, key::Q, key::_1}, {H1_KEY_R, key::R, key::_4},
        {H1_KEY_S, key::S}, {H1_KEY_T, key::T, key::_5}, {H1_KEY_U, key::U, key::_7},
        {H1_KEY_V, key::V}, {H1_KEY_W, key::W, key::_2}, {H1_KEY_X, key::X},
        {H1_KEY_Y, key::Y, key::_6}, {H1_KEY_Z, key::Z},
        {H1_KEY_SHIFT, key::SHIFT}, {H1_KEY_DELETE, key::DELETEKEY},
        {H1_KEY_PAGE_UP, key::PGUP}, {H1_KEY_PAGE_DOWN, key::PGDN},
    };
    constexpr auto keyCount = sizeof(keys) / sizeof(keys[0]);
    static_assert(keys[0].flash == key::LEFT && keys[1].flash == key::RIGHT &&
                  keys[2].flash == key::UP && keys[3].flash == key::DOWN,
                  "Direction repeat uses the first four physical bindings");
    unsigned scans[keyCount];
    const unsigned symbolScan = h1_game_key_code(H1_KEY_SYMBOL);
    key::code pressed[keyCount] = {};
    h1::KeyboardTap taps[keyCount];
    unsigned keyIndex[H1_KEY_SHIFT + 1] = {};
    for (unsigned i = 0; i < keyCount; ++i) {
        scans[i] = h1_game_key_code(keys[i].native);
        keyIndex[keys[i].native] = i + 1;
    }
    keyIndex[H1_KEY_CONFIRM] = keyIndex[H1_KEY_ENTER];
    keyIndex[H1_KEY_LEFT_ALT] = keyIndex[H1_KEY_LEFT];
    keyIndex[H1_KEY_RIGHT_ALT] = keyIndex[H1_KEY_RIGHT];
    bool pointer_down = false;
    const auto backScan = h1_game_key_code(H1_KEY_BACK);
    bool playbackInputReady = false;
    bool nativeLevelsValid = false;
    std::uint32_t nativeLevelsTick = 0;
    bool nativeLevels[keyCount] = {};
    VisibleIntervalWork visibleWork;
    DirectionMotionProbe motionProbe;
    DirectionRepeat directionRepeat;
    KeyboardWorkSampler workKeyboard(scans, pressed, taps, keyCount);
    while (true) {
        bool back = h1_game_code_down(backScan);
        h1_power_poll();
        const uint32_t tick = h1_raw_tick_80hz();
        const auto input_rtc = tracePacing ? h1::rasterTicks() : 0;
        bool changed = false;
        bool keyTransition = false;
        // A render can span several firmware ticks. Drain queued timer and
        // input messages before rendering again so the 50-slot queue can recover.
        for (unsigned i = 0; i < input_limit; ++i) {
            int event = -1, value = -1;
            h1_event_fetch_raw(&event, &value);
            if (event == -1 && value == -1) break;
            ++flash_core_result[27];
            if (event == H1_EVENT_KEY_DOWN || event == H1_EVENT_KEY_UP) {
                const bool down = event == H1_EVENT_KEY_DOWN;
                if (down && (value == H1_KEY_BACK || value == H1_KEY_ESCAPE)) {
                    back = true;
                    break;
                }
                if (playbackInputReady && value > 0 && value <= H1_KEY_SHIFT && keyIndex[value]) {
                    taps[keyIndex[value] - 1].observe(down);
                    keyTransition = true;
                }
                continue;
            }
            if (event != pen_down && event != pen_move && event != pen_up) continue;
            int x = 0, y = 0;
            if (h1_touch_position(&x, &y)) {
                const auto position = std::make_pair(static_cast<std::int32_t>((x - x_offset) / scale),
                                                     static_cast<std::int32_t>((y - y_offset) / scale));
                const bool synthetic = event != pen_move;
                if (synthetic && gnash_filter_stationary_touch_move && position == root.mousePosition()) {
                    ++gnash_touch_move_profile[1];
                } else {
                    const auto started = tracePacing ? h1::rasterTicks() : 0;
                    changed |= root.mouseMoved(position.first, position.second);
                    if (tracePacing) gnash_touch_move_profile[3] += h1::rasterTicks() - started;
                    ++gnash_touch_move_profile[synthetic ? 0 : 2];
                }
            }
            if ((event == pen_down && !pointer_down) || (event == pen_up && pointer_down)) {
                pointer_down = event == pen_down;
                const auto started = tracePacing ? h1::rasterTicks() : 0;
                changed |= root.mouseClick(pointer_down);
                if (tracePacing) gnash_touch_move_profile[4] += h1::rasterTicks() - started;
                ++flash_core_result[pointer_down ? 32 : 33];
            }
        }
        if (back) {
            const auto pausedMs = h1ns_time_ms();
            const auto pausedRtc = pc_now();
            h1::pauseAudio();
            if (confirmExit(lcd, halfSize)) break;
            clock.excludePause(pausedMs, pausedRtc);
            h1::resumeAudio();
            // Release only inputs already delivered to the movie. Dialog
            // navigation must not be replayed as movement or a Flash click.
            for (unsigned i = 0; i < keyCount; ++i) {
                if (pressed[i] != key::INVALID) root.keyEvent(pressed[i], false);
                pressed[i] = key::INVALID;
                taps[i] = {};
            }
            if (pointer_down) root.mouseClick(false);
            pointer_down = false;
            directionRepeat = {};
            nativeLevelsValid = playbackInputReady = false;
            last_logic = last_changed = h1_raw_tick_80hz();
            last_logic_rtc = last_changed_rtc = h1::rasterTicks();
            redraw = true;
            continue;
        }
        // A tap queued before the first poll may belong to the file picker.
        playbackInputReady = true;
        const auto keyboardTick = h1_raw_tick_80hz();
        const bool scanNative = !gnash_reuse_keyboard_levels || !nativeLevelsValid ||
            keyTransition || keyboardTick != nativeLevelsTick;
        if (scanNative) {
            workKeyboard.sampled(keyboardTick);
            nativeLevelsValid = true;
            nativeLevelsTick = keyboardTick;
            if (tracePacing) ++gnash_native_keyboard_scans;
        }
        bool hasTap = false;
        for (unsigned i = 0; i < keyCount; ++i) {
            if (scanNative) nativeLevels[i] = h1_game_code_down(scans[i]);
            const bool nativeDown = nativeLevels[i];
            const bool wasDelivered = pressed[i] != key::INVALID;
            const bool down = taps[i].sample(nativeDown, wasDelivered);
            hasTap |= down && !nativeDown;
            if (down == wasDelivered) continue;
            if (down) {
                // Use the top letter row for 1–0 while the H1 Symbol key is held.
                pressed[i] = keys[i].symbol != key::INVALID && h1_game_code_down(symbolScan)
                    ? keys[i].symbol : keys[i].flash;
            }
            const bool measureMotion = tracePacing && down && !halfSize && flash_core_result[8] &&
                motionProbe.begin(pressed[i], previousPixels);
            changed |= root.keyEvent(pressed[i], down);
            if (measureMotion) motionProbe.dispatched();
            if (!down) pressed[i] = key::INVALID;
            if (i < DirectionRepeat::count) {
                if (down && nativeDown && gnash_direction_repeat_mode) {
                    directionRepeat.press(i, h1::rasterTicks());
                } else {
                    directionRepeat.release(i);
                }
            }
            ++flash_core_result[9];
        }
        const auto repeat = directionRepeat.key();
        if (repeat < DirectionRepeat::count) {
            if (!gnash_direction_repeat_mode || !nativeLevels[repeat] || pressed[repeat] == key::INVALID) {
                directionRepeat.release(repeat);
            } else if (directionRepeat.take(h1::rasterTicks())) {
                // Flash key state stays down throughout a physical hold.
                changed |= root.keyEvent(pressed[repeat], true);
                ++gnash_direction_repeat_count;
            }
        }
        if (audio) gnash::h1::pumpAudio(*audio);
        if (progressive && flash_core_result[8]) {
            const bool more = progressive->pumpH1ProgressiveLoad(64 * 1024);
            gnash_progressive_load[2] = definition->get_bytes_loaded();
            gnash_progressive_load[3] = definition->get_loading_frame();
            ++gnash_progressive_load[4];
            if (!more) progressive = nullptr;
            if (audio) gnash::h1::pumpAudio(*audio);
        }
        const uint32_t before_logic = h1_raw_tick_80hz();
        const auto logic_rtc = tracePacing ? h1::rasterTicks() : 0;
        if (tracePacing) recordPacing(inputPhase, before_logic - tick, logic_rtc - input_rtc);
        const bool advanced = root.advance();
        if (advanced) {
            if (hasTap) {
                // Key.isDown must see a retained tap throughout a logic frame.
                for (unsigned i = 0; i < keyCount; ++i) {
                    if (pressed[i] != key::INVALID) taps[i].advanced();
                }
            }
            if (flash_core_result[16]) {
                const auto gap = (before_logic - last_logic) * 25;
                if (gap > flash_core_result[47]) flash_core_result[47] = gap;
                if (tracePacing)
                    recordPacing(logicInterval, before_logic - last_logic, logic_rtc - last_logic_rtc);
            }
            last_logic = before_logic;
            last_logic_rtc = logic_rtc;
            ++flash_core_result[16];
            if (audio) gnash::h1::pumpAudio(*audio);
        }
        const auto logic_ticks = h1_raw_tick_80hz() - before_logic;
        flash_core_result[24] += logic_ticks;
        if (tracePacing) recordPacing(logicPhase, logic_ticks, h1::rasterTicks() - logic_rtc);
        const int next_frame = root.timeToNextFrame();
        flash_core_result[39] = next_frame < 0 ? static_cast<unsigned>(-next_frame) : 0;
        if (next_frame < 0 && static_cast<std::uint32_t>(-next_frame) > flash_core_result[29]) {
            flash_core_result[29] = static_cast<std::uint32_t>(-next_frame);
        }
        redraw |= advanced || changed;
        if (redraw) {
            InvalidatedRanges ranges;
            const bool preciseDamage = gnash_precise_damage_mode != 0;
            const auto startedBounds = tracePacing ? h1::rasterTicks() : 0;
            if (!flash_core_result[8]) ranges.setWorld();
            else {
                // Keep genuinely intersecting bounds together, but avoid snapping
                // nearby independent bounds into a substantially larger region.
                if (preciseDamage) ranges.setSnapFactor(1.00001f);
                root.add_invalidated_bounds(ranges, false);
                ranges.growBy(40.0f / renderScale);
                ranges.combineRanges();
            }
            if (tracePacing) {
                ++gnash_damage_regions_profile[0];
                gnash_damage_regions_profile[1] += h1::rasterTicks() - startedBounds;
            }
            if (!ranges.isNull()) {
                const auto damageAuditMode = gnash_damage_audit_mode;
                const bool auditDamage = preciseDamage && damageAuditMode && flash_core_result[8];
                const auto trimAuditEvery = gnash_opaque_trim_audit_every;
                const auto coverAuditEvery = gnash_opaque_cover_audit_every;
                const auto flatTileAuditEvery = gnash_flat_tile_audit_every;
                const auto largeFillAuditEvery = gnash_large_fill_coverage_audit_every;
                const auto directCurveAuditEvery = gnash_direct_curve_audit_every;
                const auto detailAuditEvery = gnash_detail_timing_audit_every;
                const auto glyphAuditEvery = gnash_glyph_coverage_audit_every;
                const auto curveAuditEvery = directCurveAuditEvery ? directCurveAuditEvery :
                    (detailAuditEvery ? detailAuditEvery :
                        (glyphAuditEvery ? glyphAuditEvery : gnash_exact_curve_audit_every));
                const auto auditEvery = trimAuditEvery ? trimAuditEvery :
                    (coverAuditEvery ? coverAuditEvery : (flatTileAuditEvery ? flatTileAuditEvery :
                        (largeFillAuditEvery ? largeFillAuditEvery : curveAuditEvery)));
                const bool auditCache = auditEvery && !auditDamage && flash_core_result[8] &&
                    cacheAuditSequence++ % auditEvery == 0;
                auto& curveMode = directCurveAuditEvery ? gnash_direct_curve_mode :
                    (detailAuditEvery ? h1::gnash_detail_timing :
                        (glyphAuditEvery ? gnash_glyph_coverage_mode : gnash_exact_curve_mode));
                auto* curveAudit = directCurveAuditEvery ? gnash_direct_curve_audit_profile :
                    (detailAuditEvery ? gnash_detail_timing_audit_profile :
                        (glyphAuditEvery ? gnash_glyph_coverage_audit_profile : gnash_exact_curve_audit_profile));
                auto& cacheMode = trimAuditEvery ? gnash_opaque_trim_mode :
                    (coverAuditEvery ? gnash_opaque_cover_mode : (flatTileAuditEvery ? gnash_flat_tile_mode :
                        (largeFillAuditEvery ? gnash_large_fill_coverage_mode : curveMode)));
                auto* cacheAudit = trimAuditEvery ? gnash_opaque_trim_audit_profile :
                    (coverAuditEvery ? gnash_opaque_cover_audit_profile : (flatTileAuditEvery ? gnash_flat_tile_audit_profile :
                        (largeFillAuditEvery ? gnash_large_fill_coverage_audit_profile : curveAudit)));
                const auto auditOnMode = trimAuditEvery || coverAuditEvery ? 2u : 1u;
                const auto originalCacheMode = auditCache ? cacheMode : 0;
                const bool optimizedFirst = auditCache && (cacheAudit[0] & 1u) == 0;
                InvalidatedRanges referenceRanges;
                if (auditDamage) {
                    if (damageAuditMode == 2) referenceRanges.setWorld();
                    else {
                        root.add_invalidated_bounds(referenceRanges, false);
                        referenceRanges.growBy(40.0f / renderScale);
                        referenceRanges.combineRanges();
                    }
                }
                if (auditDamage || auditCache) {
                    auditBeforeDraw.assign(pixels, pixels + pixelCount);
                }
                if (auditCache) cacheMode = optimizedFirst ? auditOnMode : 0;
                const bool rootInvalidated = gnash_trace_slow_frame && root.getRootMovie().invalidated();
                const bool recordDraw = tracePacing && gnash_render_cost_mode;
                const auto beforeCompare = recordDraw ? gnash_present_damage[0] : 0;
                const auto beforeTrim = recordDraw ? gnash_opaque_trim_profile[0] : 0;
                const uint32_t before_draw = h1_raw_tick_80hz();
                const auto draw_rtc = tracePacing ? h1::rasterTicks() : 0;
                const auto cacheDrawStart = auditCache ? h1::rasterTicks() : 0;
                {
                    h1::RasterTimer timer(h1::render_total);
                    renderer->set_invalidated_regions(ranges);
                    root.display();
                }
                if (auditCache) {
                    const auto firstTicks = h1::rasterTicks() - cacheDrawStart;
                    auditCandidate.assign(pixels, pixels + pixelCount);
                    std::copy(auditBeforeDraw.begin(), auditBeforeDraw.end(), pixels);
                    cacheMode = optimizedFirst ? 0 : auditOnMode;
                    h1::serviceAudioDuringWork();
                    const auto secondStart = h1::rasterTicks();
                    renderer->set_invalidated_regions(ranges);
                    root.display();
                    const auto secondTicks = h1::rasterTicks() - secondStart;
                    cacheMode = originalCacheMode;
                    const unsigned order = optimizedFirst ? 3 : 5;
                    cacheAudit[order] += firstTicks;
                    cacheAudit[order + 1] += secondTicks;
                    cacheAudit[7] += optimizedFirst;
                    unsigned different = 0;
                    unsigned maximumRgbError = 0, totalRgbError = 0, highErrorPixels = 0;
                    for (std::size_t i = 0; i < pixelCount; ++i) {
                        if (pixels[i] != auditCandidate[i]) {
                            ++different;
                            if (trimAuditEvery && !gnash_opaque_trim_pixel_difference[0]) {
                                gnash_opaque_trim_pixel_difference[0] = flash_core_result[8] + 1;
                                gnash_opaque_trim_pixel_difference[1] = i % renderWidth;
                                gnash_opaque_trim_pixel_difference[2] = i / renderWidth;
                                gnash_opaque_trim_pixel_difference[3] = optimizedFirst ? pixels[i] : auditCandidate[i];
                                gnash_opaque_trim_pixel_difference[4] = optimizedFirst ? auditCandidate[i] : pixels[i];
                            }
                            if (flatTileAuditEvery || trimAuditEvery) {
                                unsigned pixelError = 0;
                                for (unsigned shift = 0; shift < 24; shift += 8) {
                                    const int first = (pixels[i] >> shift) & 255u;
                                    const int second = (auditCandidate[i] >> shift) & 255u;
                                    const unsigned error = std::abs(first - second);
                                    pixelError = std::max(pixelError, error);
                                    totalRgbError += error;
                                }
                                maximumRgbError = std::max(maximumRgbError, pixelError);
                                highErrorPixels += pixelError > 32;
                            }
                        }
                        if ((i & 8191u) == 8191u) h1::serviceAudioDuringWork();
                    }
                    if (flatTileAuditEvery) {
                        if (maximumRgbError > gnash_flat_tile_error[0])
                            gnash_flat_tile_error[0] = maximumRgbError;
                        const auto total = gnash_flat_tile_error[1];
                        gnash_flat_tile_error[1] = total + totalRgbError;
                        if (total + totalRgbError < total) ++gnash_flat_tile_error[2];
                        gnash_flat_tile_error[3] += highErrorPixels;
                    }
                    if (trimAuditEvery && maximumRgbError > gnash_opaque_trim_pixel_difference[5])
                        gnash_opaque_trim_pixel_difference[5] = maximumRgbError;
                    ++cacheAudit[0];
                    if (different) {
                        ++cacheAudit[1];
                        cacheAudit[2] += different;
                        if (!optimizedFirst)
                            std::copy(auditCandidate.begin(), auditCandidate.end(), pixels);
                    }
                }
                if (tracePacing) {
                    const auto& clips = renderer->outputClips();
                    gnash_damage_regions_profile[2] += clips.size();
                    for (const auto& clip : clips) {
                        const unsigned w = clip.getMaxX() - clip.getMinX() + 1;
                        const unsigned h = clip.getMaxY() - clip.getMinY() + 1;
                        gnash_damage_regions_profile[3] += w * h;
                    }
                }
                if (auditDamage) {
                    std::vector<geometry::Range2d<int>> optimizedClips;
                    if (damageAuditMode == 2) optimizedClips = renderer->outputClips();
                    auditCandidate.assign(pixels, pixels + pixelCount);
                    std::copy(auditBeforeDraw.begin(), auditBeforeDraw.end(), pixels);
                    renderer->set_invalidated_regions(referenceRanges);
                    root.display();
                    unsigned different = 0, outside = 0, outsideVisible = 0;
                    for (size_t i = 0; i < pixelCount; ++i) {
                        const auto changed = pixels[i] ^ auditCandidate[i];
                        if (changed) {
                            ++different;
                            if (damageAuditMode == 2) {
                                const int x = i % renderWidth, y = i / renderWidth;
                                const bool covered = std::any_of(optimizedClips.begin(), optimizedClips.end(),
                                    [&](const auto& clip) {
                                        return x >= clip.getMinX() && x <= clip.getMaxX() &&
                                            y >= clip.getMinY() && y <= clip.getMaxY();
                                    });
                                if (!covered) {
                                    ++outside;
                                    outsideVisible += (changed & visibleColorBits) != 0;
                                }
                            }
                        }
                        if ((i & 8191u) == 8191u) h1::serviceAudioDuringWork();
                    }
                    gnash_damage_outside_profile[0] += outside;
                    gnash_damage_outside_profile[1] += outsideVisible;
                    ++gnash_damage_audit_profile[0];
                    if (different) {
                        ++gnash_damage_audit_profile[1];
                        gnash_damage_audit_profile[2] += different;
                        if (different > gnash_damage_audit_profile[3]) gnash_damage_audit_profile[3] = different;
                    }
                }
                const uint32_t before_present = h1_raw_tick_80hz();
                const auto present_rtc = tracePacing ? h1::rasterTicks() : 0;
                flash_core_result[25] += before_present - before_draw;
                if (tracePacing) recordPacing(drawPhase, before_present - before_draw, present_rtc - draw_rtc);
                const bool first = flash_core_result[8] == 0;
                // completeLoad starts the cooperative loader. Keep its progress
                // visible while first-frame initialization waits for assets.
                if (first) {
                    loading.loaded();
                    if (progressive) {
                        gnash_progressive_load[0] = definition->get_bytes_loaded();
                        gnash_progressive_load[1] = definition->get_loading_frame();
                    }
                }
                const bool updated = halfSize
                    ? updateLcdHalfSize(pixels, previousPixels, lcd, first)
                    : updateLcd(pixels, previousPixels, lcd, first,
                                renderer->outputClips(), clipOutput, auditClips);
                const auto presented = h1_raw_tick_80hz();
                const auto presented_rtc = tracePacing ? h1::rasterTicks() : 0;
                if (first) flash_core_result[57] = h1::rasterTicks() - loadStarted;
                flash_core_result[26] += presented - before_present;
                if (tracePacing) recordPacing(presentPhase, presented - before_present, presented_rtc - present_rtc);
                ++flash_core_result[8];
                if (recordDraw) {
                    const auto count = gnash_render_cost_count;
                    auto& sample = gnash_render_cost_draws[count % 64];
                    sample[0] = flash_core_result[8];
                    sample[1] = flash_core_result[17] + updated;
                    sample[2] = flash_core_result[16];
                    sample[3] = draw_rtc;
                    sample[4] = present_rtc - draw_rtc;
                    sample[5] = presented_rtc - present_rtc;
                    sample[6] = gnash_present_damage[0] - beforeCompare;
                    const auto& clips = renderer->outputClips();
                    sample[7] = clips.size();
                    sample[8] = gnash_opaque_trim_profile[0] - beforeTrim;
                    sample[9] = (updated ? 1u : 0u) | (auditCache ? 2u : 0u);
                    if (clips.size() == 1) {
                        sample[10] = clips.front().getMinX();
                        sample[11] = clips.front().getMinY();
                        sample[12] = clips.front().getMaxX();
                        sample[13] = clips.front().getMaxY();
                    } else {
                        for (unsigned i = 10; i < 14; ++i) sample[i] = 0;
                    }
                    gnash_render_cost_count = count + 1;
                }
                if (updated) {
                    motionProbe.presented(previousPixels, presented_rtc);
                    if (flash_core_result[17]) {
                        const auto gap = (presented - last_changed) * 25;
                        if (gap > flash_core_result[48]) flash_core_result[48] = gap;
                        if (tracePacing)
                            recordPacing(visibleInterval, presented - last_changed, presented_rtc - last_changed_rtc);
                    }
                    if (tracePacing) {
                        const bool trace = gnash_trace_slow_frame != 0;
                        visibleWork.presented(presented_rtc - last_changed_rtc, flash_core_result[17] + 1,
                            trace ? root.getRootMovie().get_current_frame() + 1 : 0,
                            trace ? renderer->outputClips().size() : 0, rootInvalidated);
                    }
                    last_changed = presented;
                    last_changed_rtc = presented_rtc;
                    ++flash_core_result[17];
                }
            }
            redraw = false;
        }
        flash_core_result[19] = tick;
        SDL_Delay(0);
    }
}

std::string movieUrl(const char* nativePath)
{
    char decoded[1536] = {};
    char* input = const_cast<char*>(nativePath);
    char* output = decoded;
    size_t left = std::strlen(nativePath), room = sizeof(decoded) - 1;
    const iconv_t converter = iconv_open("UTF-8", "GB18030");
    if (converter == reinterpret_cast<iconv_t>(-1))
        throw std::runtime_error("H1 filename conversion");
    const bool valid = iconv(converter, &input, &left, &output, &room) != size_t(-1);
    iconv_close(converter);
    if (!valid) throw std::runtime_error("Invalid H1 filename");

    std::string url = "file:///";
    // Keep A: aliases compatible with existing local file URLs and SWF links.
    const char* path = decoded;
    if ((path[0] == 'A' || path[0] == 'a') && path[1] == ':') path += 2;
    if (*path == '\\' || *path == '/') ++path;
    for (; *path; ++path) {
        if (*path == '%') url += "%25";
        else if (*path == '#') url += "%23";
        else url += *path == '\\' ? '/' : *path;
    }
    return url;
}
}

void gnashH1ReportSwfProgress(const gnash::movie_definition* movie, std::size_t bytes)
{
    static unsigned sampled = 0;
    constexpr auto sampleCount = sizeof(gnash_loader_heap_samples) / sizeof(gnash_loader_heap_samples[0]);
    while (sampled < sampleCount &&
            bytes >= (sampled + 1) * 1024 * 1024) {
        auto* sample = gnash_loader_heap_samples[sampled++];
        sample[0] = bytes;
        sample[1] = h1ns_heap_live;
        sample[2] = h1ns_heap_reserved;
        sample[3] = h1ns_heap_blocks;
    }
    if (loadingScreen) loadingScreen->update(movie, bytes);
}

#if defined(__mips__)
extern "C" void* h1_agg_path_alloc(std::size_t bytes)
{
    void* memory;
    if (bytes == agg_vertex_reserve.slot_size) {
        memory = agg_vertex_reserve.take(gnash_path_block_pool[0], gnash_path_block_pool[3]);
    } else if (bytes == agg_table_reserve.slot_size) {
        memory = agg_table_reserve.take(gnash_path_block_pool[1], gnash_path_block_pool[4]);
    } else {
        return nullptr;
    }
    if (!memory) ++gnash_path_block_pool[2];
    return memory;
}

extern "C" bool h1_agg_path_free(void* memory)
{
    return agg_vertex_reserve.release(memory) || agg_table_reserve.release(memory);
}
#endif

extern "C" void flash_capture_keys_during_work(std::uint32_t tick)
{
    if (playbackKeyboard) playbackKeyboard->capture(tick);
}

extern "C" void flash_sdl_idle() { h1_power_poll(); }
extern "C" void flash_player_emergency_close()
{
    gnash::h1::closeAudio();
    display_close();
}

extern "C" void flash_runtime_run()
{
    using namespace gnash;
    flash_core_result[1] = 2;
    try {
        RcInitFile& config = RcInitFile::getDefaultInstance();
        config.setSOLReadOnly(false);
        config.setLocalConnection(true);
        LogFile::getDefaultInstance().setVerbosity(1);
        const bool use_niuniu = h1_game_code_down(106);
        const bool save_fixture = h1_game_code_down(h1_game_key_code(H1_KEY_C));
        const bool use_mota = h1_game_code_down(h1_game_key_code(H1_KEY_M));
        const bool picker = !use_niuniu && !save_fixture && !use_mota;
        gnash_reuse_keyboard_levels = picker;
        gnash_fine_playback_clock = picker;
        gnash_minimum_logic_spacing = picker;
        gnash_rect_mask_fast_path = picker ? 2 : 0;
        const bool exactGeometry = h1_game_code_down(h1_game_key_code(H1_KEY_PAGE_UP));
        gnash_fast_strokes = picker ? !exactGeometry : h1_game_code_down(103);
        gnash_mxu_masks = h1_game_code_down(h1_game_key_code(H1_KEY_Z));
        const bool maskDiagnostic = h1_game_code_down(h1_game_key_code(H1_KEY_LEFT_ALT));
        gnash_aligned_mxu_masks_only = gnash_mxu_masks && maskDiagnostic;
        gnash_uniform_mask_spans = !h1_game_code_down(h1_game_key_code(H1_KEY_SYMBOL));
        gnash_trace_uniform_mask_groups = !gnash_mxu_masks && maskDiagnostic;
        gnash_group_compound_solid = h1_game_code_down(h1_game_key_code(H1_KEY_ENTER));
        gnash_trace_actions = h1_game_code_down(h1_game_key_code(H1_KEY_H));
        gnash_gc_gap = picker || h1_game_code_down(h1_game_key_code(H1_KEY_X)) ? 256u : 0u;
        const bool halfSize = h1_game_code_down(h1_game_key_code(H1_KEY_SHIFT));
        // Match the old half-size curve tolerance in displayed LCD pixels.
        gnash_fast_curve_limit = halfSize ? 128 : 256;
        const bool audioEnabled = !h1_game_code_down(h1_game_key_code(H1_KEY_V));
        flash_core_result[35] = gnash_fast_strokes;
        flash_core_result[36] = halfSize;
        flash_core_result[37] = gnash_mxu_masks;
        flash_core_result[38] = gnash_gc_gap;
        flash_core_result[41] = save_fixture;
        flash_core_result[43] = audioEnabled;
        flash_core_result[44] = gnash_fast_strokes ? gnash_fast_curve_limit : 0;
        flash_core_result[49] = gnash_trace_actions;
        gnash_trace_root_rewind = h1_game_code_down(h1_game_key_code(H1_KEY_P));
        gnash::h1::gnash_detail_timing = gnash_trace_root_rewind;
        flash_core_result[50] = gnash_trace_root_rewind;
        flash_core_result[51] = !h1_game_code_down(h1_game_key_code(H1_KEY_D)) ? 1 : 0;
        if (h1_game_code_down(h1_game_key_code(H1_KEY_E))) flash_core_result[51] |= 2;
        gnash_single_style_raster = !h1_game_code_down(h1_game_key_code(H1_KEY_J));
        gnash_direct_single_style = gnash_single_style_raster && !h1_game_code_down(h1_game_key_code(H1_KEY_K));
        flash_core_result[52] = gnash_single_style_raster;
        flash_core_result[53] = gnash_direct_single_style;
        gnash_case_key_cache = !h1_game_code_down(h1_game_key_code(H1_KEY_B));
        flash_core_result[54] = gnash_case_key_cache;
        gnash_constant_gradient_rows = !h1_game_code_down(h1_game_key_code(H1_KEY_G));
        gnash_integer_gradient_rows = !h1_game_code_down(h1_game_key_code(H1_KEY_S));
        gnash_gradient_lut_cache = !h1_game_code_down(h1_game_key_code(H1_KEY_PAGE_DOWN));
        flash_core_result[55] = gnash_constant_gradient_rows;
        const bool ipuJpeg = h1_game_code_down(h1_game_key_code(H1_KEY_I));
        const bool planarJpeg = h1_game_code_down(h1_game_key_code(H1_KEY_U));
        gnash_jpeg_mode = (ipuJpeg ? 1u : 0u) | (planarJpeg ? 2u : 0u);
        gnash_defer_jpeg2 = !h1_game_code_down(h1_game_key_code(H1_KEY_RIGHT_ALT));
        gnash_bound_long_mp3_pcm = gnash_defer_jpeg2;
        gnash_checkpoint_glyphs_enabled = !h1_game_code_down(h1_game_key_code(H1_KEY_UP));
        gnash_progressive_loading = h1_game_code_down(h1_game_key_code(H1_KEY_CONFIRM));
        gnash_share_cws_assets = h1_game_code_down(h1_game_key_code(H1_KEY_DOWN));
        gnash_defer_sprite_timelines = !picker && h1_game_code_down(h1_game_key_code(H1_KEY_PAGE_UP));
        flash_core_result[56] = gnash_jpeg_mode;
        gnash_opaque_spans = !h1_game_code_down(h1_game_key_code(H1_KEY_A));
        flash_core_result[58] = gnash_opaque_spans;
        gnash_local_rewind_damage = !h1_game_code_down(h1_game_key_code(H1_KEY_F));
        flash_core_result[59] = gnash_local_rewind_damage;
        gnash_fast_instance_names = !h1_game_code_down(h1_game_key_code(H1_KEY_N));
        flash_core_result[60] = gnash_fast_instance_names;
        gnash_packed_characters = !h1_game_code_down(h1_game_key_code(H1_KEY_Y));
        flash_core_result[61] = gnash_packed_characters;
        flash_pcm_bulk_buffers = !h1_game_code_down(h1_game_key_code(H1_KEY_T));
        gnash_reuse_mix_scratch = !h1_game_code_down(h1_game_key_code(H1_KEY_DELETE));
        gnash_service_audio_edges = !h1_game_code_down(h1_game_key_code(H1_KEY_SPACE));
        flash_core_result[62] = flash_pcm_bulk_buffers;
        gnash_packed_fill_spans = !h1_game_code_down(h1_game_key_code(H1_KEY_L));
        flash_core_result[63] = gnash_packed_fill_spans;
        gnash_bgra_span_mode = h1_game_code_down(h1_game_key_code(H1_KEY_R)) ? 0u :
                               h1_game_code_down(h1_game_key_code(H1_KEY_W)) ? 2u : 1u;
        gnash_fast_opaque_coverage = !h1_game_code_down(h1_game_key_code(H1_KEY_Q));
        gnash_fill_curve_cache = h1_game_code_down(h1_game_key_code(H1_KEY_O));
        if (save_fixture) {
            play("file:///FLASH/GNSAVCHK/COUNTERS.SWF", "A:\\FLASH\\GNSAVCHK\\COUNTERS.SWF", halfSize, audioEnabled);
        } else if (use_niuniu) {
            play("file:///FLASH/NIUNIU.SWF", "A:\\FLASH\\NIUNIU.SWF", halfSize, audioEnabled);
        } else if (use_mota) {
            play("file:///FLASH/MOTA50.SWF", "A:\\FLASH\\MOTA50.SWF", halfSize, audioEnabled);
        } else {
            // 飞天动漫 in the native GUI's GB18030 encoding.
            constexpr char defaultDirectory[] = "A:\\\xb7\xc9\xcc\xec\xb6\xaf\xc2\xfe\\";
            char selected[512] = {};
            flash_core_result[42] = 1;
            gui<void(*)(const char*, const char*, char*)>(0x9ec)(defaultDirectory, "swf", selected);
            if (selected[0]) {
                flash_core_result[42] = 2;
                play(movieUrl(selected).c_str(), selected, halfSize, audioEnabled);
            } else {
                // The V1.41 picker leaves game display mode enabled on cancel.
                // Open a context so the common close below restores desktop drawing.
                display_open();
            }
        }
    } catch (const std::exception& error) {
        std::fprintf(stderr, "GNASH_ERROR %s\n", error.what());
        flash_core_result[2] = 1;
    }
    display_close();
    if (FILE* log = std::fopen("/FLASH/GNASH.LOG", "wb")) {
        std::fwrite(h1ns_log, 1, h1ns_log_size, log);
        std::fclose(log);
    }
    h1_cpp_finish();
    flash_core_result[3] = h1ns_heap_peak;
    flash_core_result[4] = h1ns_heap_live;
    h1ns_io_release();
    h1ns_heap_release();
    flash_core_result[5] = h1ns_heap_integrity;
    flash_core_result[6] = h1ns_heap_live;
    flash_core_result[1] = flash_core_result[2] ? 0xdead : 0x600d;
}
