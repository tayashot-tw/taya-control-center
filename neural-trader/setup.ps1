$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$uvCommand = Get-Command uv -ErrorAction SilentlyContinue
$uvPath = if ($uvCommand) { $uvCommand.Source } else { Join-Path $PSScriptRoot '.tools/uv.exe' }
if (-not (Test-Path -LiteralPath $uvPath)) {
    throw '請先安裝 uv：https://docs.astral.sh/uv/getting-started/installation/，重新開啟 PowerShell 後執行本腳本。'
}
& $uvPath venv --python 3.12 .venv --allow-existing
if ($LASTEXITCODE) { throw '建立 Python 環境失敗' }
& $uvPath pip install --python .venv/Scripts/python.exe 'torch>=2.7,<3' --index-url https://download.pytorch.org/whl/cu128
if ($LASTEXITCODE) { throw '安裝 CUDA PyTorch 失敗' }
& $uvPath pip install --python .venv/Scripts/python.exe -r requirements.txt
if ($LASTEXITCODE) { throw '安裝相依套件失敗' }
& .venv/Scripts/python.exe fly_crypto.py doctor
if ($LASTEXITCODE) { throw 'GPU 檢查失敗' }
