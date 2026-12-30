# Optional, non-destructive Windows bootstrap for character_pipeline.
# Installs AssetStudioModCLI v0.20.0 portable, creates a venv, installs this package,
# and writes a UTF-8 (no BOM) user defaults override if none exists.
# If PowerShell blocks the script, run:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1
# Options: -BlenderZip <zip> | -BlenderExe <path> | -SkipBlender | -BlenderUrl <url> | -ExpectedBlenderSha256 <hex>
[CmdletBinding()]
param(
    [switch]$Force,
    [switch]$SkipAssetStudio,
    [switch]$SkipInstall,
    [switch]$SkipDefaults,
    [switch]$SkipBlender,
    [string]$DotnetRoot = 'C:\Program Files\dotnet',
    [string]$BlenderExe = '',
    [string]$BlenderZip = '',
    [string]$BlenderUrl = 'https://download.blender.org/release/Blender5.3/blender-5.3.1-windows-x64.zip',
    [string]$ExpectedBlenderSha256 = '7545c1e6e505297e8ba63d2cd6939daeba6c90c91946a8f6b7ef741e334b8005',
    [string]$ExpectedAssetStudioSha256 = ''
)

$ErrorActionPreference = 'Stop'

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
$AssetStudioDir = Join-Path $ToolsDir 'AssetStudioModCli'
$Version = 'v0.20.0'
$AssetStudioUrl = "https://github.com/aelurum/AssetStudioMod/releases/download/$Version/AssetStudioModCLI_net10_portable.zip"

Write-Host "character_pipeline Windows setup"
Write-Host "  repo root: $RepoRoot"

if (-not $SkipAssetStudio) {
    $ExistingExe = Join-Path $AssetStudioDir 'AssetStudioModCLI.exe'
    if ((Test-Path $ExistingExe) -and (-not $Force)) {
        Write-Host "AssetStudioModCLI already present at $ExistingExe (use -Force to replace)."
    } else {
        if ((Test-Path $AssetStudioDir) -and (-not $Force)) {
            Write-Host "Keeping existing non-empty $AssetStudioDir (use -Force to replace)."
        } else {
            $TmpZip = Join-Path $env:TEMP "AssetStudioModCLI_net10_portable_$Version.zip"
            Write-Host "Downloading $AssetStudioUrl"
            Invoke-WebRequest -Uri $AssetStudioUrl -OutFile $TmpZip
            if ($ExpectedAssetStudioSha256) {
                $Actual = (Get-FileHash -Algorithm SHA256 -Path $TmpZip).Hash.ToLowerInvariant()
                if ($Actual -ne $ExpectedAssetStudioSha256.ToLowerInvariant()) {
                    throw "AssetStudioModCLI SHA-256 mismatch: expected $ExpectedAssetStudioSha256, got $Actual"
                }
                Write-Host "Verified SHA-256 $Actual"
            } else {
                Write-Host "SHA-256: $((Get-FileHash -Algorithm SHA256 -Path $TmpZip).Hash)"
            }
            if (Test-Path $AssetStudioDir) { Remove-Item -Recurse -Force $AssetStudioDir }
            New-Item -ItemType Directory -Force -Path $AssetStudioDir | Out-Null
            Expand-Archive -Path $TmpZip -DestinationPath $AssetStudioDir -Force
        }
    }
}

$BlenderDir = Join-Path $ToolsDir 'blender-5.3.1-windows-x64'
$BlenderExePath = Join-Path $BlenderDir 'blender.exe'
$BlenderPath = if ($BlenderExe) { [System.IO.Path]::GetFullPath($BlenderExe) } else { $BlenderExePath }
$BlenderShaExplicit = $PSBoundParameters.ContainsKey('ExpectedBlenderSha256')

function Expand-BlenderArchive {
    param([string]$ZipPath, [string]$Destination)
    if (Test-Path $Destination) { Remove-Item -Recurse -Force $Destination }
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    Expand-Archive -Path $ZipPath -DestinationPath $Destination -Force
    $ExpectedExe = Join-Path $Destination 'blender.exe'
    if (-not (Test-Path $ExpectedExe)) {
        $Nested = Get-ChildItem -Path $Destination -Filter 'blender.exe' -Recurse -File -ErrorAction SilentlyContinue |
            Sort-Object FullName | Select-Object -First 1
        if ($Nested) {
            $InnerDir = Split-Path -Parent $Nested.FullName
            if ($InnerDir -ne $Destination) {
                Write-Host "Flattening nested Blender archive directory: $InnerDir"
                Get-ChildItem -LiteralPath $InnerDir -Force | ForEach-Object {
                    Move-Item -LiteralPath $_.FullName -Destination (Join-Path $Destination $_.Name) -Force
                }
                if ((Split-Path -Parent $InnerDir) -eq $Destination) {
                    Remove-Item -LiteralPath $InnerDir -Recurse -Force -ErrorAction SilentlyContinue
                }
            }
        }
    }
    if (-not (Test-Path $ExpectedExe)) {
        throw "Blender executable not found after extracting ${ZipPath} to $Destination"
    }
}

if (-not $SkipBlender -and -not $BlenderExe) {
    $DownloadedBlender = $false
    if (-not $BlenderZip) {
        if ((Test-Path $BlenderExePath) -and (-not $Force)) {
            Write-Host "Keeping existing Blender at $BlenderExePath (use -Force to replace)."
        } else {
            $BlenderZip = Join-Path $env:TEMP "blender-5.3.1-windows-x64.zip"
            Write-Host "Downloading $BlenderUrl"
            Invoke-WebRequest -Uri $BlenderUrl -OutFile $BlenderZip
            $DownloadedBlender = $true
        }
    }
    if ($BlenderZip) {
        if (-not (Test-Path $BlenderZip)) { throw "Blender zip not found: $BlenderZip" }
        if ((Test-Path $BlenderExePath) -and (-not $Force) -and (-not $DownloadedBlender)) {
            Write-Host "Keeping existing Blender at $BlenderExePath (use -Force to replace)."
        } else {
            $VerifyBlenderSha = $DownloadedBlender -or $BlenderShaExplicit
            if ($VerifyBlenderSha -and $ExpectedBlenderSha256) {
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

$VenvDir = Join-Path $RepoRoot '.venv'
if (-not $SkipInstall) {
    if (-not (Test-Path (Join-Path $VenvDir 'Scripts\python.exe'))) {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            & py -3 -m venv $VenvDir
        } else {
            & python -m venv $VenvDir
        }
    }
    $Python = Join-Path $VenvDir 'Scripts\python.exe'
    & $Python -m pip install --upgrade pip
    & $Python -m pip install $PipelineDir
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
        $Defaults['tools'] = [ordered]@{
            python = 'python'
            assetstudio_executable = (Join-Path $AssetStudioDir 'AssetStudioModCLI.exe')
            dotnet_root = $DotnetRoot
        }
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
$ShaderDir = Join-Path $RepoRoot 'shaders'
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
Write-Host "Next: activate .venv, then run:"
if ($RepoLayout) {
    Write-Host "  .\.venv\Scripts\character_pipeline.exe --defaults .\examples\windows\defaults.windows.json doctor"
} else {
    Write-Host "  .\.venv\Scripts\character_pipeline.exe doctor"
}
