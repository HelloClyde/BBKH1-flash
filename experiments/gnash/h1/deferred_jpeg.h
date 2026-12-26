#pragma once

#include "buffered_swf_stream.h"
#include <cstdint>

extern "C" {
extern bool gnash_defer_jpeg2;
// Images deferred, bytes deferred in total, and images decoded on use.
extern volatile std::uint32_t gnash_deferred_jpeg2[3];
extern volatile std::uint32_t gnash_deferred_jpeg3[3];
}
