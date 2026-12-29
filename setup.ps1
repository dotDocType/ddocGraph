# Prepares ddocGraph on Windows: makes sure uv is there, then runs `ddocgraph setup`.
#   powershell -ExecutionPolicy Bypass -File setup.ps1                                        check, offer to install, prepare projects
#   powershell -ExecutionPolicy Bypass -File setup.ps1 --check                                only report
#   powershell -ExecutionPolicy Bypass -File setup.ps1 --config-dir <folder> <project> [...]  prepare one or more projects
$ErrorActionPreference = "Stop"

function Test-Uv { [bool](Get-Command uv -ErrorAction SilentlyContinue) }

if (-not (Test-Uv)) {
    # The uv installer puts it here; an open terminal may not see it yet.
    $env:Path = (Join-Path (Join-Path $HOME ".local") "bin") + [IO.Path]::PathSeparator + $env:Path
}
if (-not (Test-Uv)) {
    $install = "irm https://astral.sh/uv/install.ps1 | iex"
    Write-Host "[missing] uv: runs ddocGraph; it also downloads Python and the Python packages ddocGraph needs"
    Write-Host "          powershell -ExecutionPolicy ByPass -c `"$install`""
    if ($args -contains "--check") {
        Write-Host "The other checks need uv."
        exit 1
    }
    $answer = Read-Host "          Install uv with the command above? [y/N]"
    if ($answer -notmatch "^(y|yes)$") {
        Write-Host "ddocGraph cannot run without uv."
        exit 1
    }
    powershell -ExecutionPolicy ByPass -c $install
    if (-not (Test-Uv)) {
        Write-Host "uv is not visible here yet: open a new terminal and run setup again."
        exit 1
    }
}

uv run --quiet --project $PSScriptRoot ddocgraph setup @args
exit $LASTEXITCODE
