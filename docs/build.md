# 构建与依赖

构建使用 `sdk/` 中的固定版本，提交为 `c3e72d49286d153b332aa94883df4fb5a9cd062c`。该版本包含 H1 V1.41 的电源轮询处理和系统确认框常量。 [SDK 源码](https://github.com/HelloClyde/bbk-h1-bda-sdk/tree/c3e72d49286d153b332aa94883df4fb5a9cd062c)

在 PowerShell 7.4 或更新版本运行 `pwsh -File build.ps1`。MSYS2 需要 Make 和基础命令行工具。默认工具链是固定 SHA-256 的 GNU 15.2.0 Windows MIPS 工具链。构建阶段依次为源码下载和校验、H1 musl / libstdc++、平台运行库、Gnash 原生对象、BDA 链接校验和安装包。 [工具链安装](../tools/install_toolchain.py) [源码锁定](../vendor/dependencies.json)

用 `H1_GNU_BIN` 选择同版本工具链。若自行构建了匹配的 MIPS32 little-endian O32 soft-float H1 musl C++ 运行库，可将 `H1_LIBSTDCXX` 指向含 `include/c++/15.2.0`、`lib/libstdc++.a`、`lib/libsupc++.a` 的目录。

每次完整构建在 `dist/` 生成 `FLASH.bda`、`FLASH-H1.zip` 和 `SHA256SUMS.txt`。标题应为 FLASH，原生大程序头版本应为 `0x01008102`。旧普通 BDA 校验器会对此版本给出已知警告，其他校验错误会使打包失败。
