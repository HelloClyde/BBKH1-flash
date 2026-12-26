// Regular-file services required by libstdc++ fstream on the H1 adapter.
// GPL-3.0-or-later. Device and socket operations are not implemented here.
#include <sys/uio.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <poll.h>
#include <unistd.h>
#include <stdarg.h>
#include <errno.h>
#include <limits.h>
ssize_t writev(int fd,const struct iovec* vectors,int count){
    if(count<0 || count>1024){errno=EINVAL;return -1;}
    ssize_t total=0;
    for(int i=0;i<count;++i){
        if(vectors[i].iov_len>(size_t)(SSIZE_MAX-total)){errno=EINVAL;return -1;}
        if(!vectors[i].iov_len)continue;
        ssize_t wrote=write(fd,vectors[i].iov_base,vectors[i].iov_len);
        if(wrote<0)return total?total:-1;
        total+=wrote;if((size_t)wrote<vectors[i].iov_len)break;
    }
    return total;
}
int ioctl(int fd,int request,...){
    if(request!=FIONREAD){errno=ENOTTY;return -1;}
    va_list arguments;va_start(arguments,request);int* available=va_arg(arguments,int*);va_end(arguments);
    if(!available){errno=EFAULT;return -1;}
    struct stat info;if(fstat(fd,&info)<0)return -1;
    if(!S_ISREG(info.st_mode)){errno=ENOTTY;return -1;}
    off_t at=lseek(fd,0,SEEK_CUR);if(at<0)return -1;
    off_t left=info.st_size>at?info.st_size-at:0;*available=left>INT_MAX?INT_MAX:(int)left;return 0;
}
int poll(struct pollfd* descriptors,nfds_t count,int timeout){
    if(count && !descriptors){errno=EFAULT;return -1;}
    int ready=0;
    for(nfds_t i=0;i<count;++i){
        struct pollfd* item=&descriptors[i];item->revents=0;if(item->fd<0)continue;
        struct stat info;
        if(fstat(item->fd,&info)<0)item->revents=POLLNVAL;
        else if(S_ISREG(info.st_mode))item->revents=item->events&(POLLIN|POLLOUT);
        else item->revents=POLLERR;
        if(item->revents)++ready;
    }
    if(!ready && timeout>0)usleep((useconds_t)timeout*1000);
    return ready;
}
