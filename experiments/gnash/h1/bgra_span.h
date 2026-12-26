#pragma once

#include <cstdint>

extern "C" {
extern unsigned gnash_bgra_span_mode;
extern volatile std::uint32_t gnash_bgra_span_profile[4];
extern volatile std::uint32_t gnash_varying_coverage_mode;
extern volatile std::uint32_t gnash_varying_coverage_profile[7];
void flash_bgra_span_mxu(std::uint32_t* dst, unsigned count, std::uint32_t source,
                         std::uint32_t inverse);
void flash_bgra_coverage_mxu(std::uint32_t* dst, unsigned count, std::uint32_t source,
                             const std::uint8_t* covers);
}

namespace gnash {
namespace h1 {

inline bool tryBlendVaryingBgraSpan(std::uint32_t* dst, unsigned count, std::uint32_t source,
                                   const std::uint8_t* covers)
{
    const auto mode = gnash_varying_coverage_mode;
    if (!mode) return false;
    ++gnash_varying_coverage_profile[0];
    gnash_varying_coverage_profile[1] += count;
    if (count < 16 || count > 64) return false;
    ++gnash_varying_coverage_profile[2];
    struct __attribute__((packed, may_alias)) CoverWord { std::uint32_t bits; };
    for (unsigned i = 0; i + 4 <= count; i += 4) {
        if (reinterpret_cast<const CoverWord*>(covers + i)->bits == 0xffffffffu) return false;
    }
    ++gnash_varying_coverage_profile[3];
    gnash_varying_coverage_profile[4] += count;
    if (mode == 1) return false;
    flash_bgra_coverage_mxu(dst, count, source, covers);
    ++gnash_varying_coverage_profile[5];
    gnash_varying_coverage_profile[6] += count;
    return true;
}

// Source is opaque BGR. Add both weighted terms before shifting to preserve
// AGG rounding at antialiased edges. Each 16-bit lane is at most 255 * 256.
inline std::uint32_t blendOpaqueBgraPixel(std::uint32_t old, std::uint32_t source,
                                         unsigned cover)
{
    constexpr std::uint32_t lanes = 0x00ff00ffu;
    constexpr std::uint32_t alpha = 0xff000000u;
    old ^= alpha;
    const unsigned inverse = 255u - cover;
    const unsigned factor = cover + 1u;
    const std::uint32_t even = ((old & lanes) * inverse + (source & lanes) * factor) >> 8;
    const std::uint32_t odd = ((old >> 8) & lanes) * inverse + ((source >> 8) & lanes) * factor;
    return ((even & lanes) | (odd & (lanes << 8))) ^ alpha;
}

// Premultiplied BGR and 100% span coverage. Invert destination alpha to
// give it the same multiply-and-shift equation as the other channels.
inline void blendBgraPacked(std::uint32_t* dst, unsigned count, std::uint32_t source,
                            unsigned inverse)
{
    constexpr std::uint32_t lanes = 0x00ff00ffu;
    constexpr std::uint32_t alpha = 0xff000000u;
    for (unsigned i = 0; i < count; ++i) {
        const std::uint32_t pixel = dst[i] ^ alpha;
        const std::uint32_t even = ((pixel & lanes) * inverse >> 8) & lanes;
        const std::uint32_t odd = (((pixel >> 8) & lanes) * inverse) & (lanes << 8);
        dst[i] = ((even | odd) + source) ^ alpha;
    }
}

inline bool blendFullBgraSpan(std::uint32_t* dst, unsigned count, unsigned b, unsigned g,
                              unsigned r, unsigned alpha)
{
    ++gnash_bgra_span_profile[0];
    gnash_bgra_span_profile[1] += count;
    if (!gnash_bgra_span_mode) return false;

    const std::uint32_t source = b | (g << 8) | (r << 16);
    const unsigned inverse = 255u - alpha;
    if (gnash_bgra_span_mode == 2 && count >= 32) {
        const std::uint32_t inverseLanes = inverse * 0x01010101u;
        do {
            const unsigned chunk = count > 128 ? 128 : count;
            flash_bgra_span_mxu(dst, chunk, source, inverseLanes);
            ++gnash_bgra_span_profile[2];
            gnash_bgra_span_profile[3] += chunk;
            dst += chunk;
            count -= chunk;
        } while (count >= 32);
    }
    blendBgraPacked(dst, count, source, inverse);
    return true;
}

}
}
