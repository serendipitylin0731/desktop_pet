param(
    [string]$Python = "python",
    [string]$InnoCompiler = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path $PSScriptRoot -Parent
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

Push-Location $ProjectRoot
try {
    & $Python -m unittest discover -s tests -v
    if ($LASTEXITCODE -ne 0) { throw "Tests failed. Packaging skipped." }
    & $Python -m PyInstaller --clean --noconfirm installer/YingPetStudio.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }
    & $InnoCompiler installer/YingPetStudio.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed." }
} finally {
    Pop-Location
}
