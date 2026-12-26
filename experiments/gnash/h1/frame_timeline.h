#pragma once

#include <algorithm>
#include <cstdint>
#include <limits>

namespace gnash {
namespace h1 {

// SWF stores its frame rate as frames per second in unsigned 8.8 form.
class FrameTimeline {
public:
    void reset(std::uint32_t now, std::uint32_t rate)
    {
        rate_ = rate ? rate : defaultRate;
        minimumSpacing_ = (frame / 2 + rate_ - 1) / rate_;
        resync(now);
    }

    void resync(std::uint32_t now)
    {
        last_ = now;
        lastAdvancement_ = now;
        phase_ = 0;
    }

    bool take(std::uint32_t now, bool limitSpacing = false,
              volatile std::uint32_t* discarded = nullptr)
    {
        phase_ = accumulated(now);
        last_ = now;
        if (phase_ < frame || (limitSpacing && spacingRemaining(now))) return false;
        phase_ -= frame;
        lastAdvancement_ = now;
        // Preserve a partial frame of phase for ordinary scheduling jitter.
        // A full overdue frame stretches playback and starts a fresh deadline.
        if (phase_ >= frame) {
            if (discarded) *discarded += static_cast<std::uint32_t>(phase_ / frame);
            phase_ = 0;
        }
        return true;
    }

    int remaining(std::uint32_t now, bool limitSpacing = false) const
    {
        const auto phase = accumulated(now);
        const auto spacing = limitSpacing ? spacingRemaining(now) : 0u;
        if (phase >= frame) {
            if (spacing) return static_cast<int>(spacing);
            const auto overdue = (phase - frame) / rate_;
            return -static_cast<int>(std::min<std::uint64_t>(
                overdue, std::numeric_limits<int>::max()));
        }
        const auto deadline = static_cast<std::uint32_t>((frame - phase + rate_ - 1) / rate_);
        return static_cast<int>(std::max(deadline, spacing));
    }

private:
    std::uint32_t spacingRemaining(std::uint32_t now) const
    {
        const std::uint32_t sinceAdvancement = now - lastAdvancement_;
        return sinceAdvancement < minimumSpacing_ ? minimumSpacing_ - sinceAdvancement : 0;
    }

    std::uint64_t accumulated(std::uint32_t now) const
    {
        const std::uint32_t elapsed = now - last_;
        return phase_ + static_cast<std::uint64_t>(elapsed) * rate_;
    }

    static constexpr std::uint32_t frame = 1000u * 256;
    static constexpr std::uint32_t defaultRate = 12u * 256;
    std::uint64_t phase_ = 0;
    std::uint32_t last_ = 0;
    std::uint32_t lastAdvancement_ = 0;
    std::uint32_t rate_ = defaultRate;
    std::uint32_t minimumSpacing_ = (frame / 2 + defaultRate - 1) / defaultRate;
};

}
}
