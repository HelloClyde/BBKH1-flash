#pragma once

#include <cstdint>
#include <memory>
#include <vector>

struct jpeg_decompress_struct;

namespace gnash {
namespace h1 {

class JpegPlaneReader {
public:
    static std::unique_ptr<JpegPlaneReader> prepare(jpeg_decompress_struct& jpeg);
    bool read(jpeg_decompress_struct& jpeg, unsigned char* dest);
    bool finished() const { return readRows_ == height_; }

private:
    JpegPlaneReader(unsigned width, unsigned height, unsigned rows);
    bool nextGroup(jpeg_decompress_struct& jpeg);

    unsigned width_, height_, stride_, groupRows_, readRows_ = 0;
    unsigned nextRow_ = 0, available_ = 0;
    bool converted_ = false;
    std::vector<unsigned char> planes_;
    std::vector<std::uint32_t> pixels_;
};

}
}

extern "C" {
extern unsigned gnash_jpeg_mode;
// Images, planar images, accelerated groups, scalar groups, pixels,
// accelerator ticks, completed JPEG decode ticks, and recoveries.
extern volatile std::uint32_t gnash_jpeg_profile[8];
}
