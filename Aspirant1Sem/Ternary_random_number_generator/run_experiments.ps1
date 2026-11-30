#Requires -Version 5.1
<#
.SYNOPSIS
Runs reproducible NIST SP 800-22 experiments for the ternary TRNG project.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\run_nist_experiments.ps1 -Mode base

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\run_nist_experiments.ps1 -Mode all

.NOTES
Run from the project directory containing main.py and nist_bitwise.py.
Results are saved to nist_results and packed into nist_results.zip.
#>
param(
    [ValidateSet("base", "comparisons", "all")]
    [string]$Mode = "all",

    [int]$NumSamples = 50000,

    [switch]$SkipModuleTests,
    [switch]$NoZip
)

$ErrorActionPreference = "Stop"

# UTF-8 for Python, the Windows console and PowerShell pipelines.
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = $Utf8NoBom
[Console]::OutputEncoding = $Utf8NoBom
$OutputEncoding = $Utf8NoBom
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:MPLBACKEND = "Agg"
chcp.com 65001 | Out-Null

if (-not (Test-Path -LiteralPath ".\main.py")) {
    throw "main.py was not found. Run this script from the project directory."
}
if (-not (Test-Path -LiteralPath ".\nist_bitwise.py")) {
    throw "nist_bitwise.py was not found in the project directory."
}

$Results = Join-Path $PWD "nist_results"
New-Item -ItemType Directory -Path $Results -Force | Out-Null

# Detect the optional flag from the source without starting Python.
# This avoids PowerShell 5 treating Python stderr as a terminating error.
$MainSource = Get-Content -LiteralPath ".\main.py" -Raw
$HasWalkDiagnostics = $MainSource -match '"--diagnose_walk"'

if ($HasWalkDiagnostics) {
    Write-Host "Random-walk diagnostics: enabled" -ForegroundColor Green
} else {
    Write-Host "Random-walk diagnostics: not supported by this main.py; continuing without it" -ForegroundColor Yellow
}

function Invoke-PythonLogged {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Script,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][string[]]$PythonArguments,
        [Parameter(Mandatory = $true)][string]$LogFile
    )

    # unittest writes results to stderr even on success. In Windows PowerShell 5
    # a native stderr stream must not be promoted to a terminating exception.
    $PreviousErrorActionPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & python $Script @PythonArguments 2>&1 |
        ForEach-Object { $_.ToString() } |
        Tee-Object -FilePath $LogFile
    $ExitCode = $LASTEXITCODE
    $ErrorActionPreference = $PreviousErrorActionPreference

    if ($ExitCode -ne 0) {
        throw "$Name failed with exit code $ExitCode. See $LogFile"
    }
}

function Invoke-Nist {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string[]]$Config
    )

    $LogFile = Join-Path $Results "$Name.txt"
    Write-Host "`n===== $Name =====" -ForegroundColor Cyan

    $Arguments = @($Config) + @(
        "--advanced",
        "--num_samples", "$NumSamples"
    )
    if ($HasWalkDiagnostics) {
        $Arguments += "--diagnose_walk"
    }

    $CommandLine = "python main.py " + ($Arguments -join " ")
    Write-Host $CommandLine -ForegroundColor DarkGray
    Invoke-PythonLogged -Name "Experiment $Name" -Script "main.py" `
        -PythonArguments $Arguments -LogFile $LogFile
}

if (-not $SkipModuleTests) {
    if (Test-Path -LiteralPath ".\test_nist_bitwise.py") {
        Write-Host "`n===== NIST module regression tests =====" -ForegroundColor Cyan
        $ModuleLog = Join-Path $Results "00_module_tests.txt"
        Invoke-PythonLogged -Name "NIST module tests" `
            -Script "test_nist_bitwise.py" -PythonArguments @() `
            -LogFile $ModuleLog
    } else {
        Write-Host "test_nist_bitwise.py not found; module tests skipped." -ForegroundColor Yellow
    }
}

if ($Mode -in @("base", "all")) {
    # Base configuration: N=3, ring, F1, exponential delays, D=8, output 0.
    $Seeds = 1, 2, 3, 4, 5, 42, 100, 101, 102, 103
    foreach ($Seed in $Seeds) {
        Invoke-Nist "01_base_ring_N3_D8_seed$Seed" @(
            "--N", "3",
            "--topology", "ring",
            "--delay_distr", "exponential",
            "--gate", "F1",
            "--clock_D", "8",
            "--output_gate", "0",
            "--seed", "$Seed"
        )
    }
}

if ($Mode -in @("comparisons", "all")) {
    # Clock period D. D=8, seed=42 is already present in the base series.
    foreach ($D in 2, 4, 16) {
        Invoke-Nist "02_ring_N3_D${D}_seed42" @(
            "--N", "3", "--topology", "ring",
            "--delay_distr", "exponential", "--gate", "F1",
            "--clock_D", "$D", "--output_gate", "0", "--seed", "42"
        )
    }

    # Number of elements N. N=3 is already present in the base series.
    foreach ($N in 1, 2, 4, 5, 6) {
        Invoke-Nist "03_ring_N${N}_D8_seed42" @(
            "--N", "$N", "--topology", "ring",
            "--delay_distr", "exponential", "--gate", "F1",
            "--clock_D", "8", "--output_gate", "0", "--seed", "42"
        )
    }

    # Delay distributions. Exponential is already present in the base series.
    foreach ($Distribution in "uniform", "gamma", "deterministic") {
        Invoke-Nist "04_ring_${Distribution}_N3_D8_seed42" @(
            "--N", "3", "--topology", "ring",
            "--delay_distr", "$Distribution", "--gate", "F1",
            "--clock_D", "8", "--output_gate", "0", "--seed", "42"
        )
    }

    # F2 negative control for the N=3 ring.
    Invoke-Nist "05_ring_N3_F2_seed42" @(
        "--N", "3", "--topology", "ring",
        "--delay_distr", "exponential", "--gate", "F2",
        "--clock_D", "8", "--output_gate", "0", "--seed", "42"
    )

    # F1/F2 comparison for N=4 with gamma delays.
    foreach ($Gate in "F1", "F2") {
        Invoke-Nist "05_ring_N4_gamma_${Gate}_seed42" @(
            "--N", "4", "--topology", "ring",
            "--delay_distr", "gamma", "--gate", "$Gate",
            "--clock_D", "8", "--output_gate", "0", "--seed", "42"
        )
    }

    # F2 negative controls for Design 1 and Design 2.
    foreach ($Topology in "design1", "design2") {
        Invoke-Nist "05_${Topology}_N3_F2_seed42" @(
            "--N", "3", "--topology", "$Topology",
            "--delay_distr", "exponential", "--gate", "F2",
            "--clock_D", "8", "--output_gate", "0", "--seed", "42"
        )
    }

    # Symmetry of ring outputs. Output 0 is already present in the base series.
    foreach ($Output in 1, 2) {
        Invoke-Nist "06_ring_N3_output${Output}_seed42" @(
            "--N", "3", "--topology", "ring",
            "--delay_distr", "exponential", "--gate", "F1",
            "--clock_D", "8", "--output_gate", "$Output", "--seed", "42"
        )
    }

    # Alternative topologies at N=3. Ring is already present in the base series.
    foreach ($Topology in "ring_omit_output", "parallel_single", "design1", "design2") {
        Invoke-Nist "07_${Topology}_N3_D8_seed42" @(
            "--N", "3", "--topology", "$Topology",
            "--delay_distr", "exponential", "--gate", "F1",
            "--clock_D", "8", "--output_gate", "0", "--seed", "42"
        )
    }

    # Design 1 and Design 2 configurations from section 7.9 of the report.
    $DesignConfigurations = @(
        @{ N = 4; D = 32 },
        @{ N = 5; D = 48 },
        @{ N = 6; D = 64 }
    )
    foreach ($Topology in "design1", "design2") {
        foreach ($Configuration in $DesignConfigurations) {
            $N = $Configuration.N
            $D = $Configuration.D
            Invoke-Nist "08_${Topology}_N${N}_D${D}_seed42" @(
                "--N", "$N", "--topology", "$Topology",
                "--delay_distr", "exponential", "--gate", "F1",
                "--clock_D", "$D", "--output_gate", "0", "--seed", "42"
            )
        }
    }
}

$Manifest = Join-Path $Results "experiment_settings.txt"
@(
    "Date: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
    "Mode: $Mode"
    "Ternary samples per run: $NumSamples"
    "NIST alpha: 0.01"
    "Random-walk diagnostics: $HasWalkDiagnostics"
    "Python: $((& python --version 2>&1) | Out-String)".Trim()
    "Project directory: $PWD"
) | Set-Content -LiteralPath $Manifest -Encoding UTF8

if (-not $NoZip) {
    $Archive = Join-Path $PWD "nist_results.zip"
    Compress-Archive -Path (Join-Path $Results "*.txt") `
        -DestinationPath $Archive -Force
    Write-Host "`nDone. Upload this archive for analysis: $Archive" -ForegroundColor Green
} else {
    Write-Host "`nDone. Results are in: $Results" -ForegroundColor Green
}