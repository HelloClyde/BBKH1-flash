/* Complete module lifetime and native error recovery. GPL-3.0-or-later. */
#include "h1_sdk.h"
#include <stdint.h>
#include <setjmp.h>
#include <sys/time.h>
#include <sys/timeb.h>
#include <unistd.h>
extern volatile uint32_t flash_core_result[64];
extern void h1_cpp_init(void),h1_cpp_discard(void),flash_runtime_run(void),flash_player_emergency_close(void),h1ns_heap_release(void),h1ns_io_release(void);
static jmp_buf recovery;
/* The V1.41 GUI tick service advances 40 times per second on the H1. */
uint32_t h1ns_time_ms(void){return h1_raw_tick_80hz()*25u;}
void h1ns_panic(int code){flash_core_result[2]=0x80000000u|(unsigned)code;flash_core_result[1]=0xdead;longjmp(recovery,1);}
int usleep(useconds_t us){uint32_t start=h1ns_time_ms(),ms=(us+999)/1000;while(h1ns_time_ms()-start<ms)h1_power_poll();return 0;}
int ftime(struct timeb* value){struct timeval now;gettimeofday(&now,0);value->time=now.tv_sec;value->millitm=now.tv_usec/1000;value->timezone=value->dstflag=0;return 0;}
void h1_app_main(void){
    if(!setjmp(recovery)){h1_cpp_init();flash_runtime_run();}
    else{flash_player_emergency_close();h1_cpp_discard();h1ns_io_release();h1ns_heap_release();}
    void* result=h1_fopen("A:\\FLASH\\STATUS.BIN","wb");if(result){h1_fwrite((const void*)flash_core_result,1,256,result);h1_fclose(result);}
}
