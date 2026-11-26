# Portable Python bootstrap for Windows.
# Downloads the official embeddable Python 3.12, enables pip/site-packages and
# installs the project requirements into .runtime.  It is used by start.bat only
# when no usable system Python / .venv exists.
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Root = Split-Path -Parent $PSScriptRoot
$Runtime = Join-Path $Root ".runtime"
$PyDir = Join-Path $Runtime "python"
$PyExe = Join-Path $PyDir "python.exe"
$Ready = Join-Path $Runtime ".abi-ready"
$Version = "3.12.10"

if (Test-Path $Ready) {
    Write-Host "[ABI] Portable Python already prepared."
    exit 0
}

if (-not (Test-Path $PyExe)) {
    New-Item -ItemType Directory -Force -Path $Runtime | Out-Null
    $zip = Join-Path $Runtime "python-embed.zip"
    $url = "https://www.python.org/ftp/python/$Version/python-$Version-embed-amd64.zip"
    Write-Host "[ABI] Downloading Python $Version (portable, ~11 MB)..."
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing -TimeoutSec 180
    Expand-Archive -Path $zip -DestinationPath $PyDir -Force
    Remove-Item $zip -Force

    $pth = Get-ChildItem -Path $PyDir -Filter "python*._pth" | Select-Object -First 1
    if (-not $pth) { throw "python._pth not found in portable Python." }
    $lines = Get-Content $pth.FullName
    $lines = $lines | ForEach-Object {
        if ($_ -eq "#import site") { "import site" } else { $_ }
    }
    if ($lines -notcontains "Lib\site-packages") {
        $lines = @("Lib\site-packages") + $lines
    }
    Set-Content -Path $pth.FullName -Value $lines -Encoding ASCII

    $getPip = Join-Path $Runtime "get-pip.py"
    Write-Host "[ABI] Installing pip..."
    Invoke-WebRequest -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $getPip -UseBasicParsing -TimeoutSec 120
    & $PyExe $getPip --no-warn-script-location
    if ($LASTEXITCODE -ne 0) { throw "get-pip failed." }
    Remove-Item $getPip -Force
}

Write-Host "[ABI] Installing Python packages (numpy, scipy, soundfile, flask, proc-tap)..."
& $PyExe -m pip install --upgrade pip --disable-pip-version-check
if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed." }
& $PyExe -m pip install --disable-pip-version-check --no-warn-script-location -r (Join-Path $Root "requirements.txt") -r (Join-Path $Root "requirements-local.txt")
if ($LASTEXITCODE -ne 0) { throw "pip install failed." }

"ready" | Set-Content -Path $Ready -Encoding ASCII
Write-Host "[ABI] Portable Python is ready."
exit 0
