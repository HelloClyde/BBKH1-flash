#pragma once

#include "agg_basics.h"
#include "raster_profile.h"
#include <algorithm>
#include <array>
#include <cstddef>
#include <new>
#include <vector>

namespace gnash {
namespace h1 {

extern "C" volatile std::uint32_t gnash_associative_fill_coverage;
extern "C" volatile std::uint32_t gnash_large_fill_coverage_profile[9];

// Cache AGG's clipped spans before shading and blending. The key describes
// immutable source geometry, the exact projection, clip and winding rule.
class FillCoverageCache {
public:
    using Key = std::array<std::int32_t, 12>;

    FillCoverageCache()
    {
        for (unsigned i = 0; i < largeOrder_.size(); ++i) largeOrder_[i] = i;
    }

    template<class Raster, class Feed, class Blend>
    void draw(const Key& key, Raster& raster, Feed feed, Blend blend, unsigned largeMode = 0)
    {
        if (!key[0]) {
            feed();
            blend(raster);
            return;
        }

        auto& entry = largeMode ? selectLarge(key) : select(key);
        auto* profile = largeMode == 2 ? gnash_large_fill_coverage_profile : nullptr;
        if (entry.key == key) {
            if (!entry.overflow) {
                ++gnash_raster_profile[fill_coverage_hits];
                if (profile) ++profile[0];
                Replay<Raster> cached(entry, raster);
                blend(cached);
                return;
            }
            feed();
            blend(raster);
            return;
        }

        ++gnash_raster_profile[fill_coverage_misses];
        if (profile) {
            ++profile[1];
            rememberLargeMiss(key, profile);
        }
        entry.key = key;
        entry.bytes.clear();
        entry.overflow = false;
        const std::size_t limit = largeMode ? largeEntryLimit : 2048;
        feed();
        Capture<Raster> capture(entry, raster, limit, largeMode ? this : nullptr, profile);
        blend(capture);
        if (entry.overflow) {
            ++gnash_raster_profile[fill_coverage_overflows];
            if (profile && !capture.allocationFailed()) ++profile[2];
            entry.bytes.clear();
        }
        if (profile) profile[3] += entry.bytes.size();
    }

private:
    struct Entry {
        Key key{};
        std::vector<agg::cover_type> bytes;
        int left = 0;
        int right = 0;
        bool visible = false;
        bool overflow = false;
    };

    template<class Raster>
    class Capture {
    public:
        Capture(Entry& entry, Raster& raster, std::size_t limit, FillCoverageCache* owner,
                volatile std::uint32_t* profile)
            : entry_(entry), raster_(raster), limit_(limit), owner_(owner), profile_(profile) {}

        bool allocationFailed() const { return allocationFailed_; }

        bool rewind_scanlines()
        {
            entry_.visible = raster_.rewind_scanlines();
            if (entry_.visible) {
                entry_.left = raster_.min_x();
                entry_.right = raster_.max_x();
            }
            return entry_.visible;
        }

        int min_x() const { return raster_.min_x(); }
        int max_x() const { return raster_.max_x(); }
        int scanline_y() const { return raster_.scanline_y(); }
        int scanline_start() const { return raster_.scanline_start(); }
        unsigned scanline_length() const { return raster_.scanline_length(); }
        unsigned style(unsigned i) const { return raster_.style(i); }
        agg::cover_type* allocate_cover_buffer(unsigned len) { return raster_.allocate_cover_buffer(len); }

        unsigned sweep_styles()
        {
            const unsigned count = raster_.sweep_styles();
            word(count);
            if (count > 1) {
                word(scanline_start());
                word(scanline_length());
            }
            for (unsigned i = 0; i < count && !entry_.overflow; ++i) word(style(i));
            return count;
        }

        template<class Scanline>
        bool sweep_scanline(Scanline& line, int i)
        {
            if (!raster_.sweep_scanline(line, i)) {
                word(0);
                return false;
            }
            const auto count = line.num_spans();
            word(count);
            word(line.y());
            auto span = line.begin();
            for (unsigned n = 0; n < count && !entry_.overflow; ++n, ++span) {
                const auto* first = span->covers;
                word(span->x);
                if (span->len < 0) {
                    word(span->len);
                    append(first, first + 1);
                    continue;
                }
                const auto* last = first + span->len;
                const bool flat = span->len > 1 && std::all_of(first + 1, last,
                    [value = *first](agg::cover_type cover) { return cover == value; });
                word(flat ? -span->len : span->len);
                append(first, flat ? first + 1 : last);
            }
            return true;
        }

    private:
        void word(int value)
        {
            if (value < -32768 || value > 65535) {
                entry_.overflow = true;
                return;
            }
            const agg::cover_type code[] = {static_cast<agg::cover_type>(value),
                static_cast<agg::cover_type>(static_cast<unsigned>(value) >> 8)};
            append(code, code + 2);
        }

        void append(const agg::cover_type* first, const agg::cover_type* last)
        {
            if (entry_.overflow) return;
            const auto length = static_cast<std::size_t>(last - first);
            if (length > limit_ - entry_.bytes.size()) {
                entry_.overflow = true;
                return;
            }
            const auto required = entry_.bytes.size() + length;
            if (owner_ && required > entry_.bytes.capacity() &&
                    !owner_->growLarge(entry_, required, profile_)) {
                entry_.overflow = allocationFailed_ = true;
                return;
            }
            entry_.bytes.insert(entry_.bytes.end(), first, last);
        }

        Entry& entry_;
        Raster& raster_;
        const std::size_t limit_;
        FillCoverageCache* const owner_;
        volatile std::uint32_t* const profile_;
        bool allocationFailed_ = false;
    };

    template<class Raster>
    class Replay {
    public:
        Replay(const Entry& entry, Raster& raster) : entry_(entry), raster_(raster) {}

        bool rewind_scanlines() { cursor_ = entry_.bytes.data(); return entry_.visible; }
        int min_x() const { return entry_.left; }
        int max_x() const { return entry_.right; }
        int scanline_y() const { return word(cursor_) ? signedWord(word(cursor_ + 2)) : 0; }
        int scanline_start() const { return start_; }
        unsigned scanline_length() const { return width_; }
        unsigned style(unsigned i) const { return word(styles_ + i * 2); }
        agg::cover_type* allocate_cover_buffer(unsigned len) { return raster_.allocate_cover_buffer(len); }

        unsigned sweep_styles()
        {
            const unsigned count = read();
            if (count > 1) {
                start_ = signedWord(read());
                width_ = read();
            }
            styles_ = cursor_;
            cursor_ += count * 2;
            return count;
        }

        template<class Scanline>
        bool sweep_scanline(Scanline& line, int)
        {
            const unsigned count = read();
            if (!count) return false;
            const int y = signedWord(read());
            line.reset_spans();
            for (unsigned i = 0; i < count; ++i) {
                const int x = signedWord(read());
                const int len = signedWord(read());
                if (len < 0) {
                    line.add_span(x, -len, *cursor_++);
                } else {
                    line.add_cells(x, len, cursor_);
                    cursor_ += len;
                }
            }
            line.finalize(y);
            return true;
        }

    private:
        static unsigned word(const agg::cover_type* bytes) { return bytes[0] | (bytes[1] << 8); }
        static int signedWord(unsigned value) { return value < 0x8000 ? value : int(value) - 0x10000; }

        unsigned read()
        {
            const unsigned value = word(cursor_);
            cursor_ += 2;
            return value;
        }

        const Entry& entry_;
        Raster& raster_;
        const agg::cover_type* cursor_ = nullptr;
        const agg::cover_type* styles_ = nullptr;
        int start_ = 0;
        unsigned width_ = 0;
    };

    static constexpr unsigned capacity = 128;
    static constexpr unsigned sets = capacity / 2;

    static unsigned index(const Key& key)
    {
        std::uint32_t hash = 2166136261u;
        for (auto part : key) hash = (hash ^ static_cast<std::uint32_t>(part)) * 16777619u;
        hash ^= hash >> 16;
        hash *= 0x7feb352du;
        hash ^= hash >> 15;
        return hash % capacity;
    }

    Entry& select(const Key& key)
    {
        const unsigned preferred = index(key);
        if (!gnash_associative_fill_coverage) return entries_[preferred];

        // Both indexes share the same set. Keep the most recently used entry
        // when a third key maps to that set.
        const unsigned set = preferred % sets;
        unsigned slot = preferred;
        if (entries_[slot].key != key) {
            const unsigned alternate = preferred ^ sets;
            if (entries_[alternate].key == key ||
                    (entries_[slot].key[0] && !entries_[alternate].key[0])) {
                slot = alternate;
            } else if (entries_[slot].key[0]) {
                slot = set + (recentlyUsedUpper_[set] ? 0 : sets);
            }
        }
        recentlyUsedUpper_[set] = slot >= sets;
        return entries_[slot];
    }

    std::array<Entry, capacity> entries_{};
    std::array<bool, sets> recentlyUsedUpper_{};
    static constexpr unsigned largeSlots = 16;
    static constexpr std::size_t largeEntryLimit = 24 * 1024;
    static constexpr std::size_t largeByteBudget = 96 * 1024;
    std::array<Entry, largeSlots> largeEntries_{};
    std::array<unsigned, largeSlots> largeOrder_{};
    std::size_t largeReserved_ = 0;
    std::array<Key, 48> recentMisses_{};
    unsigned nextMiss_ = 0;

    void rememberLargeMiss(const Key& key, volatile std::uint32_t* profile)
    {
        bool sameGeometry = false;
        for (const auto& previous : recentMisses_) {
            if (previous == key) {
                ++profile[7];
                return;
            }
            if (previous.back() == key.back() &&
                    std::equal(previous.begin(), previous.begin() + 7, key.begin())) sameGeometry = true;
        }
        if (sameGeometry) ++profile[8];
        recentMisses_[nextMiss_] = key;
        nextMiss_ = (nextMiss_ + 1) % recentMisses_.size();
    }

    bool growLarge(Entry& entry, std::size_t required, volatile std::uint32_t* profile)
    {
        const auto previous = entry.bytes.capacity();
        const auto next = std::min(std::size_t{largeEntryLimit},
            std::max(required, std::max<std::size_t>(512, previous * 2)));
        for (unsigned slot : largeOrder_) {
            if (largeReserved_ + next <= largeByteBudget) break;
            auto& victim = largeEntries_[slot];
            if (&victim == &entry || !victim.bytes.capacity()) continue;
            largeReserved_ -= victim.bytes.capacity();
            victim = Entry{};
            if (profile) ++profile[5];
        }
        // Include the old vector's storage during reallocation.
        if (profile && largeReserved_ + next > profile[6]) profile[6] = largeReserved_ + next;
        try {
            entry.bytes.reserve(next);
        } catch (const std::bad_alloc&) {
            if (profile) ++profile[4];
            return false;
        }
        largeReserved_ += entry.bytes.capacity() - previous;
        return true;
    }

    Entry& selectLarge(const Key& key)
    {
        auto found = std::find_if(largeOrder_.begin(), largeOrder_.end(),
            [&](unsigned slot) { return largeEntries_[slot].key == key; });
        if (found == largeOrder_.end()) {
            found = std::find_if(largeOrder_.begin(), largeOrder_.end(),
                [&](unsigned slot) { return !largeEntries_[slot].key[0]; });
            if (found == largeOrder_.end()) found = largeOrder_.begin();
        }
        const auto slot = *found;
        std::rotate(found, found + 1, largeOrder_.end());
        return largeEntries_[slot];
    }
};

}
}
