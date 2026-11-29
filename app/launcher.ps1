# Race Engineer launcher.
# First start: sets up a private copy of Python inside this folder (one time, ~1 minute,
# no admin rights, nothing else on your PC is changed). After that it just starts the app.
param([switch]$Quiet, [Parameter(ValueFromRemainingArguments = $true)] $AppArgs)

$ErrorActionPreference = "Continue"
$Here    = Split-Path -Parent $MyInvocation.MyCommand.Path
$Runtime = Join-Path $Here "runtime"
$PyVer   = "3.13.17"
$PyUrl   = "https://www.python.org/ftp/python/$PyVer/python-$PyVer-amd64.exe"
$Host.UI.RawUI.WindowTitle = "Race Engineer"

function Test-Python($exe) {
    if (-not $exe -or -not (Test-Path $exe)) { return $false }
    try {
        & $exe -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

function Find-Python {
    # 1) our own private copy
    $own = Join-Path $Runtime "python.exe"
    if (Test-Python $own) { return $own }
    # 2) a Python that's already on this PC
    foreach ($try in @(@("py", "-3"), @("python"))) {
        $c = Get-Command $try[0] -ErrorAction SilentlyContinue
        if (-not $c) { continue }
        $extra = @($try | Select-Object -Skip 1)
        $exe = $null
        try { $exe = (& $c.Source @extra -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1) } catch {}
        if ($exe -and (Test-Python $exe.Trim())) { return $exe.Trim() }
    }
    return $null
}

function Install-Runtime {
    Write-Host ""
    Write-Host "  RACE ENGINEER - first start" -ForegroundColor Yellow
    Write-Host "  Setting up (one time only, about a minute)..."
    $tmp = Join-Path $env:TEMP "race-engineer-python-$PyVer.exe"
    if (-not (Test-Path $tmp)) {
        Write-Host "  Downloading Python $PyVer from python.org (~27 MB)..."
        $ProgressPreference = "SilentlyContinue"
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $PyUrl -OutFile "$tmp.part" -UseBasicParsing -ErrorAction Stop
        Move-Item "$tmp.part" $tmp -Force
    }
    $sig = Get-AuthenticodeSignature $tmp
    if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notmatch "Python Software Foundation") {
        Remove-Item $tmp -Force -ErrorAction SilentlyContinue
        throw "The Python download didn't pass the signature check. Please try again."
    }
    Write-Host "  Installing into the Race Engineer folder..."
    $instArgs = @("/quiet", "InstallAllUsers=0", "TargetDir=`"$Runtime`"", "Include_launcher=0",
              "InstallLauncherAllUsers=0", "Include_test=0", "Include_doc=0", "Include_dev=0",
              "Include_pip=0", "Include_tcltk=1", "Shortcuts=0", "AssociateFiles=0",
              "PrependPath=0", "CompileAll=0", "SimpleInstall=1")
    $p = Start-Process -FilePath $tmp -ArgumentList $instArgs -Wait -PassThru
    if (-not (Test-Python (Join-Path $Runtime "python.exe"))) {
        throw "Python setup didn't finish (code $($p.ExitCode))."
    }
    Remove-Item $tmp -Force -ErrorAction SilentlyContinue
    Write-Host "  Done." -ForegroundColor Green
}

function Update-App {
    # Checks GitHub for a newer version and installs it. Your laps, settings, voices and
    # Python stay untouched. No internet / any problem -> just starts the current version.
    try {
        $cfgPath = Join-Path $Here "update.json"
        if (-not (Test-Path $cfgPath)) { return }
        $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json
        if (-not $cfg.auto_update -or -not $cfg.repo) { return }
        $local = (Get-Content (Join-Path $Here "version.txt") -ErrorAction SilentlyContinue | Select-Object -First 1)
        if (-not $local) { $local = "0.0.0" }
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $ProgressPreference = "SilentlyContinue"
        $raw = "https://raw.githubusercontent.com/$($cfg.repo)/$($cfg.branch)/app/version.txt?t=$([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())"
        $remote = (Invoke-WebRequest -Uri $raw -UseBasicParsing -TimeoutSec 5 -ErrorAction Stop).Content.Trim()
        if ([version]$remote -le [version]$local.Trim()) { return }
        if (-not $Quiet) { Write-Host "  Updating Race Engineer $local -> $remote ..." -ForegroundColor Yellow }
        $tmp = Join-Path $env:TEMP "race-engineer-update"
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
        New-Item -ItemType Directory -Path $tmp | Out-Null
        $zip = Join-Path $tmp "update.zip"
        Invoke-WebRequest -Uri "https://github.com/$($cfg.repo)/archive/refs/heads/$($cfg.branch).zip" -OutFile $zip -UseBasicParsing -TimeoutSec 120 -ErrorAction Stop
        Expand-Archive -Path $zip -DestinationPath $tmp -Force
        $src = Get-ChildItem $tmp -Directory | Where-Object { Test-Path (Join-Path $_.FullName "app\launcher.ps1") } | Select-Object -First 1
        if (-not $src) { throw "update package looks wrong" }
        $keep = @("data", "voices", "runtime", "config.json")
        Get-ChildItem (Join-Path $src.FullName "app") | Where-Object { $keep -notcontains $_.Name } | ForEach-Object {
            Copy-Item $_.FullName -Destination $Here -Recurse -Force
        }
        $root = Split-Path $Here
        foreach ($f in @("README.txt", "Race Engineer.exe")) {
            $s = Join-Path $src.FullName $f
            if (Test-Path $s) { try { Copy-Item $s -Destination $root -Force } catch {} }
        }
        New-Item -ItemType Directory -Force -Path (Join-Path $Here "data") | Out-Null
        Set-Content -Path (Join-Path $Here "data\just_updated.txt") -Value "$local -> $remote"
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
        if (-not $Quiet) { Write-Host "  Updated to $remote." -ForegroundColor Green }
    } catch {
        if (-not $Quiet) { Write-Host "  (No update check right now: $($_.Exception.Message))" }
    }
}

function Add-DesktopShortcut {
    # Once: a "Race Engineer" shortcut with the logo on the desktop (delete it if you don't want it).
    $marker = Join-Path $Here "data\.shortcut_made"
    if (Test-Path $marker) { return }
    try {
        $desk = [Environment]::GetFolderPath("Desktop")
        $ws = New-Object -ComObject WScript.Shell
        $lnk = $ws.CreateShortcut((Join-Path $desk "Race Engineer.lnk"))
        $exe = Join-Path (Split-Path $Here) "Race Engineer.exe"
        if (Test-Path $exe) {
            $lnk.TargetPath = $exe
            $lnk.WorkingDirectory = Split-Path $exe
            $lnk.IconLocation = "$exe,0"
        } else {
            $lnk.TargetPath = Join-Path $Here "Race Engineer.bat"
            $lnk.WorkingDirectory = $Here
            $lnk.IconLocation = (Join-Path $Here "icon.ico") + ",0"
        }
        $lnk.WindowStyle = 7
        $lnk.Description = "Race Engineer for RaceRoom"
        $lnk.Save()
        New-Item -ItemType Directory -Force -Path (Join-Path $Here "data") | Out-Null
        Set-Content -Path $marker -Value (Get-Date)
        Write-Host "  Added a 'Race Engineer' shortcut to your desktop." -ForegroundColor Green
    } catch {}
}

try {
    if (-not ($AppArgs -contains "--no-update")) { Update-App }
    $py = Find-Python
    if (-not $py) { Install-Runtime; $py = Find-Python }
    if (-not $py) { throw "Couldn't find or set up Python." }
    Add-DesktopShortcut
    $script = Join-Path $Here "race_engineer.py"
    $console = $AppArgs -and ($AppArgs -contains "--voices" -or $AppArgs -contains "--find-buttons" -or $AppArgs -contains "--console")
    if ($console) {
        & $py $script @AppArgs
        Read-Host "  Press Enter to close"
    } else {
        # start the app without a console window
        $pyw = Join-Path (Split-Path $py) "pythonw.exe"
        if (-not (Test-Path $pyw)) { $pyw = $py }
        $all = @("`"$script`"") + @($AppArgs | Where-Object { $_ })
        Start-Process -FilePath $pyw -ArgumentList $all -WorkingDirectory $Here
        exit 0
    }
} catch {
    if ($Quiet) {
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show("Race Engineer couldn't start:`n`n$($_.Exception.Message)`n`nCheck your internet connection and try again.", "Race Engineer") | Out-Null
        exit 1
    }
    Write-Host ""
    Write-Host "  Something went wrong: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "  Check your internet connection and start Race Engineer again."
    Write-Host ""
    Read-Host "  Press Enter to close"
    exit 1
}
