#pragma once

#include <stdint.h>

// JZ4740 IPU, memory-to-memory full-range CSC. Only call with aligned,
// independently owned buffers. Clock and interrupt configuration stay intact.
#define H1_IPU_BASE 0xb3080000u
#define H1_IPU_CLOCK 0xb0000020u
#define H1_IPU_REGISTER_COUNT 58u

static inline volatile uint32_t* h1_ipu_registers(void)
{
    return (volatile uint32_t*)H1_IPU_BASE;
}

static inline int h1_ipu_idle(void)
{
    if (*(const volatile uint32_t*)H1_IPU_CLOCK & (1u << 13)) return 0;
    volatile uint32_t* ipu = h1_ipu_registers();
    return !(ipu[0] & 1u) && ipu[1] == 0;
}

static inline void h1_ipu_cache(const void* address, unsigned bytes, int invalidate)
{
    uintptr_t first = (uintptr_t)address & ~(uintptr_t)31;
    const uintptr_t end = ((uintptr_t)address + bytes + 31u) & ~(uintptr_t)31;
    for (; first < end; first += 32) {
        if (invalidate) __asm__ volatile("cache 0x11,0(%0)" :: "r"(first) : "memory");
        else __asm__ volatile("cache 0x15,0(%0)" :: "r"(first) : "memory");
    }
    __asm__ volatile("sync" ::: "memory");
}

static inline void h1_ipu_start444(const uint8_t* y, const uint8_t* cb, const uint8_t* cr,
                                   uint32_t* output, unsigned width, unsigned height)
{
    volatile uint32_t* ipu = h1_ipu_registers();
    const unsigned bytes = width * height;
    h1_ipu_cache(y, bytes, 0);
    h1_ipu_cache(cb, bytes, 0);
    h1_ipu_cache(cr, bytes, 0);
    h1_ipu_cache(output, bytes * 4u, 0);
    ipu[0] = 0;
    ipu[1] = 0;
    ipu[2] = 0x20002u;
    ipu[3] = (uintptr_t)y & 0x1fffffffu;
    ipu[4] = (uintptr_t)cb & 0x1fffffffu;
    ipu[5] = (uintptr_t)cr & 0x1fffffffu;
    ipu[6] = (width << 16) | height;
    ipu[7] = width;
    ipu[8] = (width << 16) | width;
    ipu[9] = (uintptr_t)output & 0x1fffffffu;
    ipu[10] = (width * 4u << 16) | height;
    ipu[11] = width * 4u;
    ipu[13] = 1024;
    ipu[14] = 1436;
    ipu[15] = 352;
    ipu[16] = 732;
    ipu[17] = 1816;
    __asm__ volatile("sync" ::: "memory");
    ipu[0] = 1;
}

static inline void h1_ipu_reset_transfer(void)
{
    volatile uint32_t* ipu = h1_ipu_registers();
    ipu[0] = 0;
    ipu[0] = 8;
    __asm__ volatile("sync" ::: "memory");
    for (unsigned i = 0; i < 32; ++i) (void)ipu[0];
    ipu[0] = 0;
    (void)ipu[0];
    __asm__ volatile("sync" ::: "memory");
}

static inline void h1_ipu_restore(const uint32_t* saved)
{
    volatile uint32_t* ipu = h1_ipu_registers();
    ipu[0] = 0;
    for (unsigned i = 2; i < H1_IPU_REGISTER_COUNT; ++i) ipu[i] = saved[i];
    ipu[1] = 0;
    ipu[0] = saved[0];
    __asm__ volatile("sync" ::: "memory");
}
