# Optional, non-destructive Windows bootstrap for character_pipeline.
# Installs AssetStudioModCLI v0.20.0 portable, creates a venv, installs this package,
# and writes a UTF-8 (no BOM) user defaults override if none exists.
# If PowerShell blocks the script, run:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1
# Options: -BlenderZip <zip> | -BlenderExe <path> | -SkipBlender | -SkipBlenderChecksum | -BlenderUrl <url> | -ExpectedBlenderSha256 <hex>
#          -UnityExe <path> | -UnityVersion <version>
[CmdletBinding()]
param(
    [switch]$Force,
    [switch]$SkipAssetStudio,
    [switch]$SkipInstall,
    [switch]$SkipDefaults,
    [switch]$SkipBlender,
    [string]$DotnetRoot = 'C:\Program Files\dotnet',
    [string]$UnityExe = '',
    [string]$UnityVersion = '2022.3.22f1',
    [string]$BlenderExe = '',
    [string]$BlenderZip = '',
    [string]$BlenderUrl = 'https://download.blender.org/release/Blender5.3/blender-5.3.1-windows-x64.zip',
    [string]$ExpectedBlenderSha256 = '7545c1e6e505297e8ba63d2cd6939daeba6c90c91946a8f6b7ef741e334b8005',
    [string]$ExpectedAssetStudioSha256 = '06189FCEE753F9DF73FF5928AA93B0CA35D764CB18DDEACE0FF21660A3E86C0A',
    [switch]$SkipBlenderChecksum
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$PipelineDir = Split-Path -Parent $PSScriptRoot
$ParentRepo = Split-Path -Parent (Split-Path -Parent $PipelineDir)
$RepoLayout = ((Split-Path -Parent $PipelineDir) -ieq (Join-Path $ParentRepo 'tools')) -and
              (Test-Path (Join-Path $ParentRepo 'tools\character_pipeline\pyproject.toml'))
if ($RepoLayout) {
    $RepoRoot = $ParentRepo
} else {
    # Standalone checkout: the pipeline directory is the repository root.
    $RepoRoot = $PipelineDir
}
$ToolsDir = Join-Path $RepoRoot 'tools'
$ShaderDir = Join-Path $RepoRoot 'shaders'
$AssetStudioDir = Join-Path $ToolsDir 'AssetStudioModCli'
$Version = 'v0.20.0'
$AssetStudioUrl = "https://github.com/aelurum/AssetStudioMod/releases/download/$Version/AssetStudioModCLI_net10_portable.zip"

function Find-UnityEditor {
    param([string]$ExplicitPath, [string]$TargetVersion)
    if ($ExplicitPath) {
        $Resolved = [System.IO.Path]::GetFullPath($ExplicitPath)
        if (-not (Test-Path $Resolved)) { throw "UnityExe not found: $Resolved" }
        return $Resolved
    }
    $Roots = @()
    if ($env:ProgramFiles) { $Roots += $env:ProgramFiles }
    if (${env:ProgramFiles(x86)}) { $Roots += ${env:ProgramFiles(x86)} }
    if ($env:ProgramW6432) { $Roots += $env:ProgramW6432 }
    $Seen = @{}
    $Candidates = New-Object System.Collections.Generic.List[string]
    function Add-UnityCandidate {
        param([string]$Path)
        if (-not $Path) { return }
        $Key = $Path.ToLowerInvariant()
        if (-not $Seen.ContainsKey($Key)) {
            $Seen[$Key] = $true
            $Candidates.Add($Path)
        }
    }
    $UniqueRoots = $Roots | Select-Object -Unique
    if ($TargetVersion) {
        foreach ($Root in $UniqueRoots) {
            $Exact = Join-Path $Root "Unity\Hub\Editor\$TargetVersion\Editor\Unity.exe"
            if (Test-Path $Exact) { Add-UnityCandidate $Exact }
        }
    }
    foreach ($Root in $UniqueRoots) {
        $Hub = Join-Path $Root 'Unity\Hub\Editor'
        if (Test-Path $Hub) {
            $Installed = Get-ChildItem -Path $Hub -Directory -ErrorAction SilentlyContinue |
                Sort-Object Name -Descending
            foreach ($Dir in $Installed) {
                $Exe = Join-Path $Dir.FullName 'Editor\Unity.exe'
                if (Test-Path $Exe) { Add-UnityCandidate $Exe }
            }
        }
        $Standalone = Join-Path $Root 'Unity\Editor\Unity.exe'
        if (Test-Path $Standalone) { Add-UnityCandidate $Standalone }
    }
    if ($Candidates.Count -gt 0) { return $Candidates[0] }
    return ''
}

function Expand-ZipArchive {
    param([string]$ZipPath, [string]$Destination)
    if (Get-Command tar.exe -ErrorAction SilentlyContinue) {
        & tar.exe -xf $ZipPath -C $Destination
        if ($LASTEXITCODE -ne 0) { throw "Archive extraction failed with tar.exe: $ZipPath (exit $LASTEXITCODE)" }
        return
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory($ZipPath, $Destination)
}

function Download-File {
    param([string]$Url, [string]$OutFile)
    $Parent = Split-Path -Parent $OutFile
    if ($Parent -and -not (Test-Path $Parent)) { New-Item -ItemType Directory -Force -Path $Parent | Out-Null }
    if (Test-Path $OutFile) { Remove-Item -Force $OutFile }
    Write-Host "Downloading $Url"
    if (Get-Command curl.exe -ErrorAction SilentlyContinue) {
        & curl.exe -L --fail --retry 3 --retry-delay 2 --connect-timeout 30 -o $OutFile $Url
        if ($LASTEXITCODE -ne 0) { throw "Download failed: $Url (curl exit $LASTEXITCODE)" }
    } else {
        Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing
    }
    if (-not (Test-Path $OutFile) -or (Get-Item $OutFile).Length -eq 0) {
        throw "Downloaded file is missing or empty: $OutFile"
    }
}

Write-Host "character_pipeline Windows setup"
Write-Host "  repo root: $RepoRoot"

function Expand-AssetStudioArchive {
    param([string]$ZipPath, [string]$Destination)
    $TempDest = Join-Path (Split-Path -Parent $Destination) (".assetstudio_extract_" + [guid]::NewGuid().ToString('N'))
    try {
        New-Item -ItemType Directory -Force -Path $TempDest | Out-Null
        Expand-ZipArchive -ZipPath $ZipPath -Destination $TempDest
        $FoundExe = Join-Path $TempDest 'AssetStudioModCLI.exe'
        if (-not (Test-Path $FoundExe)) {
            $Nested = Get-ChildItem -Path $TempDest -Filter 'AssetStudioModCLI.exe' -Recurse -File -ErrorAction SilentlyContinue |
                Sort-Object FullName | Select-Object -First 1
            if (-not $Nested) { throw "AssetStudioModCLI.exe not found after extracting $ZipPath" }
            $FoundExe = $Nested.FullName
            $InnerDir = Split-Path -Parent $FoundExe
            if ($InnerDir -ne $TempDest) {
                Get-ChildItem -LiteralPath $InnerDir -Force | ForEach-Object {
                    Move-Item -LiteralPath $_.FullName -Destination (Join-Path $TempDest $_.Name) -Force
                }
            }
        }
        if (Test-Path $Destination) { Remove-Item -Recurse -Force $Destination }
        Move-Item -LiteralPath $TempDest -Destination $Destination -Force
    } catch {
        if (Test-Path $TempDest) { Remove-Item -Recurse -Force $TempDest -ErrorAction SilentlyContinue }
        throw
    }
}

if (-not $SkipAssetStudio) {
    $ExistingExe = Join-Path $AssetStudioDir 'AssetStudioModCLI.exe'
    if ((Test-Path $ExistingExe) -and (-not $Force)) {
        Write-Host "AssetStudioModCLI already present at $ExistingExe (use -Force to replace)."
    } else {
        if ((Test-Path $AssetStudioDir) -and (-not (Test-Path $ExistingExe)) -and (-not $Force)) {
            Write-Host "Repairing incomplete AssetStudioModCli directory (missing AssetStudioModCLI.exe): $AssetStudioDir"
        }
        $TmpZip = Join-Path $env:TEMP "AssetStudioModCLI_net10_portable_$Version.zip"
        Download-File -Url $AssetStudioUrl -OutFile $TmpZip
        $ActualAs = (Get-FileHash -Algorithm SHA256 -Path $TmpZip).Hash.ToLowerInvariant()
        if ($ExpectedAssetStudioSha256 -and $ActualAs -ne $ExpectedAssetStudioSha256.ToLowerInvariant()) {
            throw "AssetStudioModCLI SHA-256 mismatch: expected $ExpectedAssetStudioSha256, got $ActualAs"
        }
        Write-Host "Verified AssetStudioModCLI SHA-256 $ActualAs"
        Expand-AssetStudioArchive -ZipPath $TmpZip -Destination $AssetStudioDir
    }
}

$BlenderDir = Join-Path $ToolsDir 'blender-5.3.1-windows-x64'
$BlenderExePath = Join-Path $BlenderDir 'blender.exe'
if ($BlenderExe) {
    $BlenderPath = [System.IO.Path]::GetFullPath($BlenderExe)
    if (-not (Test-Path $BlenderPath)) { throw "BlenderExe not found: $BlenderPath" }
} else {
    $BlenderPath = $BlenderExePath
}

function Expand-BlenderArchive {
    param([string]$ZipPath, [string]$Destination)
    $TempDest = Join-Path (Split-Path -Parent $Destination) (".blender_extract_" + [guid]::NewGuid().ToString('N'))
    try {
        New-Item -ItemType Directory -Force -Path $TempDest | Out-Null
        Expand-ZipArchive -ZipPath $ZipPath -Destination $TempDest
        $ExpectedExe = Join-Path $TempDest 'blender.exe'
        if (-not (Test-Path $ExpectedExe)) {
            $Nested = Get-ChildItem -Path $TempDest -Filter 'blender.exe' -Recurse -File -ErrorAction SilentlyContinue |
                Sort-Object FullName | Select-Object -First 1
            if ($Nested) {
                $InnerDir = Split-Path -Parent $Nested.FullName
                if ($InnerDir -ne $TempDest) {
                    Write-Host "Flattening nested Blender archive directory: $InnerDir"
                    Get-ChildItem -LiteralPath $InnerDir -Force | ForEach-Object {
                        Move-Item -LiteralPath $_.FullName -Destination (Join-Path $TempDest $_.Name) -Force
                    }
                    if ((Split-Path -Parent $InnerDir) -eq $TempDest) {
                        Remove-Item -LiteralPath $InnerDir -Recurse -Force -ErrorAction SilentlyContinue
                    }
                }
            }
        }
        if (-not (Test-Path $ExpectedExe)) {
            throw "Blender executable not found after extracting ${ZipPath} to $TempDest"
        }
        if (Test-Path $Destination) { Remove-Item -Recurse -Force $Destination }
        Move-Item -LiteralPath $TempDest -Destination $Destination -Force
    } catch {
        if (Test-Path $TempDest) { Remove-Item -Recurse -Force $TempDest -ErrorAction SilentlyContinue }
        throw
    }
}

if (-not $SkipBlender -and -not $BlenderExe) {
    $DownloadedBlender = $false
    if (-not $BlenderZip) {
        if ((Test-Path $BlenderExePath) -and (-not $Force)) {
            Write-Host "Keeping existing Blender at $BlenderExePath (use -Force to replace)."
        } else {
            $BlenderZip = Join-Path $env:TEMP "blender-5.3.1-windows-x64.zip"
            Download-File -Url $BlenderUrl -OutFile $BlenderZip
            $DownloadedBlender = $true
        }
    }
    if ($BlenderZip) {
        if (-not (Test-Path $BlenderZip)) { throw "Blender zip not found: $BlenderZip" }
        if ((Test-Path $BlenderExePath) -and (-not $Force) -and (-not $DownloadedBlender)) {
            Write-Host "Keeping existing Blender at $BlenderExePath (use -Force to replace)."
        } else {
            $VerifyBlenderSha = (-not $SkipBlenderChecksum) -and [bool]$ExpectedBlenderSha256
            if ($VerifyBlenderSha) {
                $ActualBlender = (Get-FileHash -Algorithm SHA256 -Path $BlenderZip).Hash.ToLowerInvariant()
                if ($ActualBlender -ne $ExpectedBlenderSha256.ToLowerInvariant()) {
                    throw "Blender SHA-256 mismatch: expected $ExpectedBlenderSha256, got $ActualBlender"
                }
                Write-Host "Verified Blender SHA-256 $ActualBlender"
            }
            Expand-BlenderArchive -ZipPath $BlenderZip -Destination $BlenderDir
            Write-Host "Extracted Blender archive to $BlenderDir"
        }
    }
}
if (-not (Test-Path $BlenderPath)) {
    Write-Host "Blender 5.3.1 not found at $BlenderPath."
    Write-Host "Download Blender 5.3.1 for Windows x64 and place blender.exe at $BlenderPath,"
    Write-Host "or pass -BlenderZip <zip> / -BlenderExe <path> / -SkipBlender / -BlenderUrl <url>, or set blender.primary_executable in your defaults override."
}

$UnityPath = Find-UnityEditor -ExplicitPath $UnityExe -TargetVersion $UnityVersion
if ($UnityPath) {
    Write-Host "Unity Editor: $UnityPath"
} else {
    Write-Host "Unity Editor $UnityVersion not found in typical Unity Hub/Editor locations (use -UnityExe <path> or set tools.unity_executable)."
}

$VenvDir = Join-Path $RepoRoot '.venv'
if (-not $SkipInstall) {
    if (-not (Test-Path (Join-Path $VenvDir 'Scripts\python.exe'))) {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            & py -3 -m venv $VenvDir
        } else {
            & python -m venv $VenvDir
        }
        if ($LASTEXITCODE -ne 0) { throw "venv creation failed (exit $LASTEXITCODE)" }
    }
    $Python = Join-Path $VenvDir 'Scripts\python.exe'
    & $Python -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed (exit $LASTEXITCODE)" }
    & $Python -m pip install $PipelineDir
    if ($LASTEXITCODE -ne 0) { throw "pip install failed (exit $LASTEXITCODE)" }
}

if (-not $SkipDefaults) {
    $DefaultsDir = Join-Path $env:APPDATA 'character_pipeline'
    $DefaultsPath = Join-Path $DefaultsDir 'defaults.json'
    if ((Test-Path $DefaultsPath) -and (-not $Force)) {
        Write-Host "Keeping existing user defaults $DefaultsPath (use -Force to replace)."
    } else {
        New-Item -ItemType Directory -Force -Path $DefaultsDir | Out-Null
        $Blender = $BlenderPath
        $Defaults = [ordered]@{}
        if (Test-Path $ShaderDir) {
            $Defaults['source'] = [ordered]@{ shared_shader_root = $ShaderDir }
        }
        $ToolsDefaults = [ordered]@{
            python = 'python'
            assetstudio_executable = (Join-Path $AssetStudioDir 'AssetStudioModCLI.exe')
            dotnet_root = $DotnetRoot
        }
        if ($UnityPath) {
            $ToolsDefaults['unity_executable'] = $UnityPath
        }
        $Defaults['tools'] = $ToolsDefaults
        $Defaults['blender'] = [ordered]@{
            primary_executable = $Blender
            secondary_executable = $Blender
        }
        $Json = $Defaults | ConvertTo-Json -Depth 5
        [System.IO.File]::WriteAllText($DefaultsPath, $Json, (New-Object System.Text.UTF8Encoding($false)))
        Write-Host "Wrote UTF-8 (no BOM) defaults to $DefaultsPath"
    }
}

$Missing = @()
if (-not (Test-Path (Join-Path $AssetStudioDir 'AssetStudioModCLI.exe'))) { $Missing += 'AssetStudioModCLI.exe' }
if (-not (Test-Path $BlenderPath)) { $Missing += "Blender ($BlenderPath)" }
if (-not $UnityPath) { $Missing += "Unity Editor ($UnityVersion; pass -UnityExe <path> or set tools.unity_executable)" }
if (-not (Test-Path $ShaderDir) -or -not (Get-ChildItem -Path $ShaderDir -Filter '*.unity3d' -ErrorAction SilentlyContinue)) {
    $Missing += "shared shader bundles ($ShaderDir\*.unity3d)"
}
$ModelsDir = Join-Path $RepoRoot 'models'
if (-not (Test-Path $ModelsDir)) { $Missing += "costume source models ($ModelsDir\<Character>\<Costume>\*.unity3d)" }
if ($Missing.Count -gt 0) {
    Write-Host ("Still missing: " + ($Missing -join '; '))
} else {
    Write-Host "All required tools, shaders, and model folders are present."
}
if (-not $SkipDefaults) {
    Write-Host "Note: re-running setup_windows.ps1 without -Force keeps existing $DefaultsPath."
}
$NextExe = Join-Path $VenvDir 'Scripts\character_pipeline.exe'
Write-Host "Next: activate .venv, then run:"
if ($RepoLayout) {
    $NextDefaults = Join-Path $RepoRoot 'examples\windows\defaults.windows.json'
    Write-Host "  & `"$NextExe`" --defaults `"$NextDefaults`" doctor"
} else {
    Write-Host "  & `"$NextExe`" doctor"
}
