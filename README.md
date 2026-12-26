# FLASH · 步步高 H1 / Y100

FLASH 是面向 H1 / Y100 V1.41 的独立本地 SWF 播放器。V200 基线将 Gnash 内嵌进 BDA，支持 AVM1（AS1 / AS2）、480×272 CPU 绘图、按键与触摸、本地音频和同名 SAV。

![H1 真机的 SWF 文件选择器](docs/images/h1-picker.png)

## 安装和使用

构建产物 `dist/FLASH-H1.zip` 内含 BDA 和字库。把解压得到的「应用」和 `FLASH` 目录合并到设备 A 盘根目录。

- 程序放在 `A:/应用/程序/FLASH.bda`。
- 字库放在 `A:/应用/数据/FLASH/FONT.BIN`。
- 运行日志和最后一次退出状态写入 `A:/FLASH/`。
- 从桌面打开 FLASH，选择本地 SWF。文件选择器默认打开 `A:/飞天动漫/`。
- 机身方向键、空格和回车可用于游戏。若 SWF 使用 SharedObject，存档与 SWF 同目录，扩展名为 `.sav`。
- 播放时按下退出键会暂停游戏和声音。松开后，H1 系统会询问「退出游戏吗？」。默认选中右边的「否」，按确认或再按一次退出键即可继续。要退出，按方向左选中「是」再确认。也可以直接点屏幕上的选项。文件选择器仍可直接取消。

## 从源码构建

开发构建使用 Windows、PowerShell 7.4+、Python 3.12 和 MSYS2 的 Bash、Make。构建脚本安装固定版本的 GNU MIPS 工具链、下载校验过的上游源码，并生成 BDA、安装包和 SHA-256 清单。

```powershell
git submodule update --init
python -m pip install -r requirements.txt
$env:H1_MSYS_BASH = "C:/msys64/usr/bin/bash.exe"
pwsh -File build.ps1
```

已安装工具链时可用 `H1_GNU_BIN` 指定其 `bin` 目录。已有匹配的 H1 musl / GNU 15.2 C++ 运行库时可用 `H1_LIBSTDCXX` 指定其安装根目录。SDK 和构建来源见 [构建说明](docs/build.md)，设备测试覆盖范围见 [验证记录](docs/verification.md)。

## 来源

引擎主要来自 [GNU Gnash](https://www.gnu.org/software/gnash/)，绘图使用 AGG，BDA 接口来自 [H1 BDA SDK](https://github.com/HelloClyde/bbk-h1-bda-sdk)。应用源代码受 GPL-3.0-or-later 约束，第三方组件各自保留许可。 [来源与许可](NOTICE.md)
