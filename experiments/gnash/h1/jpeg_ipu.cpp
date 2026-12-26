#include "jpeg_ipu.h"

#include "ipu_yuv444.h"
#include "raster_profile.h"
#include <algorithm>
#include <cstdio>
#include <new>

extern "C" {
#include <jpeglib.h>

unsigned gnash_jpeg_mode = 0;
volatile std::uint32_t gnash_jpeg_profile[8] = {};
volatile std::uint32_t gnash_jpeg_grouped_rgb24_pixels = 0;
}

namespace gnash {
namespace h1 {
namespace {

constexpr unsigned maxWidth = 512;
constexpr unsigned maxGroupRows = 16;
constexpr unsigned tileRows = 32;
bool acceleratorFailed = false;

template<class T>
T* aligned(T* buffer)
{
    return reinterpret_cast<T*>((reinterpret_cast<std::uintptr_t>(buffer) + 31) & ~std::uintptr_t(31));
}

unsigned byte(int value)
{
    return static_cast<unsigned>(std::max(0, std::min(value, 255)));
}

bool useIpu()
{
    return gnash_jpeg_mode == 1 || gnash_jpeg_mode == 3;
}

void storeRgbPixel(unsigned char* dest, std::uint32_t color)
{
    dest[0] = color >> 16;
    dest[1] = color >> 8;
    dest[2] = color;
}

inline __attribute__((always_inline)) std::uint32_t rgbInLowBytes(std::uint32_t bgrx)
{
    return (bgrx & 0x0000ff00u) | ((bgrx & 0x000000ffu) << 16) |
           ((bgrx >> 16) & 0x000000ffu);
}

void packIpuRgb24(unsigned char* dest, const std::uint32_t* src, unsigned width)
{
    while (width && (reinterpret_cast<std::uintptr_t>(dest) & 3u)) {
        storeRgbPixel(dest, *src++);
        dest += 3;
        --width;
    }

    // The H1 is little-endian. Four 32-bit IPU pixels form three aligned
    // output words, with the unused byte of each source pixel discarded.
    gnash_jpeg_grouped_rgb24_pixels += width & ~3u;
    while (width >= 4) {
        const auto a = rgbInLowBytes(src[0]);
        const auto b = rgbInLowBytes(src[1]);
        const auto c = rgbInLowBytes(src[2]);
        const auto d = rgbInLowBytes(src[3]);
        const std::uint32_t words[] = {a | (b << 24), (b >> 8) | (c << 16), (c >> 16) | (d << 8)};
        __builtin_memcpy(__builtin_assume_aligned(dest, 4), words, sizeof(words));
        dest += 12;
        src += 4;
        width -= 4;
    }
    for (unsigned x = 0; x < width; ++x, dest += 3) {
        storeRgbPixel(dest, src[x]);
    }
}

bool convert(const unsigned char* planes, std::uint32_t* output, unsigned stride, unsigned rows)
{
    if (!useIpu() || acceleratorFailed || !h1_ipu_idle()) return false;
    auto* regs = h1_ipu_registers();
    std::uint32_t saved[H1_IPU_REGISTER_COUNT];
    for (unsigned i = 0; i < H1_IPU_REGISTER_COUNT; ++i) saved[i] = regs[i];

    const unsigned pixels = stride * rows;
    const unsigned planePitch = stride * tileRows;
    const auto started = rasterTicks();
    h1_ipu_start444(planes, planes + planePitch, planes + planePitch * 2, output, stride, rows);
    unsigned polls = 0;
    while (!(regs[1] & 1u) && ++polls < 250000 &&
           ((polls & 31u) || rasterTicks() - started < 512u)) {}
    const bool completed = (regs[1] & 1u) != 0;
    if (completed) {
        regs[0] = 0;
        h1_ipu_cache(output, pixels * 4, 1);
    } else {
        h1_ipu_reset_transfer();
        acceleratorFailed = true;
        ++gnash_jpeg_profile[7];
    }
    h1_ipu_restore(saved);
    gnash_jpeg_profile[5] += rasterTicks() - started;
    return completed;
}

}

JpegPlaneReader::JpegPlaneReader(unsigned width, unsigned height, unsigned rows)
    : width_(width), height_(height), stride_((width + 31) & ~31u), groupRows_(rows),
      planes_(stride_ * tileRows * 3 + 31), pixels_(stride_ * tileRows + 7)
{
}

std::unique_ptr<JpegPlaneReader> JpegPlaneReader::prepare(jpeg_decompress_struct& jpeg)
{
    jpeg.raw_data_out = FALSE;
    if (!gnash_jpeg_mode || (useIpu() && (acceleratorFailed || !h1_ipu_idle())) ||
        jpeg.jpeg_color_space != JCS_YCbCr || jpeg.out_color_space != JCS_RGB ||
        jpeg.num_components != 3 || jpeg.CCIR601_sampling || jpeg.quantize_colors || jpeg.color_transform ||
        !jpeg.do_fancy_upsampling || jpeg.image_width < 64 || jpeg.image_width > maxWidth ||
        jpeg.image_height < 32 || jpeg.image_width * jpeg.image_height < 8192) return {};

    // FLASH's private jdmaster keeps chroma IDCT scaling for RGB requests.
    jpeg.raw_data_out = TRUE;
    jpeg_calc_output_dimensions(&jpeg);
    const auto width = jpeg.output_width;
    const auto height = jpeg.output_height;
    const unsigned rows = jpeg.max_v_samp_factor * jpeg.min_DCT_v_scaled_size;
    const unsigned stride = (width + 31) & ~31u;
    if (width != jpeg.image_width || height != jpeg.image_height || !rows ||
        rows > maxGroupRows || tileRows % rows) {
        jpeg.raw_data_out = FALSE;
        return {};
    }
    for (unsigned i = 0; i < 3; ++i) {
        const auto& plane = jpeg.comp_info[i];
        if (plane.downsampled_width != width || plane.downsampled_height != height ||
            plane.v_samp_factor * plane.DCT_v_scaled_size != static_cast<int>(rows) ||
            plane.width_in_blocks * plane.DCT_h_scaled_size > stride) {
            jpeg.raw_data_out = FALSE;
            return {};
        }
    }
    try {
        return std::unique_ptr<JpegPlaneReader>(new JpegPlaneReader(width, height, rows));
    } catch (const std::bad_alloc&) {
        jpeg.raw_data_out = FALSE;
        return {};
    }
}

bool JpegPlaneReader::nextGroup(jpeg_decompress_struct& jpeg)
{
    auto* planes = aligned(planes_.data());
    JSAMPROW rowPointers[3][maxGroupRows];
    JSAMPARRAY groups[] = {rowPointers[0], rowPointers[1], rowPointers[2]};
    unsigned decoded = 0;
    do {
        for (unsigned component = 0; component < 3; ++component)
            for (unsigned y = 0; y < groupRows_; ++y)
                rowPointers[component][y] = planes + (component * tileRows + decoded + y) * stride_;
        if (jpeg_read_raw_data(&jpeg, groups, groupRows_) != groupRows_) return false;
        decoded += groupRows_;
    } while (decoded < tileRows && readRows_ + decoded < height_);
    available_ = std::min(decoded, height_ - readRows_);
    nextRow_ = 0;
    converted_ = convert(planes, aligned(pixels_.data()), stride_, decoded);
    ++gnash_jpeg_profile[converted_ ? 2 : 3];
    gnash_jpeg_profile[4] += available_ * width_;
    return true;
}

bool JpegPlaneReader::read(jpeg_decompress_struct& jpeg, unsigned char* dest)
{
    if (finished() || (nextRow_ == available_ && !nextGroup(jpeg))) return false;
    const unsigned row = nextRow_++ * stride_;
    ++readRows_;
    if (converted_) {
        const auto* src = aligned(pixels_.data()) + row;
        if (gnash_jpeg_mode == 3) {
            packIpuRgb24(dest, src, width_);
        } else {
            for (unsigned x = 0; x < width_; ++x, dest += 3) {
                storeRgbPixel(dest, src[x]);
            }
        }
    } else {
        const auto* y = aligned(planes_.data()) + row;
        const auto* cb = y + stride_ * tileRows;
        const auto* cr = cb + stride_ * tileRows;
        for (unsigned x = 0; x < width_; ++x) {
            const int u = cb[x] - 128, v = cr[x] - 128;
            *dest++ = byte(y[x] + ((91881 * v + 32768) >> 16));
            *dest++ = byte(y[x] + ((-22553 * u - 46802 * v + 32768) >> 16));
            *dest++ = byte(y[x] + ((116130 * u + 32768) >> 16));
        }
    }
    return true;
}

}
}
