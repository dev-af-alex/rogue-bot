# Build the C API and CLI without URL fetching, archive downloads or training tools.
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
Set-Location $project
$revision = '27c5bb0a5135fc82649f2634cf0488342fd3b058'
$root = Join-Path $project 'build/vcpkg'
$target = Join-Path $project 'build/ocr'
$triplet = 'x64-windows'
function Run-Native($program, [string[]]$arguments) {
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw "$program exited with $LASTEXITCODE" }
}
if (!(Test-Path "$root/.git")) {
    Run-Native git @('init', $root)
}
Run-Native git @('-C', $root, 'fetch', '--depth=1', 'https://github.com/microsoft/vcpkg.git', $revision)
Run-Native git @('-C', $root, 'checkout', '--detach', $revision)
Run-Native "$root/bootstrap-vcpkg.bat" @('-disableMetrics')
Run-Native "$root/vcpkg.exe" @('install', "tesseract[core]:$triplet", '--classic', "--vcpkg-root=$root")
$installed = Join-Path $root "installed/$triplet"
New-Item -ItemType Directory -Force -Path "$target/licenses" | Out-Null
Copy-Item "$installed/tools/tesseract/tesseract.exe" "$target/tesseract.exe"
# The pinned vcpkg build supplies the engine and its runtime dependencies.
Copy-Item "$installed/bin/*.dll" -Destination $target -Force
if (!(Test-Path "$target/*tesseract*.dll")) { throw "Tesseract DLL missing" }

Get-ChildItem "$installed/share" -Directory | ForEach-Object {
    if (Test-Path "$($_.FullName)/copyright") {
        Copy-Item "$($_.FullName)/copyright" "$target/licenses/$($_.Name).txt"
    }
}
Run-Native "$target/tesseract.exe" @('--version')
