param(
    [Parameter(Mandatory = $true)]
    [string]$Region,
    [string]$RepositoryName = "lectureforge-compiler",
    [string]$ImageTag = "0.2.0",
    [string]$AwsProfile = "",
    [string]$DockerExe = "C:\Users\Animesh Wani\AppData\Local\Programs\DockerDesktop\resources\bin\docker.exe"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$AwsArgs = @()
if ($AwsProfile) { $AwsArgs = @("--profile", $AwsProfile) }

if (-not (Test-Path -LiteralPath $DockerExe)) {
    $DockerCommand = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $DockerCommand) {
        throw "Docker CLI was not found. Start Docker Desktop and add Docker to PATH, or pass -DockerExe."
    }
    $DockerExe = $DockerCommand.Source
}

# Docker Desktop's per-user installer may not update an already-open terminal.
# Its CLI delegates registry credentials to helpers in the same directory.
$DockerBin = Split-Path -Parent $DockerExe
if (($env:Path -split ";") -notcontains $DockerBin) {
    $env:Path = "$DockerBin;$env:Path"
}

if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
    throw "AWS CLI v2 was not found. Install it, reopen PowerShell, and run this script again."
}

& $DockerExe info *> $null
if ($LASTEXITCODE -ne 0) { throw "Docker Desktop is installed, but its Linux engine is not running." }

$AccountId = & aws sts get-caller-identity @AwsArgs --query Account --output text
if ($LASTEXITCODE -ne 0 -or -not $AccountId) { throw "AWS identity lookup failed. Run aws configure or sign in with AWS SSO." }

$Registry = "$AccountId.dkr.ecr.$Region.amazonaws.com"
$ImageUri = "$Registry/$RepositoryName`:$ImageTag"
$LocalImage = "$RepositoryName`:$ImageTag"

$PreviousErrorPreference = $ErrorActionPreference
$ErrorActionPreference = "SilentlyContinue"
& aws ecr describe-repositories @AwsArgs --region $Region --repository-names $RepositoryName *> $null
$RepositoryLookupExitCode = $LASTEXITCODE
$ErrorActionPreference = $PreviousErrorPreference
if ($RepositoryLookupExitCode -ne 0) {
    & aws ecr create-repository @AwsArgs --region $Region --repository-name $RepositoryName --image-scanning-configuration scanOnPush=true --encryption-configuration encryptionType=AES256 *> $null
    if ($LASTEXITCODE -ne 0) { throw "Could not create the ECR repository." }
}

$Password = & aws ecr get-login-password @AwsArgs --region $Region
if ($LASTEXITCODE -ne 0 -or -not $Password) { throw "Could not obtain an ECR login token." }
$Password | & $DockerExe login --username AWS --password-stdin $Registry
if ($LASTEXITCODE -ne 0) { throw "Docker could not sign in to ECR." }

Push-Location $ProjectRoot
try {
    & $DockerExe build --platform linux/amd64 --tag $LocalImage .
    if ($LASTEXITCODE -ne 0) { throw "Docker image build failed." }
    & $DockerExe tag $LocalImage $ImageUri
    if ($LASTEXITCODE -ne 0) { throw "Docker image tagging failed." }
    & $DockerExe push $ImageUri
    if ($LASTEXITCODE -ne 0) { throw "Docker image push failed." }
} finally {
    Pop-Location
}

$Digest = & aws ecr describe-images @AwsArgs --region $Region --repository-name $RepositoryName --image-ids imageTag=$ImageTag --query "imageDetails[0].imageDigest" --output text
if ($LASTEXITCODE -ne 0 -or -not $Digest) { throw "The image was pushed, but its digest could not be read." }

Write-Host "ECR push complete."
Write-Host "Image URI: $ImageUri"
Write-Host "Immutable URI: $Registry/$RepositoryName@$Digest"
