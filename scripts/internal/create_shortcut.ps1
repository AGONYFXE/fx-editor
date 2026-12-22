# Puts an FX Editor shortcut on the desktop. It takes the place of the one from
# when the app was called Video Player. -OnlyReplace: does nothing without that.
param([string]$Folder = [Environment]::GetFolderPath('Desktop'), [switch]$OnlyReplace)
$ErrorActionPreference = 'Stop'
$dist = Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'dist'
$app = Join-Path $dist 'FXEditor\FXEditor.exe'
if (-not (Test-Path -LiteralPath $app)) {
    Write-Host 'The app has not been built yet. Run build.bat first.'
    exit 1
}
$shell = New-Object -ComObject WScript.Shell
$earlier = Join-Path $Folder 'Video Player.lnk'
$replace = (Test-Path -LiteralPath $earlier) -and
    $shell.CreateShortcut($earlier).TargetPath -eq (Join-Path $dist 'VideoPlayer\VideoPlayer.exe')
if ($OnlyReplace -and -not $replace) { exit 0 }
$shortcut = $shell.CreateShortcut((Join-Path $Folder 'FX Editor.lnk'))
$shortcut.TargetPath = $app
$shortcut.WorkingDirectory = Split-Path $app
$shortcut.IconLocation = "$app,0"
$shortcut.Description = 'FX Editor'
$shortcut.Save()
if ($replace) { Remove-Item -LiteralPath $earlier }
Write-Host "Shortcut made: $(Join-Path $Folder 'FX Editor.lnk')"
