/* Uncompressed H1 large-program lifecycle. GPL-3.0-or-later. */
#include "h1_sdk.h"
#include <stdint.h>
extern volatile uint32_t flash_core_result[64];
extern const unsigned char flash_native_return_trampoline[],flash_native_return_trampoline_end[];
volatile uint32_t flash_native_desktop[4];
void flash_native_begin(uint32_t* loader_stack){
    uint32_t root=*(volatile uint32_t*)0x80477658u;
    flash_native_desktop[0]=root;
    /* Defer repaint until the enclosing desktop callback has returned.
     * V1.41 frames: loader 120, app invoker 218, grid callback 5a8,
     * desktop callback 28. Validate each return before touching its stack.
     * Firmware instructions and on-device files remain untouched. */
    if(*(volatile uint32_t*)0x80077a84u!=0x27bdfee0u ||
       (uintptr_t)loader_stack<0x80004000u || (uintptr_t)loader_stack>0x83bff600u ||
       root<0x80004000u || root>=0x83c00000u || (root&3u))return;
    uint32_t app_caller=loader_stack[0x334/4];
    if(loader_stack[0x118/4]!=0x80077830u ||
       (app_caller!=0x800828bcu && app_caller!=0x800829c0u && app_caller!=0x80082becu && app_caller!=0x80082ed4u) ||
       loader_stack[0x8dc/4]!=0x80083cbcu || loader_stack[0x900/4]!=0x80114574u)return;
    uint32_t caller=loader_stack[0x900/4];
    unsigned bytes=(unsigned)(flash_native_return_trampoline_end-flash_native_return_trampoline);
    if(bytes>0x1c0u)return;
    h1_memcpy((void*)0x83c00020u,flash_native_return_trampoline,bytes);
    *(volatile uint32_t*)0x83c001e0u=root;
    *(volatile uint32_t*)0x83c001e4u=caller;
    *(volatile uint32_t*)0x83c001e8u=0;
    *(volatile uint32_t*)0x83c001ecu=0xffffffffu;
    *(volatile uint32_t*)0x83c001f0u=0xffffffffu;
    __asm__ volatile("sync":::"memory");
    for(uint32_t p=0x83c00020u;p<0x83c00200u;p+=16)
        __asm__ volatile("cache 0x15,0(%0)\n\tcache 0x10,0(%0)"::"r"(p):"memory");
    __asm__ volatile("sync\n\tnop\n\tnop":::"memory");
    loader_stack[0x900/4]=0x83c00020u;
    flash_native_desktop[1]=caller;flash_native_desktop[2]=bytes;flash_native_desktop[3]=1;
}
void flash_native_report_error(void){
    if(flash_core_result[2])
        h1_message_box(0,"FLASH could not run. Check A:\\\xd3\xa6\xd3\xc3\\\xca\xfd\xbe\xdd\\FLASH\\FONT.BIN and available memory.","FLASH",H1_MB_OK);
}
