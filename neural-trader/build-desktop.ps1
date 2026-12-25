$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
& "$PSScriptRoot\.venv\Scripts\python.exe" -m PyInstaller "$PSScriptRoot\FlyNeuralTrader.spec" --noconfirm
if ($LASTEXITCODE -ne 0) { throw 'EXE 封裝失敗' }
$config = @{ home = $PSScriptRoot } | ConvertTo-Json
[System.IO.File]::WriteAllText((Join-Path $PSScriptRoot 'dist\FlyNeuralTrader\app-home.json'), $config, [System.Text.UTF8Encoding]::new($false))
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'DESKTOP_README.md') -Destination (Join-Path $PSScriptRoot 'dist\FlyNeuralTrader\使用說明.md')
Write-Output (Join-Path $PSScriptRoot 'dist\FlyNeuralTrader\FlyNeuralTrader.exe')
