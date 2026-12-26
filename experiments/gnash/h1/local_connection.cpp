#include "SharedMem.h"

namespace gnash {

// The single-player diagnostic has no system-wide shared-memory segment.
SharedMem::SharedMem(size_t size)
    : _addr(nullptr), _size(size), _semid(-1), _shmid(-1), _shmkey(0)
{
}

SharedMem::~SharedMem() = default;
bool SharedMem::attach() { return false; }
bool SharedMem::lock() const { return false; }
bool SharedMem::unlock() const { return false; }

}
