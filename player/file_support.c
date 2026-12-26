/* UTF-8 POSIX paths to the native H1 GB18030 filesystem. GPL-3.0-or-later. */
#include <string.h>
#include <errno.h>
#include "h1_native_path_table.h"
/* musl decodes GB18030 but iconv_open rejects it as an output encoding.
 * Use the inverse of the exact bundled table, including the four-byte
 * complement mapping, so paths returned by the native GUI round-trip. */
static int native_encode(const unsigned char* in,size_t n,char out[512]){
    size_t at=0,used=0;
    while(at<n){
        uint32_t c=in[at++];unsigned extra=0;
        if(c>=0x80){
            if(c>=0xc2&&c<=0xdf){extra=1;c&=31;}
            else if(c>=0xe0&&c<=0xef){extra=2;c&=15;}
            else if(c>=0xf0&&c<=0xf4){extra=3;c&=7;}
            else {errno=EILSEQ;return 0;}
            if(extra>n-at){errno=EILSEQ;return 0;}
            for(unsigned j=0;j<extra;j++){unsigned b=in[at++];if((b&0xc0)!=0x80){errno=EILSEQ;return 0;}c=(c<<6)|(b&63);}
            if((extra==1&&c<0x80)||(extra==2&&c<0x800)||(extra==3&&c<0x10000)||c>0x10ffff||(c>=0xd800&&c<=0xdfff)){errno=EILSEQ;return 0;}
        }
        unsigned char encoded[4];size_t count=1;encoded[0]=c;
        if(c>=128){
            size_t low=0,high=sizeof(h1_native_path_table)/sizeof(*h1_native_path_table);
            while(low<high){size_t mid=(low+high)/2;if((h1_native_path_table[mid]>>16)<c)low=mid+1;else high=mid;}
            if(low<sizeof(h1_native_path_table)/sizeof(*h1_native_path_table)&&(h1_native_path_table[low]>>16)==c){unsigned v=h1_native_path_table[low]&65535;encoded[0]=v>>8;encoded[1]=v;count=2;}
            else {uint32_t index=c-128-low;encoded[3]=index%10+0x30;index/=10;encoded[2]=index%126+0x81;index/=126;encoded[1]=index%10+0x30;encoded[0]=index/10+0x81;count=4;}
        }
        if(count>511-used){errno=ENAMETOOLONG;return 0;}
        memcpy(out+used,encoded,count);used+=count;
    }
    out[used]=0;return 1;
}
int flash_path_convert(const char* input,char output[512]){
    char normalized[1536];unsigned n=0;if(!input){errno=EINVAL;return 0;}
    if(input[0]=='/'&&input[1]&&input[2]==':')++input;
    if(!(input[0]&&input[1]==':')){normalized[n++]='A';normalized[n++]=':';if(*input!='/')normalized[n++]='\\';}
    while(*input&&n<sizeof normalized-1){normalized[n++]=*input=='/'?'\\':*input;++input;}normalized[n]=0;
    if(*input){errno=ENAMETOOLONG;return 0;}
    int ascii=1;for(unsigned i=0;i<n;i++)if((unsigned char)normalized[i]>=128){ascii=0;break;}
    if(ascii&&n<512){memcpy(output,normalized,n+1);return 1;}
    return native_encode((const unsigned char*)normalized,n,output);
}
