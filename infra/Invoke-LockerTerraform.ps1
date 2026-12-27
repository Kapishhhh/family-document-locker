param(
    [Parameter(Mandatory)][string]$ProjectAccountId,
    [string]$Profile = 'family-locker',
    [Parameter(Mandatory)][ValidateSet('registry', 'deployment', 'lambda')][string]$Stack,
    [Parameter(Mandatory)][ValidateSet('init', 'validate', 'plan', 'apply', 'import', 'output')][string]$Action,
    [string[]]$TerraformArgs = @()
)

$ErrorActionPreference = 'Stop'
$lockerTerraform = Join-Path (Split-Path -Parent $PSScriptRoot) '.venv/terraform/terraform.exe'
if (!(Test-Path -LiteralPath $lockerTerraform)) {
    $lockerTerraform = (Get-Command terraform -ErrorAction Stop).Source
}
$lockerStack = Join-Path $PSScriptRoot $Stack

$lockerEnvNames = @('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN',
    'AWS_PROFILE', 'AWS_DEFAULT_PROFILE', 'AWS_EC2_METADATA_DISABLED', 'TF_VAR_expected_account_id')
$lockerPreviousEnv = @{}
foreach ($name in $lockerEnvNames) {
    $lockerPreviousEnv[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

try {
    if ($Action -in @('plan', 'apply', 'import')) {
        foreach ($name in @('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN', 'AWS_DEFAULT_PROFILE')) {
            [Environment]::SetEnvironmentVariable($name, $null, 'Process')
        }
        $env:AWS_PROFILE = $Profile
        $env:AWS_EC2_METADATA_DISABLED = 'true'
        $env:TF_VAR_expected_account_id = $ProjectAccountId
    }

    $ErrorActionPreference = 'Continue'
    & $lockerTerraform "-chdir=$lockerStack" $Action @TerraformArgs
    exit $LASTEXITCODE
} finally {
    foreach ($name in $lockerEnvNames) {
        [Environment]::SetEnvironmentVariable($name, $lockerPreviousEnv[$name], 'Process')
    }
}
