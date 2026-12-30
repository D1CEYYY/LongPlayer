# Installs LongPlayer for the current user: libraries, program folder, desktop shortcut, "Open with" entry.
param([string]$Folder = (Join-Path $env:USERPROFILE 'LongPlayer'), [switch]$NoShortcuts)
$ErrorActionPreference = 'Stop'
$src = Join-Path $PSScriptRoot 'LongPlayer'
$dst = $Folder
if ((Test-Path $dst) -and -not (Test-Path "$dst\player.py")) { throw "Folder $dst already exists and is not LongPlayer" }

# Python 3.12, the same places Launcher.cs looks in
$python = $null
foreach ($root in 'HKCU:', 'HKLM:') {
    $key = Get-Item "$root\Software\Python\PythonCore\3.12\InstallPath" -ErrorAction SilentlyContinue
    if (-not $python -and $key -and $key.GetValue('')) { $python = Join-Path $key.GetValue('') 'python.exe' }
}
if (-not $python -or -not (Test-Path $python)) { $python = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" }
if (-not (Test-Path $python)) { throw 'Python 3.12 not found. Get it from https://www.python.org/downloads/windows/' }

New-Item -ItemType Directory -Force $dst | Out-Null
Copy-Item "$src\*" $dst -Recurse -Force

function Add-Packages($name, $marker, $list) {
    $dir = Join-Path $dst $name
    if (Test-Path "$dir\$marker") { "$name : already installed"; return }
    "$name : downloading..."
    & $python -m pip install --disable-pip-version-check --no-warn-script-location --no-deps --only-binary=:all: --target $dir @list
    if ($LASTEXITCODE) { throw "pip could not install $name" }
}
Add-Packages 'libs' 'PyQt6' @('PyQt6==6.12.2', 'PyQt6-Qt6==6.12.1', 'PyQt6-sip==13.13.2', 'imageio-ffmpeg==0.8.2', 'segno==1.6.6')
Add-Packages 'downloader' 'yt_dlp' @('yt-dlp==2026.12.12', 'yt-dlp-ejs==0.9.0')

# LongPlayer.exe is a tiny launcher, built here from Launcher.cs by the compiler that ships with Windows
$exe = "$dst\LongPlayer.exe"
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /codepage:65001 /target:winexe "/win32icon:$dst\LongPlayer.ico" "/out:$exe" "$dst\Launcher.cs"
if ($LASTEXITCODE) { throw 'Could not build LongPlayer.exe' }
if ($NoShortcuts) { "INSTALLED $dst"; return }

$desktop = [Environment]::GetFolderPath('Desktop')
$link = (New-Object -ComObject WScript.Shell).CreateShortcut("$desktop\LongPlayer.lnk")
$link.TargetPath = $exe
$link.WorkingDirectory = $dst
$link.IconLocation = "$dst\LongPlayer.ico,0"
$link.Save()

$classes = 'HKCU:\Software\Classes'
$app = "$classes\Applications\LongPlayer.exe"
New-Item "$app\shell\open\command" -Force | Out-Null
Set-ItemProperty $app FriendlyAppName 'LongPlayer'
Set-ItemProperty "$app\shell\open\command" '(default)' "`"$exe`" `"%1`""
New-Item "$app\DefaultIcon" -Force | Out-Null
Set-ItemProperty "$app\DefaultIcon" '(default)' "$dst\LongPlayer.ico,0"
New-Item "$app\SupportedTypes" -Force | Out-Null
foreach ($e in '.mp4','.mkv','.avi','.mov','.webm','.m4v','.ts','.m2ts','.mts','.wmv','.flv','.mpg','.mpeg','.3gp','.vob') {
    Set-ItemProperty "$app\SupportedTypes" $e ''
    New-Item "$classes\$e\OpenWithList\LongPlayer.exe" -Force | Out-Null
}
Add-Type -Namespace LP -Name Shell -MemberDefinition '[DllImport("shell32.dll")] public static extern void SHChangeNotify(int e, uint f, IntPtr a, IntPtr b);'
[LP.Shell]::SHChangeNotify(0x08000000, 0, [IntPtr]::Zero, [IntPtr]::Zero)
"INSTALLED $dst | $desktop\LongPlayer.lnk"
