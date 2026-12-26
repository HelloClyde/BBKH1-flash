#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/times.h>
#include <unistd.h>

extern uint32_t h1ns_time_ms(void);

pid_t getpid(void)
{
    return 1;
}

int gethostname(char *name, size_t size)
{
    static const char hostname[] = "H1";
    if (size < sizeof hostname) {
        errno = ENAMETOOLONG;
        return -1;
    }
    memcpy(name, hostname, sizeof hostname);
    return 0;
}

clock_t times(struct tms *usage)
{
    if (usage) memset(usage, 0, sizeof *usage);
    return h1ns_time_ms() / 25u;
}

long sysconf(int name)
{
    if (name == _SC_CLK_TCK) return 40;
    errno = EINVAL;
    return -1;
}

uint32_t htonl(uint32_t number) { return __builtin_bswap32(number); }
uint16_t htons(uint16_t number) { return __builtin_bswap16(number); }
uint32_t ntohl(uint32_t number) { return htonl(number); }
uint16_t ntohs(uint16_t number) { return htons(number); }

// Gnash runs on one core and cooperative tasks cannot yield during these accesses.
uint64_t gnash_atomic_load8(const volatile void *address, int order)
    __asm__("__atomic_load_8");
uint64_t gnash_atomic_load8(const volatile void *address, int order)
{
    (void)order;
    __asm__ volatile("sync" ::: "memory");
    const uint64_t value = *(const volatile uint64_t *)address;
    __asm__ volatile("sync" ::: "memory");
    return value;
}

void gnash_atomic_store8(volatile void *address, uint64_t value, int order)
    __asm__("__atomic_store_8");
void gnash_atomic_store8(volatile void *address, uint64_t value, int order)
{
    (void)order;
    __asm__ volatile("sync" ::: "memory");
    *(volatile uint64_t *)address = value;
    __asm__ volatile("sync" ::: "memory");
}

// The local SWF diagnostic has no standard input, shell, or socket service.
int dup(int fd) { (void)fd; errno = ENOSYS; return -1; }
int fcntl(int fd, int cmd, ...) { (void)fd; (void)cmd; errno = ENOSYS; return -1; }
int system(const char *command) { (void)command; errno = ENOSYS; return -1; }
FILE *fdopen(int fd, const char *mode)
{
    (void)fd;
    (void)mode;
    errno = ENOSYS;
    return NULL;
}

typedef void (*SignalHandler)(int);
SignalHandler signal(int number, SignalHandler handler)
{
    (void)number;
    (void)handler;
    errno = ENOSYS;
    return SIG_ERR;
}

int getsockopt(int fd, int level, int name, void *value, socklen_t *length)
{
    (void)fd;
    (void)level;
    (void)name;
    (void)value;
    (void)length;
    errno = ENOSYS;
    return -1;
}

ssize_t recv(int fd, void *data, size_t length, int flags)
{
    (void)fd;
    (void)data;
    (void)length;
    (void)flags;
    errno = ENOSYS;
    return -1;
}

ssize_t send(int fd, const void *data, size_t length, int flags)
{
    (void)fd;
    (void)data;
    (void)length;
    (void)flags;
    errno = ENOSYS;
    return -1;
}

int getnameinfo(const struct sockaddr *address, socklen_t length, char *host,
                socklen_t host_length, char *service, socklen_t service_length, int flags)
{
    (void)address;
    (void)length;
    (void)host;
    (void)host_length;
    (void)service;
    (void)service_length;
    (void)flags;
    errno = ENOSYS;
    return EAI_SYSTEM;
}

const char *gai_strerror(int error)
{
    (void)error;
    return "Name resolution unavailable on H1";
}
