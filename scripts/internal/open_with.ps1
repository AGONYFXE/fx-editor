# Lists FX Editor under "Open with" for video files, for this Windows
# user only. It never changes which app opens a file by default.
param([switch]$Remove, [string]$Classes = 'HKCU:\Software\Classes')
$ErrorActionPreference = 'Stop'
$types = '.mp4', '.mkv', '.mov', '.avi', '.webm', '.wmv', '.flv', '.m4v'
$name = 'VideoPlayer.Video'  # stays, so that the earlier entry is replaced
$app = Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'dist\FXEditor\FXEditor.exe'

if ($Remove) {
    foreach ($type in $types) {
        $list = "$Classes\$type\OpenWithProgids"
        if (Test-Path $list) { Remove-ItemProperty -Path $list -Name $name -ErrorAction SilentlyContinue }
    }
    if (Test-Path "$Classes\$name") { Remove-Item "$Classes\$name" -Recurse }
    Write-Host 'FX Editor was removed from "Open with".'
    exit 0
}
if (-not (Test-Path -LiteralPath $app)) {
    Write-Host 'The app has not been built yet. Run build.bat first.'
    exit 1
}
function Set-Key($path, $value) {
    if (-not (Test-Path $path)) { New-Item $path -Force | Out-Null }
    if ($value) { Set-Item $path $value }
}
Set-Key "$Classes\$name" 'Video'
Set-Key "$Classes\$name\Application"
Set-ItemProperty "$Classes\$name\Application" ApplicationName 'FX Editor'
Set-Key "$Classes\$name\DefaultIcon" "`"$app`",0"
Set-Key "$Classes\$name\shell\open\command" "`"$app`" `"%1`""
foreach ($type in $types) {
    Set-Key "$Classes\$type\OpenWithProgids"
    Set-ItemProperty "$Classes\$type\OpenWithProgids" $name ''
}
Write-Host 'Done. Right-click a video and choose "Open with" to find FX Editor.'
