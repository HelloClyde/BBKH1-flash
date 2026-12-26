#pragma once

#include "IOChannel.h"
#include <algorithm>
#include <cstring>
#include <utility>
#include <vector>

namespace gnash {
namespace h1 {

constexpr unsigned bufferedTagHeaderSize = 6;

inline void writeBufferedTagHeader(unsigned char* data, unsigned tag, unsigned length)
{
    const unsigned header = (tag << 6) | 63;
    data[0] = header & 255;
    data[1] = header >> 8;
    for (unsigned i = 0; i < 4; ++i) data[2 + i] = (length >> (8 * i)) & 255;
}

class BufferedSwfStream final : public IOChannel {
public:
    explicit BufferedSwfStream(std::vector<unsigned char> bytes)
        : bytes_(std::move(bytes)) {}

    std::streamsize read(void* dest, std::streamsize count) override
    {
        if (count <= 0) return 0;
        const auto length = std::min(bytes_.size() - position_, static_cast<std::size_t>(count));
        if (length) std::memcpy(dest, bytes_.data() + position_, length);
        position_ += length;
        return length;
    }

    std::streampos tell() const override { return position_; }

    bool seek(std::streampos position) override
    {
        const auto offset = static_cast<std::streamoff>(position);
        if (offset < 0 || static_cast<std::size_t>(offset) > bytes_.size()) return false;
        position_ = static_cast<std::size_t>(offset);
        return true;
    }

    void go_to_end() override { position_ = bytes_.size(); }
    bool eof() const override { return position_ == bytes_.size(); }
    bool bad() const override { return false; }
    std::size_t size() const override { return bytes_.size(); }

private:
    const std::vector<unsigned char> bytes_;
    std::size_t position_ = 0;
};

} // namespace h1
} // namespace gnash
