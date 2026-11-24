# Uses REA's dedicated runtime; does not change the system Node.js installation.
$reaRuntime = 'C:\Users\admin\.local\share\rea-runtime\node_modules\node\bin\node.exe'
$reaLauncher = 'C:\Users\admin\.local\share\rea-runtime\node_modules\rea-agents\scripts\rea.mjs'
if (!(Test-Path -LiteralPath $reaRuntime) -or !(Test-Path -LiteralPath $reaLauncher)) {
    throw 'REA 安装目录缺失，请检查 README.md 中的安装记录。'
}
& $reaRuntime $reaLauncher @args
exit $LASTEXITCODE
