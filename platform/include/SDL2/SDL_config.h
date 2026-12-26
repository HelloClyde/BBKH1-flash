/* FLASH H1 API compilation configuration, GPL-3.0-or-later.
 * This declares the target C headers and types only. SDL platform drivers,
 * threading, audio and video still require implementations before linking.
 */
#ifndef SDL_config_h_
#define SDL_config_h_
#include "SDL_platform.h"
#define SIZEOF_VOIDP 4
#define HAVE_GCC_ATOMICS 1
#define HAVE_LIBC 1
#define STDC_HEADERS 1
#define HAVE_STDINT_H 1
#define HAVE_INTTYPES_H 1
#define HAVE_SYS_TYPES_H 1
#define HAVE_STDIO_H 1
#define HAVE_STRING_H 1
#define HAVE_STRINGS_H 1
#define HAVE_WCHAR_H 1
#define HAVE_CTYPE_H 1
#define HAVE_MATH_H 1
#define HAVE_FLOAT_H 1
#define HAVE_ALLOCA 1
#define HAVE_ALLOCA_H 1
#endif
