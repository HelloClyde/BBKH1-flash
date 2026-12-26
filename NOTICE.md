# 来源与许可

FLASH 的应用和移植代码采用 GPL-3.0-or-later。平台适配沿用同一工作区的 H1 C 运行时、输入和协作调度实现。许可证见 [LICENSE](LICENSE)。

- GNU Gnash 0.8.11 git20160608 和 AGG 2.5 使用固定 Debian 源码档，移植改动由 `tools/gnash_h1_sources.py` 应用。保留 [Gnash 许可](licenses/Gnash-COPYING) 和 [AGG 许可](licenses/AGG-COPYING)。
- Boost 1.62 头文件来自固定 Debian 开发包。libmad 0.16.5 用于 MP3 解码。 [Boost 许可](licenses/Boost-Debian-copyright.txt) [libmad 许可](licenses/libmad-COPYING) [依赖锁定](vendor/dependencies.json)
- H1 BDA SDK 采用 Apache-2.0。子模块固定到 `c3e72d49286d153b332aa94883df4fb5a9cd062c`，该提交包含 H1 V1.41 的电源轮询处理和系统确认框常量。 [固定提交](https://github.com/HelloClyde/bbk-h1-bda-sdk/commit/c3e72d49286d153b332aa94883df4fb5a9cd062c) [SDK 许可](licenses/H1-SDK-LICENSE)
- musl 1.2.5、zlib 1.3.1、libpng 1.6.43、TLSF 和 SDL2 头文件各自保留原文。This software is based in part on the work of the Independent JPEG Group. [许可证目录](licenses) [SDL 许可](platform/include/SDL2/SDL_copying.h) [TLSF 来源](vendor/tlsf/SOURCE.json)
- GNU 15.2.0 的 C++ 运行库采用 GPLv3 加 GCC Runtime Library Exception 3.1。 [运行库例外](licenses/GCC-COPYING.RUNTIME) [GCC 源码锁定](vendor/gcc-libstdcxx-upstream.json)
- `FONT.BIN` 与配套索引来自 GNU Unifont 16.0.04，按 SIL OFL-1.1 分发。 [字库来源](assets/font.json) [字体许可](licenses/Unifont-OFL-1.1.txt)
- 桌面图标由 GPT Image 生成。Flash 名称及相关标识权利归各自权利人。 [图标来源](assets/icon-design.md)
