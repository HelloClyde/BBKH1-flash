param([string]$Python = "python")

$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
Push-Location $PSScriptRoot
try {
    if (!$env:H1_GNU_BIN) {
        & $Python tools/install_toolchain.py
        $env:H1_GNU_BIN = Join-Path $PSScriptRoot ".tools/toolchain/bin"
    }
    if ($env:H1_LIBSTDCXX) {
        & $Python tools/prepare_dependencies.py
    } else {
        & $Python tools/prepare_dependencies.py --gcc-source
        & $Python tools/build_libstdcxx.py
    }
    & $Python tools/h1_platform.py
    & $Python tools/build_h1_gnash.py --optimize-avm1 --jobs 6
    & $Python tools/link_h1_gnash_diagnostic.py --trace-heap-failure --reuse-aligned-heap-gaps --reserve-bda-heap --output build/player
    & $Python tools/package_flash.py
} finally {
    Pop-Location
}
