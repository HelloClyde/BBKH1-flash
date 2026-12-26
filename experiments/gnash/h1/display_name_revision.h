#pragma once

#include <cstdint>
#include <limits>

namespace gnash {
namespace h1 {

class DisplayNameRevision {
public:
    DisplayNameRevision() = default;
    DisplayNameRevision(const DisplayNameRevision&) {}
    DisplayNameRevision& operator=(const DisplayNameRevision&)
    {
        invalidate();
        return *this;
    }

    void invalidate() const
    {
        if (_value != suspended) _value = 0;
    }

    std::uint32_t get(std::uint32_t& last) const
    {
        if (_value == suspended) return 0;
        if (!_value && last < suspended - 1) _value = ++last;
        return _value;
    }

private:
    friend class DisplayNameMutation;
    static constexpr auto suspended = std::numeric_limits<std::uint32_t>::max();
    mutable std::uint32_t _value = 0;
};

// Lookups performed by callbacks during a mutation use the actual list.
class DisplayNameMutation {
public:
    explicit DisplayNameMutation(DisplayNameRevision& revision)
        : _revision(revision), _nested(revision._value == DisplayNameRevision::suspended)
    {
        _revision._value = DisplayNameRevision::suspended;
    }

    ~DisplayNameMutation()
    {
        if (!_nested) _revision._value = 0;
    }

    DisplayNameMutation(const DisplayNameMutation&) = delete;
    DisplayNameMutation& operator=(const DisplayNameMutation&) = delete;

private:
    DisplayNameRevision& _revision;
    const bool _nested;
};

}
}
