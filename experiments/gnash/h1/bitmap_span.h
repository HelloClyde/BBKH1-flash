#pragma once

#include "agg_color_rgba.h"
#include "agg_image_filters.h"
#include <algorithm>
#include <array>
#include <cstdint>

namespace gnash {
namespace h1 {

struct HorizontalBitmapCoordinates {
    int firstX, pastX, y;
};

// Exact AGG endpoint rounding for a 0.5-pixel filter and no X-to-Y shear.
// Stay within ranges where the products fit in signed 32 bits and binary64
// rounding in AGG cannot reach a tie in the rational /65535 coordinates.
class HalfPixelBitmapMatrix {
public:
    HalfPixelBitmapMatrix(int a, int c, int d, int tx, int ty)
        : a_(a), c_(c), d_(d), tx_(tx), ty_(ty),
          eligible_(bounded(a, 262144) && bounded(c, 262144) && bounded(d, 262144) &&
                    bounded(tx, 8192) && bounded(ty, 8192))
    {}

    bool coordinates(int x, int y, unsigned len, HorizontalBitmapCoordinates& result) const
    {
        if (!eligible_ || !bounded(x, 1024) || !bounded(y, 1024) || !len ||
                len > static_cast<unsigned>(1024 - x)) return false;
        const int yCenter = 2 * y + 1;
        const int first = (2 * x + 1) * a_ + yCenter * c_;
        const int past = first + (2 * static_cast<int>(len)) * a_;
        // The integer translations add multiples of one subpixel scale, so
        // they can be applied after rounding the non-integral part.
        const int xTranslation = tx_ * 256;
        result = {subpixel(first) + xTranslation, subpixel(past) + xTranslation,
                  subpixel(yCenter * d_) + ty_ * 256};
        return true;
    }

    bool rectangleRow(int y, int& sourceY) const
    {
        if (!eligible_ || c_ || !bounded(y, 1024)) return false;
        sourceY = subpixel((2 * y + 1) * d_) + ty_ * 256;
        return true;
    }

    template<class Interpolator>
    bool begin(Interpolator& line, int x, int y, unsigned len, int& sourceY) const
    {
        HorizontalBitmapCoordinates points;
        if (!coordinates(x, y, len, points)) return false;
        sourceY = points.y;
        line.begin_horizontal_at(points.firstX, points.pastX, len);
        return true;
    }

private:
    static bool bounded(int value, int limit) { return value >= -limit && value <= limit; }

    static int subpixel(int value)
    {
        const unsigned magnitude = value < 0 ? -value : value;
        // round(n * 128 / 65535), where 65536 = 65535 + 1.
        const unsigned whole = magnitude >> 9;
        const unsigned remainder = ((magnitude & 511u) << 7) + whole + 32767u;
        const unsigned extra = remainder >> 16;
        const int rounded = whole + extra + (((remainder & 65535u) + extra) >= 65535u);
        return value < 0 ? -rounded : rounded;
    }

    int a_, c_, d_, tx_, ty_;
    bool eligible_;
};

// Nearest-neighbor rows with the same projected X coordinates can share
// their column offsets across scanlines and images. No pixel data is cached.
class TiledBitmapColumnCache {
public:
    static constexpr unsigned maxPixels = 32;

    template<unsigned channels, class Interpolator>
    const std::uint8_t* offsets(const HorizontalBitmapCoordinates& points,
                                unsigned width, unsigned len, Interpolator& line,
                                volatile std::uint32_t* profile)
    {
        const unsigned xMask = (width << agg::image_subpixel_shift) - 1;
        const Key key = {static_cast<unsigned>(points.firstX) & xMask,
            points.pastX - points.firstX, (channels << 16) | (width << 8) | len};
        auto& cached = select(key);
        if (cached.key == key) {
            if (profile) { ++profile[0]; profile[2] += len; }
            return cached.offsets;
        }
        if (profile) { ++profile[1]; profile[3] += len; }
        line.begin_horizontal_at(points.firstX, points.pastX, len);
        for (unsigned i = 0; i < len; ++i) {
            const auto column = static_cast<unsigned>(line.horizontal_coordinate() >>
                agg::image_subpixel_shift) & (width - 1);
            cached.offsets[i] = channels * column;
            line.advance_horizontal();
        }
        cached.key = key;
        return cached.offsets;
    }

private:
    struct Key {
        unsigned firstX;
        int deltaX;
        unsigned layout;

        bool operator==(const Key& other) const
        {
            return firstX == other.firstX && deltaX == other.deltaX && layout == other.layout;
        }
    };

    struct Entry {
        Key key;
        std::uint8_t offsets[maxPixels];
    };

    Entry& select(const Key& key)
    {
        const auto hash = key.firstX * 0x7feb352du +
            static_cast<unsigned>(key.deltaX) * 0x846ca68bu + key.layout * 0x9e3779b9u;
        return entries_[(hash ^ (hash >> 16)) & (entries_.size() - 1)];
    }

    std::array<Entry, 512> entries_{};
};

// Clamped or power-of-two tiled RGB/RGBA sampling with no x-to-y term.
// Keep AGG's subpixel start, end, and DDA in X; source rows stay fixed.
template<unsigned channels, bool smooth, bool tiled = false,
         class Buffer, class Interpolator, class Generator>
bool sampleHorizontalBitmap(agg::rgba8* span, int x, int y, unsigned len,
                            const Buffer& bitmap, Interpolator& line, const Generator& filter,
                            const HalfPixelBitmapMatrix* fixed = nullptr,
                            TiledBitmapColumnCache* cache = nullptr,
                            volatile std::uint32_t* cacheProfile = nullptr)
{
    constexpr int shift = agg::image_subpixel_shift;
    constexpr int scale = agg::image_subpixel_scale;
    constexpr int mask = agg::image_subpixel_mask;
    const int lastX = static_cast<int>(bitmap.width()) - 1;
    const int lastY = static_cast<int>(bitmap.height()) - 1;
    const auto sourceIndex = [](int value, int maximum) {
        return tiled ? static_cast<int>(static_cast<unsigned>(value) & static_cast<unsigned>(maximum))
                     : std::min(maximum, std::max(0, value));
    };

    int sourceY;
    HorizontalBitmapCoordinates points;
    const bool fixedUsed = fixed && fixed->coordinates(x, y, len, points);
    if (fixedUsed) {
        if (tiled && !smooth && cache && len <= TiledBitmapColumnCache::maxPixels && lastX < 64) {
            const auto* offsets = cache->offsets<channels>(points, lastX + 1, len, line, cacheProfile);
            const auto* row = bitmap.row_ptr(sourceIndex(points.y >> shift, lastY));
            for (unsigned i = 0; i < len; ++i) {
                const auto* p = row + offsets[i];
                span[i] = agg::rgba8(p[0], p[1], p[2], channels == 4 ? p[3] : 255);
            }
            return true;
        }
        sourceY = points.y;
        line.begin_horizontal_at(points.firstX, points.pastX, len);
    } else {
        line.begin(x + filter.filter_dx_dbl(), y + filter.filter_dy_dbl(), len);
        sourceY = line.vertical_coordinate();
    }
    if (smooth) sourceY -= filter.filter_dy_int();
    const int top = sourceY >> shift;
    const auto* row0 = bitmap.row_ptr(sourceIndex(top, lastY));
    const auto* row1 = smooth ? bitmap.row_ptr(sourceIndex(top + 1, lastY)) : nullptr;
    const unsigned bottomWeight = sourceY & mask;
    const unsigned topWeight = scale - bottomWeight;
    const int xOffset = smooth ? filter.filter_dx_int() : 0;

    for (unsigned i = 0; i < len; ++i) {
        const int sourceX = line.horizontal_coordinate() - xOffset;
        const int left = sourceX >> shift;
        const int first = channels * sourceIndex(left, lastX);
        const auto* p = row0 + first;
        if (smooth) {
            const int right = channels * sourceIndex(left + 1, lastX);
            const auto* q = row0 + right;
            const auto* u = row1 + first;
            const auto* v = row1 + right;
            const unsigned wx = sourceX & mask;
            const unsigned wp = (scale - wx) * topWeight;
            const unsigned wq = wx * topWeight;
            const unsigned wu = (scale - wx) * bottomWeight;
            const unsigned wv = wx * bottomWeight;
            const auto channel = [&](unsigned n) {
                constexpr unsigned rounding = scale * scale / 2;
                return (wp * p[n] + wq * q[n] + wu * u[n] + wv * v[n] + rounding) >> (shift * 2);
            };
            span[i] = agg::rgba8(channel(0), channel(1), channel(2), channels == 4 ? channel(3) : 255);
        } else {
            span[i] = agg::rgba8(p[0], p[1], p[2], channels == 4 ? p[3] : 255);
        }
        line.advance_horizontal();
    }
    return fixedUsed;
}

// Scoped to a single clipped rectangle and its bitmap style. Keep an owned
// copy of the offsets, since drawing other styles can replace cache entries.
struct TiledRgbRectangleColumns {
    unsigned count = 0, rowMask = 0;
    int x = 0;
    std::uint8_t offsets[TiledBitmapColumnCache::maxPixels];
    volatile std::uint32_t* profile = nullptr;
};

// The direct rectangle rasterizer gives every interior pixel the same cover.
// Write the opaque core as BGRA words and use the original AGG operation at its edges.
template<class Blender>
bool packTiledRgbRectangleSpan(std::uint8_t* dest, const std::uint8_t* covers, unsigned len,
                               const std::uint8_t* row, const std::uint8_t* offsets,
                               volatile std::uint32_t* profile)
{
#if defined(__GNUC__) && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
    if (!len) return false;
    const unsigned first = covers[0] == 255 ? 0 : 1;
    const unsigned past = covers[len - 1] == 255 ? len : len - 1;
    if (past < first + 4 || covers[1] != 255) {
        if (profile) ++profile[3];
        return false;
    }
    if (reinterpret_cast<std::uintptr_t>(dest) & 3u) {
        if (profile) ++profile[4];
        return false;
    }

    auto* output = static_cast<std::uint8_t*>(__builtin_assume_aligned(dest, 4));
    for (unsigned i = first; i < past; ++i) {
        const auto* rgb = row + offsets[i];
        const std::uint32_t bgra = 0xff000000u | (static_cast<std::uint32_t>(rgb[0]) << 16) |
            (static_cast<std::uint32_t>(rgb[1]) << 8) | rgb[2];
        __builtin_memcpy(output + i * 4, &bgra, sizeof bgra);
    }
    const auto blendEdge = [&](unsigned i) {
        const auto* rgb = row + offsets[i];
        Blender::copy_or_blend_pix(dest + i * 4, rgb[0], rgb[1], rgb[2], 255, covers[i]);
    };
    if (first) blendEdge(0);
    if (past != len) blendEdge(past);
    if (profile) {
        ++profile[0];
        profile[1] += past - first;
        profile[2] += first + len - past;
    }
    return true;
#else
    return false;
#endif
}

template<class Style, class Renderer>
auto blendPreparedBitmapRectangle(Style& style, Renderer& renderer, int x, int y, unsigned len,
                                  const std::uint8_t* covers, unsigned fill,
                                  TiledRgbRectangleColumns* columns, int)
    -> decltype(style.blendDirectBitmap(renderer, x, y, len, covers, fill, columns))
{
    return style.blendDirectBitmap(renderer, x, y, len, covers, fill, columns);
}

template<class Style, class Renderer>
bool blendPreparedBitmapRectangle(Style&, Renderer&, int, int, unsigned, const std::uint8_t*,
                                  unsigned, TiledRgbRectangleColumns*, long)
{
    return false;
}

// Fused RGB24 nearest-neighbor lookup and BGRA compositing. Retain the full
// AGG span for column rounding and apply the original coverage per pixel.
template<class Blender, class Buffer, class Interpolator>
bool blendTiledRgbSpan(std::uint8_t* dest, const std::uint8_t* covers,
                      int x, int y, unsigned len, const Buffer& bitmap,
                      Interpolator& line, const HalfPixelBitmapMatrix& fixed,
                      TiledBitmapColumnCache& cache, volatile std::uint32_t* cacheProfile,
                      TiledRgbRectangleColumns* rectangle = nullptr,
                      bool packOpaque = false, volatile std::uint32_t* packedProfile = nullptr)
{
    const std::uint8_t* offsets;
    unsigned rowMask;
    int sourceY;
    if (rectangle && rectangle->count && rectangle->count == len && rectangle->x == x &&
            fixed.rectangleRow(y, sourceY)) {
        offsets = rectangle->offsets;
        rowMask = rectangle->rowMask;
        if (rectangle->profile) {
            ++rectangle->profile[1];
            rectangle->profile[2] += len;
        }
    } else {
        const unsigned width = bitmap.width(), height = bitmap.height();
        if (!width || width > 64 || (width & (width - 1)) || !height || (height & (height - 1)) ||
                len > TiledBitmapColumnCache::maxPixels) return false;
        HorizontalBitmapCoordinates points;
        if (!fixed.coordinates(x, y, len, points)) return false;
        offsets = cache.offsets<3>(points, width, len, line, cacheProfile);
        rowMask = height - 1;
        sourceY = points.y;
        if (rectangle && fixed.rectangleRow(y, sourceY)) {
            rectangle->count = len;
            rectangle->rowMask = rowMask;
            rectangle->x = x;
            std::copy_n(offsets, len, rectangle->offsets);
            if (rectangle->profile) ++rectangle->profile[0];
        }
    }
    const auto rowIndex = static_cast<unsigned>(sourceY >> agg::image_subpixel_shift) & rowMask;
    const auto* row = bitmap.row_ptr(rowIndex);
    if (packOpaque && packTiledRgbRectangleSpan<Blender>(dest, covers, len, row, offsets, packedProfile))
        return true;
    for (unsigned i = 0; i < len; ++i) {
        const auto* p = row + offsets[i];
        Blender::copy_or_blend_pix(dest + 4 * i, p[0], p[1], p[2], 255, covers[i]);
    }
    return true;
}

}
}
