param(
    [Parameter(Mandatory)][string]$Image,
    [string]$Profile = 'family-locker',
    [string]$Kubeconfig = '.venv/locker-kubeconfig.yml'
)

$ErrorActionPreference = 'Stop'
$lockerAws = Get-Command aws -ErrorAction SilentlyContinue
$lockerAwsPath = if ($lockerAws) { $lockerAws.Source } else {
    Join-Path $env:LOCALAPPDATA 'Programs/Amazon/AWSCLIV2/aws.exe'
}
$env:Path = "$(Split-Path -Parent $lockerAwsPath);$env:Path"
$lockerTf = Join-Path (Split-Path -Parent $PSScriptRoot) '.venv/terraform/terraform.exe'
if (!(Test-Path -LiteralPath $lockerTf)) {
    $lockerTf = (Get-Command terraform -ErrorAction Stop).Source
}
$lockerStack = Join-Path $PSScriptRoot 'deployment'
$lockerOutputJson = & $lockerTf "-chdir=$lockerStack" output -json
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$lockerOutputs = $lockerOutputJson | ConvertFrom-Json
$lockerCluster = $lockerOutputs.eks_cluster.value
$lockerBucket = $lockerOutputs.demo_bucket.value
$lockerParameter = $lockerOutputs.session_parameter.value
if (!$lockerCluster -or !$lockerBucket -or !$lockerParameter) {
    throw 'Apply the Terraform deployment stack before installing the Kubernetes workload.'
}

$lockerAwsOptions = @('--profile', $Profile, '--region', 'ap-southeast-2', '--no-cli-pager')
& $lockerAwsPath eks update-kubeconfig --name $lockerCluster --alias family-locker-demo --kubeconfig $Kubeconfig @lockerAwsOptions
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$lockerSessionKey = & $lockerAwsPath ssm get-parameter --name $lockerParameter --with-decryption --query 'Parameter.Value' --output text @lockerAwsOptions
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if (!$lockerSessionKey) { throw 'The demo session key was empty.' }

$lockerKubeArgs = @('--kubeconfig', $Kubeconfig, '--namespace', 'default')
@{
    apiVersion = 'v1'
    kind = 'Secret'
    metadata = @{name = 'family-locker-session'}
    type = 'Opaque'
    data = @{SECRET_KEY = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($lockerSessionKey))}
} | ConvertTo-Json -Depth 4 -Compress | kubectl @lockerKubeArgs apply --server-side --field-manager=family-locker-deploy -f -
$lockerSessionKey = $null
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$lockerManifest = Join-Path (Split-Path -Parent $PSScriptRoot) 'deploy/kubernetes/locker.yml'
$lockerYaml = (Get-Content -LiteralPath $lockerManifest -Raw).Replace('REPLACE_WITH_LOCKER_IMAGE', $Image).Replace('REPLACE_WITH_LOCKER_BUCKET', $lockerBucket)
$lockerYaml | kubectl @lockerKubeArgs apply -f -
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
kubectl @lockerKubeArgs rollout status deployment/family-locker --timeout=300s
exit $LASTEXITCODE
