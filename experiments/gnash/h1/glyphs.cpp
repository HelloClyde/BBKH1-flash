/* H1 bitmap-backed device font for Gnash. GPL-3.0-or-later. */
#include "FreetypeGlyphsProvider.h"
#include "swf/ShapeRecord.h"
#include "h1_bitmap_font_index.h"
#include "device_glyph.h"

#include <algorithm>
#include <cstdio>
#include <iterator>

namespace gnash {
namespace {

constexpr int em = 1024;
constexpr int unit = h1::DeviceGlyphBitmap::unit;
constexpr int baseline = h1::DeviceGlyphBitmap::baseline;
FILE* font;
unsigned users;

bool openFont()
{
    font = std::fopen("/应用/数据/FLASH/FONT.BIN", "rb");
    if (!font) return false;
    std::uint32_t header[4];
    if (std::fread(header, 1, sizeof header, font) == sizeof header &&
        header[0] == 0x31464c46u && header[1] == H1_FONT_COUNT) return true;
    std::fclose(font);
    font = nullptr;
    return false;
}

}

std::unique_ptr<FreetypeGlyphsProvider>
FreetypeGlyphsProvider::createFace(const std::string& name, bool bold, bool italic)
{
    if (!font && !openFont()) return {};
    return std::unique_ptr<FreetypeGlyphsProvider>(new FreetypeGlyphsProvider(name, bold, italic));
}

FreetypeGlyphsProvider::FreetypeGlyphsProvider(const std::string&, bool, bool) { ++users; }

FreetypeGlyphsProvider::~FreetypeGlyphsProvider()
{
    if (--users) return;
    std::fclose(font);
    font = nullptr;
}

unsigned short FreetypeGlyphsProvider::unitsPerEM() const { return em; }
float FreetypeGlyphsProvider::ascent() const { return baseline * unit; }
float FreetypeGlyphsProvider::descent() const { return (16 - baseline) * unit; }

std::unique_ptr<SWF::ShapeRecord>
FreetypeGlyphsProvider::getGlyph(std::uint16_t code, float& advance)
{
    const auto end = std::end(h1_font_cp);
    const auto match = std::lower_bound(std::begin(h1_font_cp), end, code);
    if (match == end || *match != code) return {};
    const auto index = match - std::begin(h1_font_cp);
    const int width = h1_font_width[index];
    if (width < 0 || width > h1::DeviceGlyphBitmap::side) return {};
    auto bitmap = std::make_shared<h1::DeviceGlyphBitmap>();
    auto& rows = bitmap->rows;
    if (std::fseek(font, 16 + index * sizeof rows, SEEK_SET) ||
        std::fread(rows.data(), 1, sizeof rows, font) != sizeof rows) return {};
    bitmap->width = width;

    advance = width * unit;
    auto glyph = std::make_unique<SWF::ShapeRecord>();
    SWF::Subshape shape;
    shape.addFillStyle(SolidFill(rgba()));
    for (int row = 0; row < 16; ++row) {
        const int y = (row - baseline) * unit;
        int column = 0;
        while (column < width) {
            if (!(rows[row] & (0x8000u >> column))) {
                ++column;
                continue;
            }
            const int left = column * unit;
            do { ++column; } while (column < width && (rows[row] & (0x8000u >> column)));
            const int right = column * unit;
            Path path(left, y, 1, 0, 0);
            path.drawLineTo(left, y + unit);
            path.drawLineTo(right, y + unit);
            path.drawLineTo(right, y);
            path.close();
            shape.addPath(path);
        }
    }
    glyph->setBounds(SWFRect(0, -baseline * unit, width * unit, (16 - baseline) * unit));
    glyph->addSubshape(shape);
    glyph->setDeviceGlyph(std::move(bitmap));
    return glyph;
}

}
