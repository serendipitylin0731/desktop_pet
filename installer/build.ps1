param(
    [string]$Python = "python",
    [string]$InnoCompiler = "",
    [string]$WorkspaceDir = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path $PSScriptRoot -Parent
if ($WorkspaceDir) {
    $WorkspaceDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($WorkspaceDir)
    $releases = Join-Path $WorkspaceDir "releases"
} else {
    $WorkspaceDir = [IO.Path]::GetTempPath()
    $releases = Join-Path $ProjectRoot "dist"
}
if ($WorkspaceDir.TrimEnd('\') -eq $ProjectRoot -or
    $WorkspaceDir.StartsWith("$ProjectRoot\", [StringComparison]::OrdinalIgnoreCase)) {
    throw "Choose a build workspace outside the source checkout."
}
if (!$InnoCompiler) {
    $Candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 7\ISCC.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 7\ISCC.exe"),
        (Join-Path $env:ProgramFiles "Inno Setup 7\ISCC.exe")
    )
    $InnoCompiler = $Candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (!$InnoCompiler -or !(Test-Path $InnoCompiler)) {
    throw "Pass -InnoCompiler with the path to Inno Setup 7 ISCC.exe."
}

$run = Join-Path $WorkspaceDir ("build-" + [guid]::NewGuid())
$bundle = Join-Path $run "bundle"
$previousTemp, $previousTmp = $env:TEMP, $env:TMP
$previousCache, $previousBytecode = $env:PYINSTALLER_CONFIG_DIR, $env:PYTHONDONTWRITEBYTECODE
Push-Location -LiteralPath $ProjectRoot
try {
    New-Item -ItemType Directory -Force -Path $run, $releases | Out-Null
    $env:TEMP = $env:TMP = $run
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $run "cache"
    $env:PYTHONDONTWRITEBYTECODE = "1"
    & $Python -m unittest discover -s tests -v
    if ($LASTEXITCODE -ne 0) { throw "Tests failed. Packaging skipped." }
    & $Python -m PyInstaller --clean --noconfirm --workpath (Join-Path $run "work") --distpath $bundle installer/YingPetStudio.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }
    & $InnoCompiler "/DBundleDir=$bundle\YingPetStudio" "/O$run" installer/YingPetStudio.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed." }
    $setup = Get-Item (Join-Path $run "YingPetStudio-Setup-*-x64.exe")
    Move-Item -LiteralPath $setup.FullName -Destination (Join-Path $releases $setup.Name) -Force
    Write-Output (Join-Path $releases $setup.Name)
} finally {
    $env:TEMP, $env:TMP = $previousTemp, $previousTmp
    $env:PYINSTALLER_CONFIG_DIR, $env:PYTHONDONTWRITEBYTECODE = $previousCache, $previousBytecode
    Pop-Location
    if (Test-Path -LiteralPath $run) { Remove-Item -LiteralPath $run -Recurse -Force }
}
