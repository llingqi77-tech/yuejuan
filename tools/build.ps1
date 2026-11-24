$ErrorActionPreference = 'Stop'
$buildRoot = Split-Path -Parent $PSScriptRoot
$buildPython = Join-Path $buildRoot '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $buildPython)) {
    throw '缺少项目虚拟环境。请先在项目目录执行 python -m venv .venv 并安装 requirements.txt 与 pyinstaller。'
}
Push-Location $buildRoot
try {
    & $buildPython -m unittest discover -s tests -v
    if ($LASTEXITCODE -ne 0) { throw '测试未通过，停止打包。' }
    & $buildPython -m replica.app --smoke
    if ($LASTEXITCODE -ne 0) { throw '界面启动检查未通过，停止打包。' }
    & $buildPython -m PyInstaller --onefile --windowed --name '阅卷工作台' --paths $buildRoot --distpath dist --workpath build launch.pyw
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 打包失败。' }
    Write-Output (Join-Path $buildRoot 'dist\阅卷工作台.exe')
} finally {
    Pop-Location
}
