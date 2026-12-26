#!/usr/bin/env bash
set -euo pipefail

root=$1
output="$root/build/libstdcxx"
src="$root/build/deps/gcc-15.2.0/libstdc++-v3"
toolchain=$(cygpath -u "${H1_GNU_BIN:-$root/.tools/toolchain/bin}")
export PATH="$toolchain:/usr/bin:/ucrt64/bin:$PATH"
export H1_LIBC=musl CONFIG_SHELL=/usr/bin/bash
export CC=mipsel-none-elf-gcc CXX=mipsel-none-elf-g++ AR=mipsel-none-elf-ar RANLIB=mipsel-none-elf-ranlib
export AS=mipsel-none-elf-as LD=mipsel-none-elf-ld NM=mipsel-none-elf-nm
export MSYS2_ARG_CONV_EXCL='--host=;--build=;--target='
musl="$root/build/deps/musl-1.2.5"
export CFLAGS="-EL -march=mips32 -mabi=32 -msoft-float -mno-abicalls -G0 -fno-pic -Os -ffunction-sections -fdata-sections -D_GNU_SOURCE -D_POSIX_C_SOURCE=200809L -I$root/build/platform/generated/include -I$musl/arch/mips -I$musl/arch/generic -I$musl/include"
export CXXFLAGS="$CFLAGS" CPPFLAGS="$CFLAGS"
export ac_cv_func_fcntl=no ac_cv_func_getexecname=no lt_cv_dlopen=no
export ac_cv_func_shl_load=no ac_cv_lib_dld_shl_load=no ac_cv_func_dlopen=no
export ac_cv_lib_dl_dlopen=no ac_cv_lib_svld_dlopen=no ac_cv_lib_dld_dld_link=no

mkdir -p "$output"
cd "$output"
if [[ ! -f Makefile ]]; then
    "$src/configure" --cache-file=config.cache --host=mipsel-none-elf --build=x86_64-w64-mingw32 \
        --prefix="$output/install" --disable-multilib --disable-shared --disable-nls --disable-symvers \
        --disable-maintainer-mode --disable-libstdcxx-pch --disable-libstdcxx-threads \
        --disable-libstdcxx-time --disable-libstdcxx-filesystem-ts --disable-libstdcxx-backtrace \
        --disable-libstdcxx-verbose --enable-hosted-libstdcxx --enable-clocale=generic \
        --enable-cstdio=stdio --with-newlib > configure-output.log 2>&1 ||
        { tail -n 60 configure-output.log; exit 1; }
fi
for header in ctype_base.h ctype_inline.h os_defines.h; do
    cp -f "$src/config/os/generic/$header" "include/mipsel-none-elf/bits/$header"
done
make -j4 > make-output.log 2>&1 || { tail -n 80 make-output.log; exit 1; }
make install > install-output.log 2>&1 || { tail -n 60 install-output.log; exit 1; }
