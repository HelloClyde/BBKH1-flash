#pragma once

#include "agg_rasterizer_scanline_aa.h"
#include <algorithm>
#include <array>
#include <cstdint>
#include <vector>

namespace gnash {
namespace h1 {

// Optional thin-stroke renderer. It uses fixed-point curve subdivision and
// overlapping square-ended segments, then lets AGG compute union coverage.
class FastStroke {
public:
    enum class Outcome { fallback, built, reused };
    static constexpr unsigned shortEdgeLimit = 192;

    template<class Path>
    Outcome add(agg::rasterizer_scanline_aa<>& raster, const Path& path, int radius,
                bool useProjectionLookup = false)
    {
        if (path.m_edges.size() > maxEdges || !inRange(path.ap.x, path.ap.y)) return Outcome::fallback;
        const bool longPath = path.m_edges.size() > shortEdgeLimit;
        const Point origin = toSubpixels(path.ap.x, path.ap.y);
        std::uint32_t hash = hashWord(2166136261u, radius);
        unsigned count = 0;
        for (const auto& edge : path.m_edges) {
            if (!inRange(edge.ap.x, edge.ap.y) || !inRange(edge.cp.x, edge.cp.y)) return Outcome::fallback;
            const Point end = toSubpixels(edge.ap.x, edge.ap.y) - origin;
            const Point control = toSubpixels(edge.cp.x, edge.cp.y) - origin;
            input_[count++] = {control, end};
            for (const int word : {control.x, control.y, end.x, end.y}) hash = hashWord(hash, word);
        }
        const auto slot = hash ^ (hash >> 16);
        auto& entry = longPath ? longEntries_[slot % longEntries_.size()]
                               : entries_[slot % entries_.size()];
        if (entry.valid && entry.hash == hash && entry.radius == radius && entry.edges.size() == count &&
                std::equal(entry.edges.begin(), entry.edges.end(), input_.begin())) {
            feed(raster, entry.quads, origin);
            return Outcome::reused;
        }

        entry.valid = false;
        entry.quads.clear();
        const unsigned quadLimit = longPath ? maxLongQuads : maxQuads;
        Point start{};
        for (unsigned i = 0; i < count; ++i) {
            const auto& edge = input_[i];
            if (!flatten(entry.quads, start, edge.control, edge.end, radius, quadLimit,
                         0, useProjectionLookup))
                return Outcome::fallback;
            start = edge.end;
        }
        if (entry.quads.empty()) return Outcome::fallback;
        entry.hash = hash;
        entry.radius = radius;
        entry.edges.assign(input_.begin(), input_.begin() + count);
        entry.valid = true;
        feed(raster, entry.quads, origin);
        return Outcome::built;
    }

private:
    struct Point {
        int x, y;
        Point operator+(Point p) const { return {x + p.x, y + p.y}; }
        Point operator-(Point p) const { return {x - p.x, y - p.y}; }
        bool operator==(Point p) const { return x == p.x && y == p.y; }
    };
    struct Edge {
        Point control, end;
        bool operator==(const Edge& e) const { return control == e.control && end == e.end; }
    };
    using Quad = std::array<Point, 4>;
    struct Entry {
        std::vector<Edge> edges;
        std::vector<Quad> quads;
        std::uint32_t hash = 0;
        int radius = 0;
        bool valid = false;
    };

    static constexpr unsigned maxEdges = 384;
    static constexpr unsigned maxQuads = 256;
    static constexpr unsigned maxLongQuads = 512;

    static bool inRange(int x, int y)
    {
        constexpr int limit = 655360;
        return x >= -limit && x <= limit && y >= -limit && y <= limit;
    }
    static int rounded(int value, int divisor)
    {
        return (value + (value < 0 ? -divisor / 2 : divisor / 2)) / divisor;
    }
    static Point toSubpixels(int x, int y)
    {
        return {rounded(x * 4, 5) + 8, rounded(y * 4, 5) + 8};
    }
    static Point midpoint(Point a, Point b) { return {(a.x + b.x) / 2, (a.y + b.y) / 2}; }
    static int magnitude(int value) { return value < 0 ? -value : value; }

    static constexpr unsigned projectionLookupLimit = 2048;
    static constexpr unsigned projectionRadiusLimit = 24;
    struct ProjectionReciprocals {
        std::uint16_t values[projectionLookupLimit - 1];

        constexpr ProjectionReciprocals() : values{}
        {
            for (unsigned length = 2; length <= projectionLookupLimit; ++length) {
                values[length - 2] = static_cast<std::uint16_t>(65536u / length);
            }
        }
    };

    static int projectionDivide(unsigned numerator, unsigned length, unsigned reciprocal)
    {
        // The numerator is below 2^16. The truncated reciprocal can
        // underestimate the result by at most one.
        const unsigned estimate = (numerator * reciprocal) >> 16;
        return static_cast<int>(estimate + (numerator - estimate * length >= length));
    }

    static Point project(Point delta, int x, int y, int length, int radius, bool useLookup)
    {
        if (!useLookup || length > static_cast<int>(projectionLookupLimit) ||
                static_cast<unsigned>(radius) > projectionRadiusLimit) {
            return {rounded(delta.x * radius, length), rounded(delta.y * radius, length)};
        }
        if (length == 1) return {delta.x * radius, delta.y * radius};
        static constexpr ProjectionReciprocals reciprocals;
        const unsigned reciprocal = reciprocals.values[length - 2];
        const int roundedX = projectionDivide(x * radius + length / 2, length, reciprocal);
        const int roundedY = projectionDivide(y * radius + length / 2, length, reciprocal);
        return {delta.x < 0 ? -roundedX : roundedX, delta.y < 0 ? -roundedY : roundedY};
    }

    static bool flatten(std::vector<Quad>& quads, Point a, Point c, Point b,
                        int radius, unsigned limit, unsigned depth, bool useProjectionLookup)
    {
        const Point deviation = c + c - a - b;
        if (depth == 6 || c == b || std::max(magnitude(deviation.x), magnitude(deviation.y)) <= 16) {
            if (a == b) return true;
            if (quads.size() == limit) return false;
            const Point d = b - a;
            const int x = magnitude(d.x), y = magnitude(d.y);
            const int length = std::max(x, y) + 3 * std::min(x, y) / 8;
            const Point along = project(d, x, y, length, radius, useProjectionLookup);
            const Point normal{-along.y, along.x};
            quads.push_back({{a - along + normal, a - along - normal,
                              b + along - normal, b + along + normal}});
            return true;
        }
        const Point left = midpoint(a, c), right = midpoint(c, b);
        const Point center = midpoint(left, right);
        return flatten(quads, a, left, center, radius, limit, depth + 1, useProjectionLookup) &&
               flatten(quads, center, right, b, radius, limit, depth + 1, useProjectionLookup);
    }

    static void feed(agg::rasterizer_scanline_aa<>& raster, const std::vector<Quad>& quads, Point origin)
    {
        constexpr int step = agg::poly_subpixel_scale / 16;
        for (const auto& q : quads) {
            const Point a = q[0] + origin;
            raster.move_to(a.x * step, a.y * step);
            for (unsigned i = 1; i < q.size(); ++i) {
                const Point p = q[i] + origin;
                raster.line_to(p.x * step, p.y * step);
            }
            raster.close_polygon();
        }
    }

    static std::uint32_t hashWord(std::uint32_t hash, int value)
    {
        return (hash ^ static_cast<std::uint32_t>(value)) * 16777619u;
    }

    std::array<Edge, maxEdges> input_{};
    std::array<Entry, 48> entries_{};
    // Morphing outlines should not evict the small outlines of moving sprites.
    std::array<Entry, 4> longEntries_{};
};

}
}
