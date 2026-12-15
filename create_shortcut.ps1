$ErrorActionPreference = "Stop"
$project = $PSScriptRoot
$venvPythonw = Join-Path $project ".venv\Scripts\pythonw.exe"
if (Test-Path $venvPythonw) {
    $pythonw = $venvPythonw
} else {
    $python = (Get-Command python -ErrorAction Stop).Source
    $pythonw = Join-Path (Split-Path $python) "pythonw.exe"
}
if (-not (Test-Path $pythonw)) {
    throw "pythonw.exe was not found. Run setup_localscribe.ps1 first."
}
$desktop = [Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktop "LocalScribe.lnk"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = "-m localscribe"
$shortcut.WorkingDirectory = $project
$shortcut.Description = "Private full-duration Whisper transcription with Excel comparison"
$icon = Join-Path $project "assets\localscribe.ico"
$shortcut.IconLocation = if (Test-Path $icon) { "$icon,0" } else { "$pythonw,0" }
$shortcut.WindowStyle = 1
$shortcut.Save()
Write-Host "Desktop shortcut created: $shortcutPath"
