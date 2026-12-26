// The freestanding MIPS GCC emits legacy .ctors as well as .init_array.
typedef void (*init_fn)(void);
extern init_fn __ctors_start[],__ctors_end[],__init_array_start[],__init_array_end[];
void h1_run_init_array(void){
    init_fn* p=__ctors_end;
    while(p!=__ctors_start){init_fn fn=*--p;if(fn && fn!=(init_fn)-1)fn();}
    for(p=__init_array_start;p!=__init_array_end;++p)if(*p)(*p)();
}
