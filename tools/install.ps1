# Installs Bob on Windows: bob.exe, the MCP server (tools/mcp/bob-mcp.py) and `bob-live` (live preview in a
# browser, tools/live), which need Python 3, and the agent skill. Nothing else is needed, no administrator either.
# Where bob.exe cannot be had or does not run, the Linux program is put in WSL and `bob` calls that;
# $env:BOB_WSL = '1' asks for it.
# Usage (PowerShell):  irm https://raw.githubusercontent.com/bndrwe/bob/main/tools/install.ps1 | iex
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # drawing the bar makes downloads many times slower in PowerShell 5
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$release = if ($env:BOB_RELEASE_URL) { $env:BOB_RELEASE_URL } else { 'https://github.com/bndrwe/bob/releases/latest/download' }
# Until there is a release, the binary in the repo (dist/, built from main) is used instead.
$dist = if ($env:BOB_DIST_URL) { $env:BOB_DIST_URL } else { 'https://raw.githubusercontent.com/bndrwe/bob/main/dist' }
$skillUrl = if ($env:BOB_SKILL_URL) { $env:BOB_SKILL_URL } else { 'https://raw.githubusercontent.com/bndrwe/bob/main/skills/bob/SKILL.md' }
$mcpUrl = if ($env:BOB_MCP_URL) { $env:BOB_MCP_URL } else { 'https://raw.githubusercontent.com/bndrwe/bob/main/tools/mcp/bob-mcp.py' }
$liveUrl = if ($env:BOB_LIVE_URL) { $env:BOB_LIVE_URL } else { 'https://raw.githubusercontent.com/bndrwe/bob/main/tools/live' }


# A program of the release, if its checksum in SHA256SUMS is right. BOB_URL names another one, unchecked.
function Get-Bob([string]$name, [string]$file) {
    if ($env:BOB_URL) { Invoke-WebRequest -UseBasicParsing -Uri $env:BOB_URL -OutFile $file; return $true }
    foreach ($from in $release, $dist) {
        try {
            Invoke-WebRequest -UseBasicParsing -Uri "$from/$name" -OutFile $file
            Invoke-WebRequest -UseBasicParsing -Uri "$from/SHA256SUMS" -OutFile "$file.sums"
            $sums = Get-Content "$file.sums"
        }
        catch { continue }
        finally { Remove-Item "$file.sums" -ErrorAction SilentlyContinue }
        $want = @($sums | Where-Object { $_ -match "^([0-9a-f]{64}) +\*?$([regex]::Escape($name))$" } | ForEach-Object { $_.Substring(0, 64) })
        if ($want.Count -eq 1 -and (Get-FileHash -Algorithm SHA256 $file).Hash -eq $want[0]) { return $true }
        Write-Host "$from/$name has not the checksum it should have, so it is not used."
    }
    Remove-Item $file -ErrorAction SilentlyContinue
    return $false
}

$bin = if ($env:BOB_DIR) { $env:BOB_DIR } else { Join-Path $env:USERPROFILE '.local\bin' }
New-Item -ItemType Directory -Force -Path $bin | Out-Null
$exe = Join-Path $bin 'bob.exe'
$native = $false
if ($env:BOB_WSL -ne '1') {
    # The bob already installed stays unless the new one runs.
    $new = Join-Path $bin 'bob-new.exe'
    if (Get-Bob 'bob-windows-x86_64.exe' $new) {
        try { $v = (& $new version | Out-String).Trim() } catch { $v = '' }
        if ($LASTEXITCODE -eq 0 -and $v) {
            # A bob that is running can be renamed, not overwritten.
            Remove-Item "$exe.old" -ErrorAction SilentlyContinue
            if (Test-Path $exe) { Move-Item -Force $exe "$exe.old" }
            Move-Item -Force $new $exe
            Remove-Item "$exe.old" -ErrorAction SilentlyContinue
            $native = $true
        }
        else { Remove-Item $new -ErrorAction SilentlyContinue }
    }
    if (-not $native) { Write-Host 'bob.exe could not be downloaded or does not run here; trying WSL.' }
}
if ($native) {
    # Earlier versions put these two here, and settings of other programs may name them.
    $bobCmd = '@"%~dp0bob.exe" %*'
    $bobSh = "#!/bin/sh`nexec `"`$(dirname `"`$0`")/bob.exe`" `"`$@`"`n"
}
else {
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
        throw 'Bob needs WSL then. Install it with: wsl --install   (then restart and run this again)'
    }
    wsl.exe -e true
    if ($LASTEXITCODE -ne 0) {
        throw 'WSL has no Linux distribution yet. Run: wsl --install -d Ubuntu   (then run this again)'
    }

    # Download on the Windows side, then copy into the WSL home folder.
    $tmp = Join-Path $env:TEMP ("bob-linux-x86_64-$([IO.Path]::GetRandomFileName())")
    try {
        if (-not (Get-Bob 'bob-linux-x86_64' $tmp)) { throw 'Bob could not be downloaded.' }
        $wslHome = (wsl.exe -e sh -c 'cd && pwd').Trim()
        if ($LASTEXITCODE -ne 0 -or -not $wslHome) { throw 'Could not find the home folder inside WSL.' }
        $wslTmp = (wsl.exe -e wslpath -a ($tmp -replace '\\', '/')).Trim()
        if ($LASTEXITCODE -ne 0 -or -not $wslTmp) { throw 'Could not convert the download path for WSL.' }
        $wslBin = "$wslHome/.local/bin"
        wsl.exe -e mkdir -p -- $wslBin
        if ($LASTEXITCODE -ne 0) { throw "Could not create $wslBin inside WSL." }
        wsl.exe -e cp -- $wslTmp "$wslBin/bob"
        if ($LASTEXITCODE -ne 0) { throw "Could not copy Bob into $wslBin inside WSL." }
        wsl.exe -e chmod +x -- "$wslBin/bob"
        if ($LASTEXITCODE -ne 0) { throw "Could not mark $wslBin/bob executable inside WSL." }
    } finally {
        Remove-Item $tmp -ErrorAction SilentlyContinue
    }

    # `bob` for cmd and PowerShell, and for Git Bash (which Claude Code on Windows uses).
    # Windows-style path arguments (.\a.pipe, dir\a.pipe, C:\a.pipe, C:/a.pipe) are converted with wslpath.
    $bobCmd = '@wsl.exe -e sh -c "i=$#; while [ $i -gt 0 ]; do a=$1; shift; case $a in *\\*|[A-Za-z]:/*) p=$(wslpath -u -- \"$a\" 2>/dev/null) && [ -n \"$p\" ] && a=$p;; esac; set -- \"$@\" \"$a\"; i=$((i-1)); done; exec ~/.local/bin/bob \"$@\"" bob %*'
    $bobSh = "#!/bin/sh`nexec wsl.exe -e sh -c 'i=`$#; while [ `$i -gt 0 ]; do a=`$1; shift; case `$a in *\\*|[A-Za-z]:/*) p=`$(wslpath -u -- `"`$a`" 2>/dev/null) && [ -n `"`$p`" ] && a=`$p;; esac; set -- `"`$@`" `"`$a`"; i=`$((i-1)); done; exec ~/.local/bin/bob `"`$@`"' bob `"`$@`"`n"
    # Windows would start an earlier bob.exe before bob.cmd.
    Remove-Item $exe -ErrorAction SilentlyContinue
}
Set-Content -Encoding ascii -Path (Join-Path $bin 'bob.cmd') -Value $bobCmd
Set-Content -Encoding ascii -NoNewline -Path (Join-Path $bin 'bob') -Value $bobSh

$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
$entries = @($userPath -split ';' | Where-Object { $_ })
$binNorm = $bin.TrimEnd('\')
if (-not ($entries | Where-Object { [Environment]::ExpandEnvironmentVariables($_).TrimEnd('\') -eq $binNorm })) {
    [Environment]::SetEnvironmentVariable('Path', (($entries + $bin) -join ';'), 'User')
    Write-Host "Added $bin to your PATH. Open a new terminal to use it."
}

# The agent skill (Claude Code reads %USERPROFILE%\.claude\skills).
$skillDir = if ($env:BOB_SKILL_DIR) { $env:BOB_SKILL_DIR } else { Join-Path $env:USERPROFILE '.claude\skills\bob' }
New-Item -ItemType Directory -Force -Path $skillDir | Out-Null
Invoke-WebRequest -UseBasicParsing -Uri $skillUrl -OutFile (Join-Path $skillDir 'SKILL.md')
try { Invoke-WebRequest -UseBasicParsing -Uri ($skillUrl -replace '[^/]*$', 'scenes.md') -OutFile (Join-Path $skillDir 'scenes.md') }
catch { Write-Host 'scenes.md of the skill was not downloaded' }

$v = (& (Join-Path $bin 'bob.cmd') version | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $v) { throw 'The installed Bob failed to run.' }
Write-Host "$v installed in $bin, skill in $skillDir. Next: bob spec"

# The MCP server is optional: a failed download does not stop the install.
$mcp = Join-Path $bin 'bob-mcp.py'
try { Invoke-WebRequest -UseBasicParsing -Uri $mcpUrl -OutFile $mcp }
catch {
    Remove-Item $mcp -ErrorAction SilentlyContinue
    $mcp = $null
}
if ($mcp) {
    # Prefer the py launcher; python.exe may be the Microsoft Store placeholder.
    $py = @('python')
    if (Get-Command py.exe -ErrorAction SilentlyContinue) { $py = @('py', '-3') }
    else {
        $ok = $false
        try { $ok = (& python.exe -c 'print(1)' 2>$null) -eq '1' } catch { }
        if (-not $ok) { Write-Host 'The MCP server and bob-live need Python 3: winget install Python.Python.3.12' }
    }
    # The live preview: bob-live for cmd and PowerShell, and for Git Bash. It uses bob-mcp.py to run bob.
    $live = 'bob-live.py', 'bob-live.html', 'bob-live.cmd', 'bob-live' | ForEach-Object { Join-Path $bin $_ }
    try {
        Invoke-WebRequest -UseBasicParsing -Uri "$liveUrl/bob-live.py" -OutFile $live[0]
        Invoke-WebRequest -UseBasicParsing -Uri "$liveUrl/bob-live.html" -OutFile $live[1]
        Set-Content -Encoding ascii -Path $live[2] -Value ('@' + ($py -join ' ') + ' "%~dp0bob-live.py" %*')
        Set-Content -Encoding ascii -NoNewline -Path $live[3] -Value ("#!/bin/sh`nexec " + ($py -join ' ') + " `"`$(dirname `"`$0`")/bob-live.py`" `"`$@`"`n")
        Write-Host 'Live 3D preview: bob-live scene.pipe'
    }
    catch { Remove-Item $live -ErrorAction SilentlyContinue }
    Write-Host "MCP (optional): claude mcp add -s user bob -- $($py -join ' ') `"$mcp`""
    Write-Host '  other clients: https://github.com/bndrwe/bob/blob/main/tools/mcp/README.md'
}
