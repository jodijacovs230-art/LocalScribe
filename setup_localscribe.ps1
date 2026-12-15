$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$pythonCommand = Get-Command python -ErrorAction SilentlyContinue
if (-not $pythonCommand) {
    throw "Python was not found. Install 64-bit Python 3.11 from https://www.python.org/downloads/ and enable 'Add python.exe to PATH'."
}
$python = $pythonCommand.Source
& $python -c "import sys; raise SystemExit(0 if (3, 10) <= sys.version_info[:2] < (3, 13) else 1)"
if ($LASTEXITCODE -ne 0) {
    throw "LocalScribe 1.1 requires 64-bit Python 3.10, 3.11, or 3.12. Python 3.11 is recommended."
}

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "Creating an isolated Python environment in .venv..."
    & $python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Could not create the virtual environment." }
}

Write-Host "Installing LocalScribe and its pinned Whisper/speaker dependencies..."
& $venvPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "Could not upgrade pip in the virtual environment." }
& $venvPython -m pip install .
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed. Review the pip error above." }
& $venvPython -m pip check
if ($LASTEXITCODE -ne 0) { throw "The installed dependencies are inconsistent." }

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Warning "FFmpeg is not on PATH. Run 'winget install --id Gyan.FFmpeg -e', then open a new terminal."
}
if (-not (Get-Command ffprobe -ErrorAction SilentlyContinue)) {
    Write-Warning "FFprobe is not on PATH. It is normally included with FFmpeg."
}

Write-Host ""
Write-Host "Setup complete. Start LocalScribe with .\run_localscribe.cmd"
Write-Host "Optional desktop shortcut: powershell -ExecutionPolicy Bypass -File .\create_shortcut.ps1"
