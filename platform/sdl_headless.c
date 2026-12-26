/* Headless VM integration: real event/RW services; graphics/audio explicitly
 * unavailable. This is not the eventual H1 video/input backend.
 * GPL-3.0-or-later.
 */
#include <SDL.h>
#include <SDL_syswm.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <iconv.h>
#include <errno.h>
#include <limits.h>
volatile unsigned flash_sdl_unavailable_calls;
static int unavailable(const char* name){++flash_sdl_unavailable_calls;return SDL_SetError("headless SDL: %s unavailable",name);}
void SDL_free(void* p){free(p);}
void* SDL_memset(void* p,int c,size_t n){return memset(p,c,n);}
static SDL_Event queue[64];static unsigned head,count;static Uint32 event_id=SDL_USEREVENT;
int SDL_PushEvent(SDL_Event* e){if(!e || count==64)return SDL_SetError("event queue full or invalid");queue[(head+count++)%64]=*e;return 1;}
int SDL_PollEvent(SDL_Event* e){if(!count)return 0;if(e){*e=queue[head];head=(head+1)%64;--count;}return 1;}
int SDL_WaitEventTimeout(SDL_Event* e,int ms){Uint64 end=ms<0?0:SDL_GetTicks64()+(unsigned)ms;for(;;){if(SDL_PollEvent(e))return 1;if(end && SDL_GetTicks64()>=end)return 0;if(ms==0)return 0;SDL_Delay(1);}}
Uint32 SDL_RegisterEvents(int n){if(n<=0 || (Uint32)n>SDL_LASTEVENT-event_id)return (Uint32)-1;Uint32 first=event_id;event_id+=(Uint32)n;return first;}
static Sint64 rw_size(SDL_RWops* c){FILE* f=c->hidden.stdio.fp;off_t at=ftello(f);if(at<0 || fseeko(f,0,SEEK_END))return -1;off_t size=ftello(f);if(fseeko(f,at,SEEK_SET))return -1;return size;}
static Sint64 rw_seek(SDL_RWops* c,Sint64 offset,int whence){if(fseeko(c->hidden.stdio.fp,(off_t)offset,whence))return -1;return ftello(c->hidden.stdio.fp);}
static size_t rw_read(SDL_RWops* c,void* p,size_t size,size_t n){return fread(p,size,n,c->hidden.stdio.fp);}
static size_t rw_write(SDL_RWops* c,const void* p,size_t size,size_t n){return fwrite(p,size,n,c->hidden.stdio.fp);}
static int rw_close(SDL_RWops* c){int r=c->hidden.stdio.autoclose?fclose(c->hidden.stdio.fp):0;free(c);return r;}
SDL_RWops* SDL_RWFromFile(const char* name,const char* mode){FILE* f=fopen(name,mode);if(!f)return NULL;SDL_RWops* c=calloc(1,sizeof *c);if(!c){fclose(f);return NULL;}c->size=rw_size;c->seek=rw_seek;c->read=rw_read;c->write=rw_write;c->close=rw_close;c->type=SDL_RWOPS_STDFILE;c->hidden.stdio.fp=f;c->hidden.stdio.autoclose=SDL_TRUE;return c;}
size_t SDL_RWread(SDL_RWops* c,void* p,size_t size,size_t n){return c?c->read(c,p,size,n):0;}
Sint64 SDL_RWseek(SDL_RWops* c,Sint64 o,int w){return c?c->seek(c,o,w):-1;}
int SDL_RWclose(SDL_RWops* c){return c?c->close(c):-1;}
char* SDL_iconv_string(const char* to,const char* from,const char* input,size_t bytes){
    if(bytes>(SIZE_MAX-32)/4)return NULL;
    iconv_t cd=iconv_open(to,from);if(cd==(iconv_t)-1)return NULL;
    size_t capacity=bytes*4+32,left=capacity-4;char* out=calloc(1,capacity),*write=out;char* read=(char*)input;
    if(!out){iconv_close(cd);return NULL;}
    while(iconv(cd,&read,&bytes,&write,&left)==(size_t)-1){
        if(errno!=E2BIG || capacity>SIZE_MAX/2){free(out);iconv_close(cd);return NULL;}
        size_t used=write-out;capacity*=2;char* larger=realloc(out,capacity);if(!larger){free(out);iconv_close(cd);return NULL;}out=larger;write=out+used;left=capacity-used-4;
    }
    memset(write,0,4);iconv_close(cd);return out;
}
SDL_bool SDL_SetHint(const char* name,const char* value){(void)name;(void)value;return SDL_FALSE;}
void SDL_StartTextInput(void){unavailable("text input");}
void SDL_StopTextInput(void){}
void SDL_SetTextInputRect(const SDL_Rect* r){(void)r;unavailable("IME");}
SDL_Keymod SDL_GetModState(void){return KMOD_NONE;}
int SDL_NumJoysticks(void){return 0;}
SDL_bool SDL_IsGameController(int i){(void)i;return SDL_FALSE;}
SDL_GameController* SDL_GameControllerOpen(int i){(void)i;unavailable("game controller");return NULL;}
void SDL_GameControllerClose(SDL_GameController* p){(void)p;}
Sint16 SDL_GameControllerGetAxis(SDL_GameController* p,SDL_GameControllerAxis axis){(void)p;(void)axis;return 0;}
Uint8 SDL_GameControllerGetButton(SDL_GameController* p,SDL_GameControllerButton b){(void)p;(void)b;return 0;}
void* SDL_LoadObject(const char* p){(void)p;unavailable("dynamic library");return NULL;}
void* SDL_LoadFunction(void* p,const char* n){(void)p;(void)n;unavailable("dynamic symbol");return NULL;}
static char* clipboard;
int SDL_SetClipboardText(const char* text){char* p=strdup(text?text:"");if(!p)return -1;free(clipboard);clipboard=p;return 0;}
char* SDL_GetClipboardText(void){return strdup(clipboard?clipboard:"");}
SDL_Window* SDL_CreateWindow(const char* title,int x,int y,int w,int h,Uint32 flags){(void)title;(void)x;(void)y;(void)w;(void)h;(void)flags;unavailable("window");return NULL;}
void SDL_DestroyWindow(SDL_Window* w){if(w)unavailable("destroy window");}
SDL_Surface* SDL_CreateRGBSurfaceFrom(void* pixels,int w,int h,int depth,int pitch,Uint32 r,Uint32 g,Uint32 b,Uint32 a){(void)pixels;(void)w;(void)h;(void)depth;(void)pitch;(void)r;(void)g;(void)b;(void)a;unavailable("surface");return NULL;}
void SDL_SetWindowIcon(SDL_Window* w,SDL_Surface* s){(void)w;(void)s;unavailable("window icon");}
void SDL_ShowWindow(SDL_Window* w){(void)w;unavailable("show window");}
void SDL_GetWindowSize(SDL_Window* w,int* x,int* y){(void)w;if(x)*x=0;if(y)*y=0;unavailable("window size");}
void SDL_GetWindowPosition(SDL_Window* w,int* x,int* y){(void)w;if(x)*x=0;if(y)*y=0;unavailable("window position");}
void SDL_SetWindowPosition(SDL_Window* w,int x,int y){(void)w;(void)x;(void)y;unavailable("move window");}
void SDL_SetWindowSize(SDL_Window* w,int x,int y){(void)w;(void)x;(void)y;unavailable("resize window");}
Uint32 SDL_GetWindowID(SDL_Window* w){(void)w;unavailable("window id");return 0;}
Uint32 SDL_GetWindowFlags(SDL_Window* w){(void)w;return 0;}
int SDL_GetWindowDisplayIndex(SDL_Window* w){(void)w;return unavailable("display index");}
int SDL_SetWindowFullscreen(SDL_Window* w,Uint32 flags){(void)w;(void)flags;return unavailable("fullscreen");}
int SDL_SetWindowInputFocus(SDL_Window* w){(void)w;return unavailable("window focus");}
SDL_Window* SDL_GetKeyboardFocus(void){return NULL;}
SDL_bool SDL_GetWindowWMInfo(SDL_Window* w,SDL_SysWMinfo* info){(void)w;(void)info;return SDL_FALSE;}
int SDL_GetRendererOutputSize(SDL_Renderer* r,int* w,int* h){(void)r;if(w)*w=0;if(h)*h=0;return unavailable("renderer size");}
const char* SDL_GetCurrentVideoDriver(void){return NULL;}
int SDL_GetDesktopDisplayMode(int i,SDL_DisplayMode* m){(void)i;if(m)memset(m,0,sizeof *m);return unavailable("display mode");}
int SDL_GetDisplayDPI(int i,float* d,float* h,float* v){(void)i;if(d)*d=0;if(h)*h=0;if(v)*v=0;return unavailable("display DPI");}
SDL_Cursor* SDL_CreateSystemCursor(SDL_SystemCursor id){(void)id;unavailable("system cursor");return NULL;}
SDL_Cursor* SDL_GetCursor(void){return NULL;}
SDL_Cursor* SDL_GetDefaultCursor(void){return NULL;}
void SDL_FreeCursor(SDL_Cursor* c){if(c)unavailable("free cursor");}
void SDL_SetCursor(SDL_Cursor* c){if(c)unavailable("set cursor");}
int SDL_ShowCursor(int toggle){static int visible=1;if(toggle>=0)visible=!!toggle;return visible;}
int SDL_CaptureMouse(SDL_bool enabled){(void)enabled;return unavailable("capture mouse");}
void SDL_WarpMouseInWindow(SDL_Window* w,int x,int y){(void)w;(void)x;(void)y;unavailable("warp mouse");}
Uint32 SDL_GetGlobalMouseState(int* x,int* y){if(x)*x=0;if(y)*y=0;return 0;}
int SDL_ShowSimpleMessageBox(Uint32 flags,const char* title,const char* msg,SDL_Window* w){(void)flags;(void)title;(void)msg;(void)w;return unavailable("message box");}
SDL_GLContext SDL_GL_CreateContext(SDL_Window* w){(void)w;unavailable("OpenGL");return NULL;}
void SDL_GL_DeleteContext(SDL_GLContext c){if(c)unavailable("OpenGL delete");}
SDL_bool SDL_GL_ExtensionSupported(const char* n){(void)n;return SDL_FALSE;}
void* SDL_GL_GetProcAddress(const char* n){(void)n;unavailable("OpenGL symbol");return NULL;}
int SDL_GL_MakeCurrent(SDL_Window* w,SDL_GLContext c){(void)w;(void)c;return unavailable("OpenGL current");}
int SDL_GL_SetAttribute(SDL_GLattr a,int n){(void)a;(void)n;return unavailable("OpenGL attribute");}
int SDL_GL_SetSwapInterval(int n){(void)n;return unavailable("OpenGL interval");}
void SDL_GL_SwapWindow(SDL_Window* w){(void)w;unavailable("OpenGL swap");}
void SDL_GL_GetDrawableSize(SDL_Window* w,int* x,int* y){SDL_GetWindowSize(w,x,y);}
SDL_AudioDeviceID SDL_OpenAudioDevice(const char* dev,int capture,const SDL_AudioSpec* desired,SDL_AudioSpec* obtained,int changes){(void)dev;(void)capture;(void)desired;(void)obtained;(void)changes;unavailable("audio");return 0;}
void SDL_CloseAudioDevice(SDL_AudioDeviceID id){if(id)unavailable("audio close");}
void SDL_PauseAudioDevice(SDL_AudioDeviceID id,int pause){(void)id;(void)pause;unavailable("audio pause");}
