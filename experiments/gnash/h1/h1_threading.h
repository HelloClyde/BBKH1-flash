/* Use H1's cooperative SDL scheduler in place of host gthreads. */
#pragma once

#include "SDL_mutex.h"
#include "SDL_thread.h"
#include <functional>
#include <memory>
#include <mutex>
#include <system_error>
#include <utility>

namespace gnash {
namespace h1 {

inline void check_sdl(int status)
{
    if (status != 0)
        throw std::system_error(std::make_error_code(std::errc::invalid_argument));
}

class Mutex {
public:
    Mutex() = default;
    ~Mutex() { if (handle_) SDL_DestroyMutex(handle_); }
    Mutex(const Mutex&) = delete;
    Mutex& operator=(const Mutex&) = delete;

    void lock() { check_sdl(SDL_LockMutex(native())); }
    void unlock() { check_sdl(SDL_UnlockMutex(native())); }
    bool try_lock()
    {
        int status = SDL_TryLockMutex(native());
        if (status == SDL_MUTEX_TIMEDOUT) return false;
        check_sdl(status);
        return true;
    }

    SDL_mutex* native()
    {
        if (!handle_) {
            handle_ = SDL_CreateMutex();
            if (!handle_) throw std::bad_alloc();
        }
        return handle_;
    }

private:
    SDL_mutex* handle_ = nullptr;
};

class Condition {
public:
    Condition() = default;
    ~Condition() { if (handle_) SDL_DestroyCond(handle_); }
    Condition(const Condition&) = delete;
    Condition& operator=(const Condition&) = delete;

    void wait(std::unique_lock<Mutex>& lock)
    {
        if (!lock.owns_lock())
            throw std::system_error(std::make_error_code(std::errc::operation_not_permitted));
        if (!handle_) {
            handle_ = SDL_CreateCond();
            if (!handle_) throw std::bad_alloc();
        }
        check_sdl(SDL_CondWait(handle_, lock.mutex()->native()));
    }

    template<class Predicate>
    void wait(std::unique_lock<Mutex>& lock, Predicate ready)
    {
        while (!ready()) wait(lock);
    }

    void notify_all() noexcept { if (handle_) SDL_CondBroadcast(handle_); }
    void notify_one() noexcept { if (handle_) SDL_CondSignal(handle_); }

private:
    SDL_cond* handle_ = nullptr;
};

class Thread {
public:
    using id = SDL_threadID;
    Thread() noexcept = default;
    Thread(const Thread&) = delete;
    Thread& operator=(const Thread&) = delete;

    template<class Function, class... Args>
    explicit Thread(Function&& function, Args&&... args)
    {
        auto body = std::make_unique<std::function<void()>>(
            std::bind(std::forward<Function>(function), std::forward<Args>(args)...));
        task_ = SDL_CreateThread(run, "gnash", body.get());
        if (!task_)
            throw std::system_error(std::make_error_code(std::errc::resource_unavailable_try_again));
        body.release();
    }

    Thread(Thread&& other) noexcept : task_(other.task_) { other.task_ = nullptr; }
    Thread& operator=(Thread&& other) noexcept
    {
        if (joinable()) std::terminate();
        task_ = other.task_;
        other.task_ = nullptr;
        return *this;
    }
    ~Thread() { if (joinable()) std::terminate(); }

    bool joinable() const noexcept { return task_ != nullptr; }
    id get_id() const noexcept { return task_ ? SDL_GetThreadID(task_) : 0; }
    void join()
    {
        if (!joinable())
            throw std::system_error(std::make_error_code(std::errc::invalid_argument));
        if (get_id() == SDL_ThreadID())
            throw std::system_error(std::make_error_code(std::errc::resource_deadlock_would_occur));
        SDL_WaitThread(task_, nullptr);
        task_ = nullptr;
    }

private:
    static int run(void* argument)
    {
        std::unique_ptr<std::function<void()>> body(static_cast<std::function<void()>*>(argument));
        try { (*body)(); }
        catch (...) { std::terminate(); }
        return 0;
    }

    SDL_Thread* task_ = nullptr;
};

inline Thread::id current_thread() noexcept { return SDL_ThreadID(); }

}
}
