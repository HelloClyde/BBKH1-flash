#pragma once

namespace gnash {
namespace h1 {

// The firmware can report a spurious release when several keys are held.
// Use the queue only to recover complete taps missed by native level polling.
class KeyboardTap {
public:
    void observe(bool down)
    {
        if (!down && queuedDown_) queuedTap_ = true;
        queuedDown_ = down;
    }

    bool sample(bool nativeDown, bool wasDelivered)
    {
        if (nativeDown) latch_ = false;
        else if (queuedTap_ && !wasDelivered) latch_ = true;
        queuedDown_ = queuedTap_ = false;
        return nativeDown || latch_;
    }

    void capture() { latch_ = true; }
    void advanced() { latch_ = false; }

private:
    bool queuedDown_ = false;
    bool queuedTap_ = false;
    bool latch_ = false;
};

}
}
