#requires -Version 5.1
<#
Run on the processor in a regular Windows PowerShell window. Pair installs
the helper for this user and opens Edge. Only -StartAtLogon adds a shortcut.
#>
[CmdletBinding()]
param(
    [ValidateSet('Pair','Update','Start','Stop','Remove')]
    [string]$Action = 'Pair',
    [switch]$StartAtLogon,
    [ValidatePattern('^(main|[0-9a-fA-F]{40})$')]
    [string]$SourceRef = 'main',
    [string]$SourceDirectory = ''
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$Principal = New-Object Security.Principal.WindowsPrincipal($Identity)
if ($Identity.IsSystem -or $Principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Open Windows PowerShell normally, without Run as administrator, under the account that will sign in to Edge.'
}
if ($StartAtLogon -and $Action -notin @('Pair','Start')) { throw 'Use -StartAtLogon with Pair or Start.' }
$Root = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'VisionVortex'
$EnvDir = Join-Path $Root 'venv'
$Python = Join-Path $EnvDir 'Scripts\python.exe'
$Pythonw = Join-Path $EnvDir 'Scripts\pythonw.exe'
$Agent = Join-Path $Root 'vortex_profile_agent.py'
$ServeArgs = '"' + $Agent + '" serve'
$StopFile = Join-Path $Root 'stop.request'
$Startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'Vision Vortex browser.lnk'

function Get-VortexHelper {
    $Pattern = '(?:^|\s)"?' + [regex]::Escape($Agent) + '"?\s+serve\s*$'
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object {
        $_.CommandLine -match $Pattern -and
        (Invoke-CimMethod -InputObject $_ -MethodName GetOwnerSid).Sid -eq $Identity.User.Value
    }
}

function Stop-VortexHelper {
    # Let the helper close its own browser context before touching its files.
    if (Get-VortexHelper) {
        try {
            [IO.File]::WriteAllText($StopFile, '')
            $Until = [DateTime]::UtcNow.AddSeconds(75)
            while (Get-VortexHelper) {
                if ([DateTime]::UtcNow -gt $Until) { throw 'Vortex is still busy. Wait for playback to finish and retry.' }
                Start-Sleep -Milliseconds 500
            }
        } finally { Remove-Item -LiteralPath $StopFile -Force -ErrorAction SilentlyContinue }
    }
}

function Install-VortexHelper {
    if (-not (Test-Path -LiteralPath $Python)) {
        $Hint = 'Install Python 3.13 for this user from python.org with pip and the launcher, then reopen Windows PowerShell and retry.'
        if (Get-Command py.exe -ErrorAction SilentlyContinue) { & py.exe -3 -I -m venv $EnvDir }
        elseif (Get-Command python.exe -ErrorAction SilentlyContinue) { & python.exe -I -m venv $EnvDir }
        else { throw $Hint }
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $Pythonw)) { throw $Hint }
    }
    & $Python -I -m pip --isolated install --disable-pip-version-check --only-binary=:all: --index-url https://pypi.org/simple 'playwright==1.66.1'
    if ($LASTEXITCODE -ne 0) { throw 'Could not install Playwright. Check your network and Python installation.' }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $Stage = Join-Path $Root ([Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $Stage | Out-Null
    try {
        $Files = @('vortex_profile_agent.py','vortex_meta.py','vortex_browser.py')
        foreach ($Name in $Files) {
            $Path = Join-Path $Stage $Name
            if ($SourceDirectory) {
                $SourceFile = Join-Path $SourceDirectory $Name
                if (-not (Test-Path -LiteralPath $SourceFile -PathType Leaf)) { throw "Packaged helper source is incomplete: $Name" }
                if ((Get-Item -LiteralPath $SourceFile -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Refusing linked source: $Name" }
                Copy-Item -LiteralPath $SourceFile -Destination $Path
            } else {
                Invoke-WebRequest -Uri "https://raw.githubusercontent.com/JRDN-R/vision/$SourceRef/vision-pc/$Name" -UseBasicParsing -OutFile $Path -TimeoutSec 60
            }
            & $Python -I -m py_compile $Path
            if ($LASTEXITCODE -ne 0) { throw "Could not validate $Name." }
        }
        foreach ($Name in $Files) { Move-Item -LiteralPath (Join-Path $Stage $Name) -Destination (Join-Path $Root $Name) -Force }
    } finally { Remove-Item -LiteralPath $Stage -Recurse -Force }
}

New-Item -ItemType Directory -Path $Root -Force | Out-Null
if ((Get-Item -LiteralPath $Root -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Choose a local Windows profile without a linked Vortex folder.' }
$Lock = [IO.File]::Open((Join-Path $Root 'setup.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
try {
    if ($Action -eq 'Stop') {
        Stop-VortexHelper
        Remove-Item -LiteralPath $Startup -ErrorAction SilentlyContinue
        Write-Host 'Vortex browser stopped. Run Start -StartAtLogon to restore automatic startup.'
        return
    }
    if ($Action -ne 'Start') { Stop-VortexHelper }
    if ($Action -in @('Pair','Update')) { Install-VortexHelper }
    if (-not (Test-Path -LiteralPath $Agent) -or -not (Test-Path -LiteralPath $Pythonw)) { throw 'Run Connect-Vortex.ps1 -Action Pair first.' }
    if ($Action -eq 'Remove') {
        & $Python $Agent forget
        if ($LASTEXITCODE -ne 0) { throw 'Removal did not complete. The browser helper is stopped.' }
        Write-Host 'Run Connect-Vortex.ps1 -Action Start to resume any remaining connections.'
        return
    }
    if ($Action -eq 'Pair') {
        & $Python $Agent pair
        if ($LASTEXITCODE -ne 0) { throw 'Pairing did not complete. Retry with a fresh code or run -Action Start to resume existing connections.' }
    }
    if (-not (Get-VortexHelper)) {
        Remove-Item -LiteralPath $StopFile -Force -ErrorAction SilentlyContinue
        $Process = Start-Process -FilePath $Pythonw -ArgumentList $ServeArgs -WorkingDirectory $Root -PassThru
        if ($Process.WaitForExit(1500)) { throw 'The helper exited. Check that pairing completed, then retry.' }
    }
    if ($StartAtLogon) {
        $Shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($Startup)
        $Shortcut.TargetPath = $Pythonw
        $Shortcut.Arguments = $ServeArgs
        $Shortcut.WorkingDirectory = $Root
        $Shortcut.Save()
    }
    Write-Host 'Vortex browser is running under this Windows account. Keep this user signed in.'
} finally { $Lock.Dispose() }
