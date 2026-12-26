/* Minimal headless services. Unsupported OS facilities fail explicitly.
 * GPL-3.0-or-later. These are not a full POSIX implementation.
 */
#include <SDL.h>
#include <errno.h>
#include <stdint.h>
#include <time.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <netdb.h>
#include <stdlib.h>
int nanosleep(const struct timespec* request,struct timespec* remaining){
    if(!request || request->tv_sec<0 || request->tv_nsec<0 || request->tv_nsec>=1000000000){errno=EINVAL;return -1;}
    uint64_t milliseconds=(uint64_t)request->tv_sec*1000+(request->tv_nsec+999999)/1000000;
    while(milliseconds){uint32_t part=milliseconds>UINT32_MAX-1?UINT32_MAX-1:(uint32_t)milliseconds;SDL_Delay(part);milliseconds-=part;}
    if(remaining)remaining->tv_sec=remaining->tv_nsec=0;return 0;
}
int select(int n,fd_set* r,fd_set* w,fd_set* e,struct timeval* timeout){
    (void)r;(void)w;(void)e;
    if(n || !timeout){errno=ENOSYS;return -1;}
    struct timespec delay={timeout->tv_sec,timeout->tv_usec*1000};return nanosleep(&delay,NULL);
}
int socket(int family,int type,int protocol){(void)family;(void)type;(void)protocol;errno=ENOSYS;return -1;}
int connect(int fd,const struct sockaddr* address,socklen_t size){(void)fd;(void)address;(void)size;errno=ENOSYS;return -1;}
int setsockopt(int fd,int level,int option,const void* value,socklen_t size){(void)fd;(void)level;(void)option;(void)value;(void)size;errno=ENOSYS;return -1;}
int getaddrinfo(const char* node,const char* service,const struct addrinfo* hints,struct addrinfo** result){(void)node;(void)service;(void)hints;if(result)*result=NULL;errno=ENOSYS;return EAI_SYSTEM;}
void freeaddrinfo(struct addrinfo* info){(void)info;}
int pipe(int fd[2]){(void)fd;errno=ENOSYS;return -1;}
int fchmodat(int fd,const char* path,mode_t mode,int flags){(void)fd;(void)path;(void)mode;(void)flags;errno=ENOSYS;return -1;}
int setenv(const char* name,const char* value,int overwrite){(void)name;(void)value;(void)overwrite;errno=ENOSYS;return -1;}
int mkstemp(char* path){(void)path;errno=ENOSYS;return -1;}
int mkstemps(char* path,int suffix){(void)path;(void)suffix;errno=ENOSYS;return -1;}
char* mkdtemp(char* path){(void)path;errno=ENOSYS;return NULL;}
/* The existing H1 libc adapter implements localtime as UTC. */
void tzset(void){}
/* No task can yield in this helper. H1 cooperative tasks share one CPU. */
uint64_t flash_atomic_add_8(volatile void*,uint64_t,int) __asm__("__atomic_fetch_add_8");
uint64_t flash_atomic_add_8(volatile void* pointer,uint64_t value,int order){(void)order;volatile uint64_t* p=pointer;uint64_t old=*p;*p=old+value;__asm__ volatile("":::"memory");return old;}
