#pragma once

#include <array>
#include <cstdint>
#include <memory>
#include <vector>

namespace gnash {
namespace h1 {

// One presence bit and one initialization bit per SWF character.
// Keep the first 256 IDs in the movie and allocate other pages as needed.
class CharacterStates {
public:
    enum class State : std::uint32_t { unknown = 0, known = 1, initialized = 3 };

    bool add(std::uint16_t id)
    {
        auto& word = ensurePage(id)[wordIndex(id)];
        const std::uint32_t bit = 1u << shift(id);
        const bool inserted = !(word & bit);
        word |= bit;
        return inserted;
    }

    bool contains(std::uint16_t id) const
    {
        const auto* page = findPage(id);
        return page && ((*page)[wordIndex(id)] & (1u << shift(id)));
    }

    State initialize(std::uint16_t id)
    {
        auto* page = findPage(id);
        if (!page) return State::unknown;
        auto& word = (*page)[wordIndex(id)];
        const auto offset = shift(id);
        const auto state = static_cast<State>((word >> offset) & 3u);
        if (state == State::known) word |= 2u << offset;
        return state;
    }

private:
    using Page = std::array<std::uint32_t, 16>;

    static unsigned wordIndex(std::uint16_t id) { return (id & 255u) >> 4; }
    static unsigned shift(std::uint16_t id) { return (id & 15u) * 2; }

    Page* findPage(std::uint16_t id)
    {
        const unsigned page = id >> 8;
        if (!page) return &first_;
        return page <= later_.size() ? later_[page - 1].get() : nullptr;
    }

    const Page* findPage(std::uint16_t id) const
    {
        const unsigned page = id >> 8;
        if (!page) return &first_;
        return page <= later_.size() ? later_[page - 1].get() : nullptr;
    }

    Page& ensurePage(std::uint16_t id)
    {
        const unsigned page = id >> 8;
        if (!page) return first_;
        if (page > later_.size()) later_.resize(page);
        auto& entry = later_[page - 1];
        if (!entry) entry.reset(new Page{});
        return *entry;
    }

    Page first_{};
    std::vector<std::unique_ptr<Page>> later_;
};

} // namespace h1
} // namespace gnash
