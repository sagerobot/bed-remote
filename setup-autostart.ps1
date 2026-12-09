# Start Bed Remote by itself when you sign in to Windows.
#   .\setup-autostart.ps1          add it (no administrator needed)
#   .\setup-autostart.ps1 -Remove  stop it starting by itself
# It puts a shortcut in your Startup folder (Win+R, shell:startup to see it).
param([switch]$Remove)

$startup = [Environment]::GetFolderPath("Startup")
$link = Join-Path $startup "Bed Remote.lnk"

if ($Remove) {
    if (Test-Path $link) { Remove-Item $link; "Bed Remote will no longer start by itself." }
    else { "Bed Remote wasn't set to start by itself." }
    return
}

$pythonw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
if (-not $pythonw) { throw "Can't find pythonw. Is Python installed and on PATH?" }
$folder = $PSScriptRoot

$shell = New-Object -ComObject WScript.Shell
$s = $shell.CreateShortcut($link)
$s.TargetPath = $pythonw
$s.Arguments = "`"$folder\tray.pyw`""
$s.WorkingDirectory = $folder
$s.Description = "Bed Remote: control YouTube on this PC from your phone"
$s.Save()
"Bed Remote will start by itself when you sign in to Windows."
"Shortcut: $link"
