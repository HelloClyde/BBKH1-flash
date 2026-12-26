/* SDL cooperative scheduling for one H1 application CPU thread.
 * GPL-3.0-or-later. No preemption or native OS threads are claimed.
 * Each task has its own stack, SDL TLS, errno and C++ EH context.
 */
#include <SDL.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <stdarg.h>
#include <errno.h>
extern uint32_t h1ns_time_ms(void);
extern void flash_sdl_idle(void);
extern void h1ns_panic(int);
extern void flash_fiber_switch(uint32_t*,const uint32_t*);
extern volatile uint32_t flash_core_result[64];
enum { READY,WAITING,FINISHED };
enum { TIMER,MUTEX,SEMAPHORE,CONDITION,JOIN };
#define TLS_SLOTS 128
struct SDL_Thread {
    uint32_t context[12];
    struct SDL_Thread* next;
    SDL_ThreadFunction function;
    void* argument;
    void* stack;
    char* name;
    uint32_t id;
    int state,status,kind,wake_reason,saved_errno;
    void* waiting_on;
    uintptr_t wait_site;
    uint64_t deadline;
    void* tls[TLS_SLOTS];
    SDL_TLSDestructorCallback destructor[TLS_SLOTS];
    /* MIPS __cxa_eh_globals: caughtExceptions pointer + unsigned count. */
    uint32_t eh[2];
    char error_text[192];
};
struct SDL_mutex { SDL_Thread* owner;unsigned depth; };
struct SDL_semaphore { uint32_t value; };
struct SDL_cond { unsigned reserved; };
static SDL_Thread main_task,*current;
static uint32_t next_id=2,tls_count;
static uint32_t initialized;
static SDL_Thread* task(void){
    if(!current){main_task.next=&main_task;main_task.id=1;current=&main_task;}
    return current;
}
static void reap_stacks(void){
    SDL_Thread* first=task(),*t=first;
    do {if(t!=current && t->state==FINISHED && t->stack){free(t->stack);t->stack=NULL;}t=t->next;}while(t!=first);
}
void flash_scheduler_counts(uint32_t* counts){
    for(unsigned i=0;i<4;++i)counts[i]=0;
    SDL_Thread* first=task(),*t=first;
    do {++counts[t->state];if(t->stack)++counts[3];t=t->next;}while(t!=first);
}
Uint64 SDL_GetTicks64(void){
    static uint32_t previous;static uint64_t epoch;
    uint32_t now=h1ns_time_ms();if(now<previous)epoch+=UINT64_C(1)<<32;previous=now;return epoch+now;
}
Uint32 SDL_GetTicks(void){return (Uint32)SDL_GetTicks64();}
Uint64 SDL_GetPerformanceCounter(void){return SDL_GetTicks64();}
Uint64 SDL_GetPerformanceFrequency(void){return 1000;}
static void wake(SDL_Thread* t,int reason){t->state=READY;t->waiting_on=NULL;t->deadline=0;t->wake_reason=reason;}
static void notify(int kind,void* object,int all){
    SDL_Thread* first=task(),*t=first;
    do {if(t->state==WAITING && t->kind==kind && t->waiting_on==object){wake(t,0);if(!all)return;}t=t->next;}while(t!=first);
}
static void record_deadlock(SDL_Thread* from){
    unsigned next=35,count=0;
    SDL_Thread* t=&main_task;
    do {
        if(t->state==WAITING){
            if(next<47){
                flash_core_result[next++]=(t->id<<8)|t->kind;
                flash_core_result[next++]=(uint32_t)t->wait_site;
                flash_core_result[next++]=(uint32_t)(uintptr_t)t->waiting_on;
                flash_core_result[next++]=t->kind==MUTEX && ((SDL_mutex*)t->waiting_on)->owner
                    ? ((SDL_mutex*)t->waiting_on)->owner->id
                    : t->kind==JOIN ? ((SDL_Thread*)t->waiting_on)->id : 0;
            }
            ++count;
        }
        t=t->next;
    }while(t!=&main_task);
    flash_core_result[34]=from->id;
    flash_core_result[47]=count;
}
static void schedule(void){
    SDL_Thread* from=task();
    for(;;){
        uint64_t now=SDL_GetTicks64();int timed=0;
        SDL_Thread* t=from;
        do {if(t->state==WAITING && t->deadline){if(now>=t->deadline)wake(t,SDL_MUTEX_TIMEDOUT);else timed=1;}t=t->next;}while(t!=from);
        t=from->next;
        do {
            if(t->state==READY){
                if(t!=from){from->saved_errno=errno;current=t;errno=t->saved_errno;flash_fiber_switch(from->context,t->context);reap_stacks();}
                return;
            }
            t=t->next;
        }while(t!=from->next);
        if(!timed){record_deadlock(from);SDL_SetError("cooperative scheduler deadlock");h1ns_panic(81);return;}
        flash_sdl_idle();
    }
}
static int wait_for(int kind,void* object,uint32_t timeout,uintptr_t site){
    if(!timeout)return SDL_MUTEX_TIMEDOUT;
    SDL_Thread* t=task();t->state=WAITING;t->kind=kind;t->waiting_on=object;t->wait_site=site;t->wake_reason=0;
    t->deadline=timeout==SDL_MUTEX_MAXWAIT?0:SDL_GetTicks64()+timeout;
    schedule();return t->wake_reason;
}
#define WAIT_SITE ((uintptr_t)__builtin_return_address(0))
void SDL_Delay(Uint32 ms){if(ms)wait_for(TIMER,NULL,ms,WAIT_SITE);else schedule();}
int SDL_SetError(const char* format,...){SDL_Thread* t=task();va_list args;va_start(args,format);vsnprintf(t->error_text,sizeof t->error_text,format,args);va_end(args);return -1;}
const char* SDL_GetError(void){return task()->error_text;}
void SDL_ClearError(void){task()->error_text[0]=0;}
int SDL_Error(SDL_errorcode code){return SDL_SetError("SDL error %d",(int)code);}
int SDL_Init(Uint32 flags){if(flags&~(SDL_INIT_TIMER|SDL_INIT_EVENTS))return SDL_SetError("H1 SDL subsystem unavailable");initialized|=flags;task();return 0;}
int SDL_InitSubSystem(Uint32 flags){return SDL_Init(flags);}
Uint32 SDL_WasInit(Uint32 flags){return flags?initialized&flags:initialized;}
void SDL_QuitSubSystem(Uint32 flags){initialized&=~flags;}
void SDL_Quit(void){initialized=0;}
void SDL_SetMainReady(void){}
SDL_mutex* SDL_CreateMutex(void){return calloc(1,sizeof(SDL_mutex));}
int SDL_TryLockMutex(SDL_mutex* m){if(!m)return SDL_SetError("null mutex");SDL_Thread* t=task();if(m->owner && m->owner!=t)return SDL_MUTEX_TIMEDOUT;m->owner=t;++m->depth;return 0;}
int SDL_LockMutex(SDL_mutex* m){int r;while((r=SDL_TryLockMutex(m))==SDL_MUTEX_TIMEDOUT)wait_for(MUTEX,m,SDL_MUTEX_MAXWAIT,WAIT_SITE);return r;}
int SDL_UnlockMutex(SDL_mutex* m){if(!m || m->owner!=task())return SDL_SetError("mutex owner mismatch");if(!--m->depth){m->owner=NULL;notify(MUTEX,m,1);}return 0;}
void SDL_DestroyMutex(SDL_mutex* m){free(m);}
SDL_sem* SDL_CreateSemaphore(Uint32 count){SDL_sem* s=malloc(sizeof *s);if(s)s->value=count;return s;}
void SDL_DestroySemaphore(SDL_sem* s){free(s);}
Uint32 SDL_SemValue(SDL_sem* s){return s?s->value:0;}
int SDL_SemTryWait(SDL_sem* s){if(!s)return SDL_SetError("null semaphore");if(!s->value)return SDL_MUTEX_TIMEDOUT;--s->value;return 0;}
static int sem_wait_timeout(SDL_sem* s,Uint32 timeout,uintptr_t site){
    if(!timeout)return SDL_SemTryWait(s);
    uint64_t end=timeout==SDL_MUTEX_MAXWAIT?0:SDL_GetTicks64()+timeout;
    int r;while((r=SDL_SemTryWait(s))==SDL_MUTEX_TIMEDOUT){
        uint64_t now=SDL_GetTicks64();if(end && now>=end)return SDL_MUTEX_TIMEDOUT;
        r=wait_for(SEMAPHORE,s,end?(uint32_t)(end-now):SDL_MUTEX_MAXWAIT,site);if(r)return r;
    }return r;
}
int SDL_SemWaitTimeout(SDL_sem* s,Uint32 timeout){return sem_wait_timeout(s,timeout,WAIT_SITE);}
int SDL_SemWait(SDL_sem* s){return sem_wait_timeout(s,SDL_MUTEX_MAXWAIT,WAIT_SITE);}
int SDL_SemPost(SDL_sem* s){if(!s)return SDL_SetError("null semaphore");if(s->value==UINT32_MAX)return SDL_SetError("semaphore overflow");++s->value;notify(SEMAPHORE,s,1);return 0;}
SDL_cond* SDL_CreateCond(void){return calloc(1,sizeof(SDL_cond));}
void SDL_DestroyCond(SDL_cond* c){free(c);}
int SDL_CondSignal(SDL_cond* c){if(!c)return SDL_SetError("null condition");notify(CONDITION,c,0);return 0;}
int SDL_CondBroadcast(SDL_cond* c){if(!c)return SDL_SetError("null condition");notify(CONDITION,c,1);return 0;}
static int cond_wait_timeout(SDL_cond* c,SDL_mutex* m,Uint32 timeout,uintptr_t site){
    if(!c || !m || m->owner!=task() || m->depth!=1)return SDL_SetError("condition requires one mutex lock");
    SDL_UnlockMutex(m);int r=wait_for(CONDITION,c,timeout,site);SDL_LockMutex(m);return r;
}
int SDL_CondWaitTimeout(SDL_cond* c,SDL_mutex* m,Uint32 timeout){return cond_wait_timeout(c,m,timeout,WAIT_SITE);}
int SDL_CondWait(SDL_cond* c,SDL_mutex* m){return cond_wait_timeout(c,m,SDL_MUTEX_MAXWAIT,WAIT_SITE);}
SDL_TLSID SDL_TLSCreate(void){if(tls_count==TLS_SLOTS){SDL_SetError("TLS slots exhausted");return 0;}return ++tls_count;}
void* SDL_TLSGet(SDL_TLSID id){return id && id<=tls_count?task()->tls[id-1]:NULL;}
int SDL_TLSSet(SDL_TLSID id,const void* value,SDL_TLSDestructorCallback destructor){if(!id || id>tls_count)return SDL_SetError("invalid TLS slot");task()->tls[id-1]=(void*)value;task()->destructor[id-1]=destructor;return 0;}
void SDL_TLSCleanup(void){SDL_Thread* t=task();for(unsigned i=0;i<tls_count;++i){void* value=t->tls[i];t->tls[i]=NULL;if(value && t->destructor[i])t->destructor[i](value);}}
void* __cxa_get_globals(void){return task()->eh;}
void* __cxa_get_globals_fast(void){return task()->eh;}
static void thread_entry(void){
    reap_stacks();SDL_Thread* t=task();t->status=t->function(t->argument);SDL_TLSCleanup();t->state=FINISHED;notify(JOIN,t,1);schedule();h1ns_panic(82);
}
SDL_Thread* SDL_CreateThreadWithStackSize(SDL_ThreadFunction fn,const char* name,size_t size,void* argument){
    if(!fn){SDL_SetError("null thread function");return NULL;}
    if(!size)size=256*1024;if(size<16*1024 || size>2*1024*1024){SDL_SetError("unsupported task stack size");return NULL;}
    SDL_Thread* t=calloc(1,sizeof *t);if(!t)return NULL;
    t->stack=malloc(size);t->name=strdup(name?name:"");if(!t->stack || !t->name){free(t->stack);free(t->name);free(t);return NULL;}
    t->function=fn;t->argument=argument;t->id=next_id++;
    t->context[8]=(uint32_t)(((uintptr_t)t->stack+size-32)&~(uintptr_t)7);
    t->context[10]=(uint32_t)(uintptr_t)thread_entry;
    SDL_Thread* at=task();while(at->next!=current)at=at->next;t->next=current;at->next=t;return t;
}
SDL_Thread* SDL_CreateThread(SDL_ThreadFunction fn,const char* name,void* arg){return SDL_CreateThreadWithStackSize(fn,name,0,arg);}
SDL_threadID SDL_ThreadID(void){return task()->id;}
SDL_threadID SDL_GetThreadID(SDL_Thread* t){return t?t->id:SDL_ThreadID();}
const char* SDL_GetThreadName(SDL_Thread* t){return t?t->name:NULL;}
int SDL_SetThreadPriority(SDL_ThreadPriority p){return p==SDL_THREAD_PRIORITY_NORMAL?0:SDL_SetError("task priorities unavailable");}
void SDL_WaitThread(SDL_Thread* t,int* status){
    if(!t || t==task()){SDL_SetError("invalid task join");return;}
    while(t->state!=FINISHED)wait_for(JOIN,t,SDL_MUTEX_MAXWAIT,WAIT_SITE);
    if(status)*status=t->status;
    SDL_Thread* at=task();while(at->next!=t && at->next!=current)at=at->next;
    if(at->next!=t){SDL_SetError("unknown task");return;}at->next=t->next;free(t->stack);free(t->name);free(t);
}
void SDL_DetachThread(SDL_Thread* t){(void)t;SDL_SetError("detached tasks unavailable; join required");}
/* These atomics do not yield and thus are atomic among cooperative tasks. */
SDL_bool SDL_AtomicCAS(SDL_atomic_t* a,int old,int value){if(a->value!=old)return SDL_FALSE;a->value=value;return SDL_TRUE;}
int SDL_AtomicSet(SDL_atomic_t* a,int value){int old=a->value;a->value=value;return old;}
int SDL_AtomicGet(SDL_atomic_t* a){return a->value;}
int SDL_AtomicAdd(SDL_atomic_t* a,int value){int old=a->value;a->value=(int)((uint32_t)old+(uint32_t)value);return old;}
SDL_bool SDL_AtomicCASPtr(void** a,void* old,void* value){if(*a!=old)return SDL_FALSE;*a=value;return SDL_TRUE;}
void* SDL_AtomicSetPtr(void** a,void* value){void* old=*a;*a=value;return old;}
void* SDL_AtomicGetPtr(void** a){return *a;}
SDL_bool SDL_AtomicTryLock(SDL_SpinLock* lock){if(*lock)return SDL_FALSE;*lock=1;return SDL_TRUE;}
void SDL_AtomicLock(SDL_SpinLock* lock){while(!SDL_AtomicTryLock(lock))schedule();}
void SDL_AtomicUnlock(SDL_SpinLock* lock){*lock=0;}
void SDL_MemoryBarrierReleaseFunction(void){__asm__ volatile("":::"memory");}
void SDL_MemoryBarrierAcquireFunction(void){__asm__ volatile("":::"memory");}
