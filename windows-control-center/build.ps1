param([ValidatePattern('^dist(?:-[A-Za-z0-9]+)*$')][string]$DistDirectory)
$ErrorActionPreference = 'Stop'
$releaseSource = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'ReleaseVersion.cs') -Raw
if ($releaseSource -notmatch 'Current = "(\d+\.\d+\.\d+)";') { throw 'Invalid TAYA release version' }
$releaseVersion = $Matches[1]
if (!$DistDirectory) { $DistDirectory = 'dist-' + $releaseVersion.Replace('.','-') }
$workspace = Split-Path -Parent $PSScriptRoot
$fly = Join-Path $workspace 'neural-trader'
$distRoot = Join-Path $fly $DistDirectory
$output = Join-Path $distRoot 'TAYAControlCenter'
$occupied = Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($output+'\',[StringComparison]::OrdinalIgnoreCase) }
if($occupied) { throw 'This bundle is running. Choose a separate DistDirectory to stage the update.' }
Set-Location -LiteralPath $fly
& (Join-Path $fly '.venv\Scripts\python.exe') -m PyInstaller (Join-Path $fly 'FlyNeuralTrader.spec') --noconfirm --log-level WARN --distpath $distRoot --workpath (Join-Path $fly ('build-'+$DistDirectory))
if ($LASTEXITCODE -ne 0) { throw 'Python worker build failed' }
Set-Location -LiteralPath $PSScriptRoot
& 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe' /nologo /target:winexe /main:Unified.Program "/out:$output\TAYAControlCenter.exe" /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll /reference:System.Management.dll /reference:System.Security.dll .\Unified.cs .\ReleaseVersion.cs .\MiningControl.cs .\LaptopBridge.cs .\MinerRuntime.cs .\ColabResearch.cs
if ($LASTEXITCODE -ne 0) { throw 'Native control center build failed' }
$builtExe = Get-Item -LiteralPath (Join-Path $output 'TAYAControlCenter.exe')
if ($builtExe.VersionInfo.ProductVersion -ne $releaseVersion) { throw 'Packaged release version mismatch' }
$observationFile = Join-Path $fly 'runs\bigone-dual-live\observation-baseline.json'
if (Test-Path -LiteralPath $observationFile) {
    $observation = Get-Content -LiteralPath $observationFile -Raw | ConvertFrom-Json
    $marker = [ordered]@{
        time = [double]$observation.time
        equity_usdt = [decimal]$observation.equity_usdt
        capital_basis_usdt = [decimal]$observation.capital_basis_usdt
        capital_epoch = [int]$observation.capital_epoch
    }
    $dashboardJs = Join-Path $output '_internal\dashboard\app.js'
    $script = Get-Content -LiteralPath $dashboardJs -Raw
    $initializer = 'const liveObservation=' + ($marker | ConvertTo-Json -Compress) + ';'
    [IO.File]::WriteAllText($dashboardJs,$script.Replace('const liveObservation=null;',$initializer))
}
[IO.File]::WriteAllText((Join-Path $output 'app-home.json'),(@{home=$fly}|ConvertTo-Json),[Text.UTF8Encoding]::new($false))
$legacy = Join-Path ([Environment]::GetFolderPath('Desktop')) 'MiningControl'
Copy-Item -LiteralPath (Join-Path $legacy 'node.exe') -Destination $output
New-Item -ItemType Directory -Path (Join-Path $output 'miner'),(Join-Path $output 'gateway') -Force | Out-Null
foreach($name in @('wildrig.exe','license.txt','readme.txt','help.txt')) { Copy-Item -LiteralPath (Join-Path $legacy "miner\$name") -Destination (Join-Path $output 'miner') }
$gateway = Join-Path $workspace 'nas-gateway'
foreach($name in @('control-relay.mjs','log-recovery.mjs','signed-connector.mjs','fly-bridge.mjs')) { Copy-Item -LiteralPath (Join-Path $gateway $name) -Destination (Join-Path $output 'gateway') }
& (Join-Path $output 'node.exe') (Join-Path $PSScriptRoot 'verify-bundle.mjs') $output
if ($LASTEXITCODE -ne 0) { throw 'Packaged service module dependency check failed' }
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README.md') -Destination (Join-Path $output 'README.md')
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'strategies') -Destination $output -Recurse -Force
Write-Output (Join-Path $output 'TAYAControlCenter.exe')
