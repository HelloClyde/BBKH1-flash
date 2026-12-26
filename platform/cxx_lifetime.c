// BDA owns one single-threaded C++ program lifetime. GPL-3.0-or-later.
#include <stddef.h>
static struct {void (*function)(void*);void* argument;void* dso;} entries[128];
static unsigned count;
extern unsigned char __eh_frame_start[];
extern void __register_frame(void*);
extern void* __deregister_frame(void*);
extern void h1_run_init_array(void);
void h1_cpp_init(void){__register_frame(__eh_frame_start);h1_run_init_array();}
int __cxa_atexit(void (*function)(void*),void* argument,void* dso){
    if(count==128)return -1;
    entries[count].function=function;entries[count].argument=argument;entries[count].dso=dso;++count;return 0;
}
void __cxa_finalize(void* dso){
    unsigned at=count;
    while(at){--at;if(entries[at].function && (!dso || entries[at].dso==dso)){
        void (*function)(void*)=entries[at].function;entries[at].function=NULL;function(entries[at].argument);
    }}
    if(!dso)count=0;
}
void h1_cpp_finish(void){__cxa_finalize(NULL);__deregister_frame(__eh_frame_start);}
/* Panic recovery discards the whole owned arena; do not run callbacks that
 * may refer to an interrupted VM, but never retain an EH image being freed. */
void h1_cpp_discard(void){count=0;__deregister_frame(__eh_frame_start);}
