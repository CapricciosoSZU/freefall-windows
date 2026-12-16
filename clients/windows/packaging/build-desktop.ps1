# Build the portable x64 desktop client locally, with no install or upload.
[CmdletBinding()]
param([string]$Python)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..\..')).Path
if (-not $Python) { $Python = Join-Path $root '.venv\Scripts\python.exe' }
$Python = (Get-Command $Python -CommandType Application).Source
Push-Location -LiteralPath $root
try {
    & $Python -c "import sys,platform,tkinter,PyInstaller; assert sys.platform == 'win32' and platform.machine() == 'AMD64' and PyInstaller.__version__ == '6.22.3'"
    if ($LASTEXITCODE) { throw 'Use x64 Windows Python with Tk and desktop-build.txt installed.' }
    & $Python -m PyInstaller --noconfirm --workpath build\desktop --distpath dist\windows clients\windows\packaging\Desktop.spec
    if ($LASTEXITCODE) { throw 'Desktop build failed.' }

    $out = Join-Path $root 'dist\windows'
    $app = Join-Path $out 'Freefall'
    Copy-Item -LiteralPath 'LICENSE', 'clients\windows\DESKTOP.md' -Destination $app
    $process = Start-Process -FilePath (Join-Path $app 'Freefall.exe') -ArgumentList '--self-test' -WindowStyle Hidden -PassThru
    if (-not $process.WaitForExit(45000) -or $process.ExitCode -ne 0) {
        throw "Desktop self-test failed. Check PID $($process.Id)."
    }

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = Join-Path $out 'Freefall-Windows-x64.zip'
    $staging = Join-Path $out ([IO.Path]::GetRandomFileName())
    [IO.Compression.ZipFile]::CreateFromDirectory($app, $staging, [IO.Compression.CompressionLevel]::Optimal, $true)
    Move-Item -LiteralPath $staging -Destination $archive -Force
    $hash = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  Freefall-Windows-x64.zip" | Set-Content -LiteralPath "$archive.sha256" -Encoding ascii
    Write-Output "$archive   SHA256 $hash"
} finally {
    Pop-Location
}
