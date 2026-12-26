/* LGPL-3.0-or-later. Verified H1 V1.41 persistent PCM ring; no Linux driver. */
// Adapted from h1-pvz-portable/platform/h1_pcm.cpp; LGPL-3.0-or-later.
#include <stdint.h>
extern "C" void flash_pcm_close();
extern "C" {
uint32_t flash_pcm_status[3] = {};
uint32_t flash_pcm_played = 0;
bool flash_pcm_bulk_buffers = true;
// Queue node failures, cursor failures, and descriptor submission failures.
uint32_t flash_pcm_faults[3] = {};
}
#include "h1_sdk.h"
#include <string.h>
#define RING_SAMPLES 8192u
struct PcmDescriptor{int16_t *pcm;uint32_t bytes,private_words[6];};
static PcmDescriptor descriptor __attribute__((aligned(32)));
static int16_t ring[RING_SAMPLES] __attribute__((aligned(32)));
typedef int(*DescFn)(PcmDescriptor*);typedef int(*DeviceFn)(void);typedef int(*SubmitFn)(int,PcmDescriptor*,int,int);
static DescFn init_desc,destroy_desc;static DeviceFn start_device,stop_device,close_device;static SubmitFn submit;
static volatile uint32_t *queue;
static unsigned used,read_position,queued;static int attempted,active,playing,initialized;
static void *service(unsigned off){return h1_runtime_entry(h1_runtime_table(H1_RUNTIME_SYS_TABLE_SLOT),off);}
static void reset_ring(){submit(0,nullptr,0,0);used=read_position=queued=0;playing=0;memset(ring,0,sizeof(ring));}

static unsigned contiguous_samples(unsigned index, unsigned count)
{
    const unsigned available = RING_SAMPLES - index;
    return count < available ? count : available;
}

static void clear_retired_samples(unsigned count)
{
    if (flash_pcm_bulk_buffers) {
        const unsigned first = contiguous_samples(read_position, count);
        memset(ring + read_position, 0, first * sizeof(*ring));
        if (first < count) memset(ring, 0, (count - first) * sizeof(*ring));
    } else {
        for (unsigned i = 0; i < count; ++i) ring[(read_position + i) % RING_SAMPLES] = 0;
    }
}

static unsigned store_samples(int16_t* destination, const int16_t* source, unsigned count)
{
    unsigned nonzero = 0;
    for (unsigned i = 0; i < count; ++i) {
        const int16_t sample = source[i];
        destination[i] = sample;
        nonzero += sample != 0;
    }
    return nonzero;
}

static void retire(){
    if(!playing)return;volatile uint32_t *node=(volatile uint32_t*)queue[0];uint32_t a=(uint32_t)node;
    if(!node||(a&3)||a<0x80000000u||a>=0x84000000u||node[1]!=(uint32_t)&descriptor){++flash_pcm_faults[0];reset_ring();return;}
    uint32_t cursor=node[2],base=(uint32_t)ring;
    if(cursor<base||cursor>base+sizeof(ring)||(cursor&1)){++flash_pcm_faults[1];reset_ring();return;}
    unsigned position=((cursor-base)/2)%RING_SAMPLES,consumed=(position+RING_SAMPLES-read_position)%RING_SAMPLES;
    if(consumed>queued){flash_pcm_status[2]++;reset_ring();return;}
    if (consumed) clear_retired_samples(consumed);
    read_position=position;queued-=consumed;flash_pcm_played+=consumed;
}
extern "C" int flash_pcm_open(){
    if(attempted)return active;attempted=1;
    init_desc=(DescFn)service(0x50);destroy_desc=(DescFn)service(0x54);
    submit=(SubmitFn)service(0x5c);start_device=(DeviceFn)service(0x60);
    stop_device=(DeviceFn)service(0x64);close_device=(DeviceFn)service(0x68);
    const uint32_t *code=(const uint32_t*)submit;
    if(!code||(code[0x70/4]&0xffff0000u)!=0x3c060000u||(code[0x74/4]&0xffff0000u)!=0x24c60000u||code[0x78/4]!=0x00c43021u)return 0;
    uint32_t q=((code[0x70/4]&65535u)<<16)+(int16_t)code[0x74/4];
    if((q&3)||q<0x80000000u||q>=0x84000000u)return 0;queue=(volatile uint32_t*)q;
    memset(&descriptor,0,sizeof(descriptor));memset(ring,0,sizeof(ring));descriptor.pcm=ring;descriptor.bytes=sizeof(ring);
    if(!init_desc(&descriptor))return 0;initialized=1;
    uint32_t config[9]={32000,1,4096,0,0,0,0,0,0};typedef int(*OpenFn)(uint32_t*);
    if(!((OpenFn)service(0x58))(config)){destroy_desc(&descriptor);initialized=0;return 0;}
    active=1;if(!start_device()){flash_pcm_close();return 0;}
    flash_pcm_status[0]=1;return 1;
}
extern "C" unsigned flash_pcm_writable(){if(!active)return 0;retire();return (RING_SAMPLES-queued);}
// The firmware restarts a submitted descriptor at offset zero. Keep exactly
// the unplayed tail in order, without counting the samples a second time.
extern "C" void flash_pcm_pause(int16_t* scratch, unsigned capacity)
{
    if (!playing || capacity < RING_SAMPLES) return;
    retire();
    if (!playing) return;
    submit(0, nullptr, 0, 0);
    playing = 0;
    const unsigned first = contiguous_samples(read_position, queued);
    memcpy(scratch, ring + read_position, first * sizeof(*ring));
    memcpy(scratch + first, ring, (queued - first) * sizeof(*ring));
    memcpy(ring, scratch, queued * sizeof(*ring));
    memset(ring + queued, 0, (RING_SAMPLES - queued) * sizeof(*ring));
    read_position = 0;
    used = queued % RING_SAMPLES;
}

static void start_if_ready()
{
    if (playing || queued < 4096) return;
    if (submit(0, &descriptor, 0, 0)) playing = 1;
    else {
        ++flash_pcm_faults[2];
        reset_ring();
    }
}

extern "C" void flash_pcm_resume()
{
    if (active) start_if_ready();
}

extern "C" void flash_pcm_write(const int16_t *samples,unsigned count){
    if(!active)return;retire();
    if (flash_pcm_bulk_buffers) {
        const unsigned free = RING_SAMPLES - queued;
        const unsigned stored = count < free ? count : free;
        const unsigned first = contiguous_samples(used, stored);
        unsigned nonzero = store_samples(ring + used, samples, first);
        if (first < stored) nonzero += store_samples(ring, samples + first, stored - first);
        flash_pcm_status[1] += nonzero;
        used = (used + stored) % RING_SAMPLES;
        queued += stored;
    } else {
        for (unsigned i = 0; i < count && queued < RING_SAMPLES; ++i) {
            ring[used] = samples[i];
            used = (used + 1) % RING_SAMPLES;
            ++queued;
            if (samples[i]) ++flash_pcm_status[1];
        }
    }
    start_if_ready();
}
extern "C" void flash_pcm_close(){
    if(active){stop_device();submit(0,nullptr,0,0);close_device();active=0;}
    if(initialized){destroy_desc(&descriptor);initialized=0;}playing=0;attempted=0;flash_pcm_status[0]=0;
}
