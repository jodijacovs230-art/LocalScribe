param(
    # auto: use the CUDA 12.6 build when an NVIDIA GPU with compute capability 5.0-9.0 is
    # found, otherwise the CPU build. cuda / cpu force a choice.
    [ValidateSet("auto", "cuda", "cpu")]
    [string]$Device = "auto"
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# Tested PyTorch set. 2.14.x is the last release with prebuilt Maxwell/Pascal/Volta
# kernels (cu126 only); CUDA 13 builds start at Turing (sm_75) and need driver 580+.
# Do not move to a newer CUDA index without re-running the README smoke tests.
$TorchVersion = "2.14.1"
$TorchaudioVersion = "2.11.0"

$pythonCommand = Get-Command python -ErrorAction SilentlyContinue
if (-not $pythonCommand) {
    throw "Python was not found. Install 64-bit Python 3.11 from https://www.python.org/downloads/ and enable 'Add python.exe to PATH'."
}
$python = $pythonCommand.Source
& $python -c "import sys; raise SystemExit(0 if (3, 10) <= sys.version_info[:2] < (3, 13) else 1)"
if ($LASTEXITCODE -ne 0) {
    throw "LocalScribe requires 64-bit Python 3.10, 3.11, or 3.12. Python 3.11 is recommended."
}

if ($Device -eq "auto") {
    $Device = "cpu"
    $smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if ($smi) {
        $capability = (& $smi.Source --query-gpu=compute_cap --format=csv,noheader 2>$null | Select-Object -First 1)
        if ($capability -and [double]::TryParse($capability.Trim(), [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$null)) {
            $value = [double]::Parse($capability.Trim(), [Globalization.CultureInfo]::InvariantCulture)
            if ($value -ge 5.0 -and $value -lt 10.0) { $Device = "cuda" }
            else { Write-Warning "GPU compute capability $value is not covered by the tested CUDA 12.6 build; installing the CPU build." }
        }
    }
}
$variant = if ($Device -eq "cuda") { "cu126" } else { "cpu" }
$torchIndex = "https://download.pytorch.org/whl/$variant"
Write-Host "Selected PyTorch build: $TorchVersion+$variant"

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "Creating an isolated Python environment in .venv (your global Python is not changed)..."
    & $python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Could not create the virtual environment." }
}

& $venvPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "Could not upgrade pip in the virtual environment." }
Write-Host "Installing PyTorch from $torchIndex ..."
& $venvPython -m pip install "torch==$TorchVersion+$variant" "torchaudio==$TorchaudioVersion+$variant" --index-url $torchIndex
if ($LASTEXITCODE -ne 0) { throw "PyTorch installation failed. Review the pip error above." }
Write-Host "Installing the locked Whisper/speaker/UI dependencies from PyPI..."
& $venvPython -m pip install -r requirements-lock.txt
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed. Review the pip error above." }
& $venvPython -m pip install --no-deps .
if ($LASTEXITCODE -ne 0) { throw "LocalScribe installation failed." }
& $venvPython -m pip check
if ($LASTEXITCODE -ne 0) { throw "The installed dependencies are inconsistent." }

Write-Host "Checking the inference stack..."
& $venvPython -c @'
import torch, torchaudio, whisper, speechbrain
print('torch', torch.__version__, '| torchaudio', torchaudio.__version__, '| speechbrain', speechbrain.__version__)
if torch.cuda.is_available():
    major, minor = torch.cuda.get_device_capability(0)
    print('GPU:', torch.cuda.get_device_name(0), 'sm_%d%d' % (major, minor), '| kernels:', ', '.join(torch.cuda.get_arch_list()))
    (torch.ones(8, device='cuda') * 2).sum().item()
    print('CUDA kernel test passed.')
else:
    print('Running on CPU.')
'@
if ($LASTEXITCODE -ne 0) { throw "The inference stack did not pass its smoke test." }

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Warning "FFmpeg is not on PATH. Run 'winget install --id Gyan.FFmpeg -e', then open a new terminal."
}
if (-not (Get-Command ffprobe -ErrorAction SilentlyContinue)) {
    Write-Warning "FFprobe is not on PATH. It is normally included with FFmpeg."
}

Write-Host ""
Write-Host "Setup complete. Start LocalScribe with .\run_localscribe.cmd (it uses .venv automatically)."
Write-Host "To roll back, delete the .venv folder; the launchers then use your global Python again."
Write-Host "Optional desktop shortcut: powershell -ExecutionPolicy Bypass -File .\create_shortcut.ps1"
