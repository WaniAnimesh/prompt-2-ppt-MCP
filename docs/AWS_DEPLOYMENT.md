# AWS deployment guide

Follow these stages in order. The compiler image must exist in ECR before the SAM stack can create its Fargate task definition.

## 1. Install and configure the AWS tools

Docker Desktop is already installed. Start it and wait until its engine reports **Running**.

Install AWS CLI v2 on Windows from the official MSI:

```powershell
msiexec.exe /i https://awscli.amazonaws.com/AWSCLIV2.msi
```

Close and reopen PowerShell.

### Important for AWS Free Plan accounts

Do not enable an IAM Identity Center **organization instance**, AWS Organizations, or Control Tower while preserving new-account Free Tier credits. Under the current AWS Free Plan rules, creating or joining an AWS Organization immediately expires the remaining Free Tier credits and upgrades the account to the paid plan.

For this standalone single-account deployment, create a revocable IAM deployer instead:

1. Sign in to the AWS Console as root only for this identity setup.
2. Open **IAM > Users > Create user** and create `lectureforge-deployer` with console access.
3. Attach the AWS-managed `AdministratorAccess` policy for the initial infrastructure deployment and `SignInLocalDevelopmentAccess` for short-lived CLI login.
4. Add MFA to the new IAM user.
5. Sign out of root and sign in using the new IAM user's account-specific console URL.
6. Replace `AdministratorAccess` with a project-scoped deployment policy after the first stack is working.

Use browser-based temporary CLI credentials rather than root credentials or long-lived access keys:

```powershell
aws login --profile lectureforge-deployer --region ap-south-1
aws sts get-caller-identity --profile lectureforge-deployer
```

The identity ARN must be an IAM user or assumed role, never `arn:aws:iam::ACCOUNT_ID:root`.

Verify the account and Docker engine:

```powershell
aws --version
aws sts get-caller-identity --profile lectureforge-deployer
docker version
```

Install AWS SAM CLI before stage 4. Use the official Windows installer and confirm with `sam --version`.

Official references: [AWS Free Plan rules](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-FAQ.html), [AWS root-user best practices](https://docs.aws.amazon.com/IAM/latest/UserGuide/root-user-best-practices.html), [AWS CLI browser login](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sign-in.html), [AWS CLI for Windows](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html), and [SAM CLI installation](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html).

## 2. Verify the project locally

From the project root:

```powershell
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m compiler.app.main compile examples\gradient_descent.json --output output

Set-Location frontend
npm install
npm run typecheck
npm run build
Set-Location ..
```

Build the Linux/AMD64 compiler image used by Fargate:

```powershell
docker build --platform linux/amd64 --tag lectureforge-compiler:0.2.0 .
```

If Docker was installed while PowerShell was open and `docker` is not recognized, reopen PowerShell. The repository's ECR script also discovers this computer's per-user Docker installation automatically.

## 3. Push the Dockerfile to Amazon ECR with AWS CLI

You push an image built from `Dockerfile`, not the Dockerfile itself. Choose a Region in which Bedrock offers your selected model. In the commands below, replace `ap-south-1` if needed.

### Recommended: project script

```powershell
Set-Location "C:\Users\Animesh Wani\OneDrive\Documents\ChatGPT\ppt creation prj"
.\scripts\push-ecr.ps1 -Region ap-south-1 -RepositoryName lectureforge-compiler -ImageTag 0.2.0 -AwsProfile lectureforge-deployer
```

The script verifies Docker and AWS identity, creates ECR if missing, signs Docker in, builds for Linux/AMD64, tags, pushes, and prints both the tagged and digest-pinned image URI. Save the printed URI for `CompilerImageUri`.

### Equivalent manual commands

```powershell
$AwsRegion = "ap-south-1"
$AwsProfile = "lectureforge-deployer"
$RepositoryName = "lectureforge-compiler"
$ImageTag = "0.2.0"
$AwsAccountId = aws sts get-caller-identity --profile $AwsProfile --query Account --output text
$Registry = "$AwsAccountId.dkr.ecr.$AwsRegion.amazonaws.com"
$ImageUri = "$Registry/$RepositoryName`:$ImageTag"

aws ecr create-repository --profile $AwsProfile --region $AwsRegion --repository-name $RepositoryName --image-scanning-configuration scanOnPush=true --encryption-configuration encryptionType=AES256
aws ecr get-login-password --profile $AwsProfile --region $AwsRegion | docker login --username AWS --password-stdin $Registry
docker build --platform linux/amd64 --tag "$RepositoryName`:$ImageTag" .
docker tag "$RepositoryName`:$ImageTag" $ImageUri
docker push $ImageUri
aws ecr describe-images --profile $AwsProfile --region $AwsRegion --repository-name $RepositoryName --image-ids imageTag=$ImageTag
```

If `create-repository` says the repository already exists, continue with login. Use a version or release identifier rather than `latest`. The ECR login token is Region-specific and valid for 12 hours. Reference: [AWS CLI ECR examples](https://docs.aws.amazon.com/cli/latest/userguide/cli_ecr_code_examples.html).

## 4. Prepare AWS prerequisites

In the selected Region:

1. In **Amazon Bedrock > Model catalog**, select a model or inference profile that supports the Converse API, enable access if required, and copy its exact ID.
2. In **VPC**, choose two public subnets from one VPC for the initial MVP.
3. Create a security group named `lectureforge-fargate`: no inbound rules and outbound HTTPS on TCP 443. Record its ID.
4. Ensure your deploying identity can create CloudFormation, IAM, Lambda, API Gateway, Step Functions, ECS, DynamoDB, S3, CloudFront, and CloudWatch resources, and can invoke the selected Bedrock model.

The initial stack gives short-lived Fargate tasks a public IP. Move them to private subnets with NAT or VPC endpoints before production.

## 5. Validate and deploy the AWS stack

```powershell
sam validate --lint --template-file infrastructure\template.yaml
sam build --template-file infrastructure\template.yaml
sam deploy --guided --profile lectureforge-deployer
```

Use:

```text
Stack name: lectureforge-dev
Region: the same Region used for ECR and Bedrock
CompilerImageUri: full ECR URI printed in stage 3
BedrockModelId: exact model or inference profile ID
PublicSubnetIds: two comma-separated subnet IDs
FargateSecurityGroupIds: the dedicated security-group ID
AllowedOrigin: http://localhost:3000 for initial testing
Allow SAM CLI IAM role creation: yes
Save arguments: yes
```

The stack creates the agreed architecture: private frontend S3 + CloudFront, API Gateway HTTP API, API/Bedrock/validation Lambdas, DynamoDB, project S3, Step Functions, ECS Fargate, IAM roles, and CloudWatch logs.

## 6. Build and publish the frontend

Read the generated API and frontend outputs:

```powershell
$StackName = "lectureforge-dev"
$ApiEndpoint = aws cloudformation describe-stacks --profile lectureforge-deployer --stack-name $StackName --query "Stacks[0].Outputs[?OutputKey=='ApiEndpoint'].OutputValue" --output text
$FrontendBucket = aws cloudformation describe-stacks --profile lectureforge-deployer --stack-name $StackName --query "Stacks[0].Outputs[?OutputKey=='FrontendBucketName'].OutputValue" --output text
$DistributionId = aws cloudformation describe-stacks --profile lectureforge-deployer --stack-name $StackName --query "Stacks[0].Outputs[?OutputKey=='FrontendDistributionId'].OutputValue" --output text
$FrontendUrl = aws cloudformation describe-stacks --profile lectureforge-deployer --stack-name $StackName --query "Stacks[0].Outputs[?OutputKey=='FrontendUrl'].OutputValue" --output text
```

Export Next.js with that API endpoint and upload the generated `out` folder:

```powershell
Set-Location frontend
$env:NEXT_PUBLIC_API_BASE_URL = $ApiEndpoint
npm ci
npm run build
aws s3 sync .\out "s3://$FrontendBucket" --delete --profile lectureforge-deployer
aws cloudfront create-invalidation --distribution-id $DistributionId --paths "/*" --profile lectureforge-deployer
Set-Location ..
$FrontendUrl
```

The S3 bucket remains private; CloudFront reads it through Origin Access Control. Reference: [secure static website with CloudFront OAC](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/getting-started-secure-static-website-cloudformation-template.html).

## 7. Run and observe a cloud project

Open `$FrontendUrl`, create a project, optionally upload a template, and select **Generate deck**. The frontend polls the API and exposes PPTX/source downloads after completion. It can then create a revision and list the resulting versions.

Inspect failures in:

- **Step Functions > lectureforge-generate > Executions**
- **CloudWatch Logs > `/aws/vendedlogs/states/lectureforge`**
- **CloudWatch Logs > `/ecs/lectureforge/compiler`**
- **DynamoDB > Explore items** for projects, jobs, and versions
- **S3 > `users/USER_ID/projects/PROJECT_ID/`** for requests, templates, IR, and versioned output

The workflow uses Step Functions' `ecs:runTask.sync` integration, so it waits for the Fargate compiler. Reference: [ECS/Fargate service integration](https://docs.aws.amazon.com/step-functions/latest/dg/connect-ecs.html).

## 8. Security gate before public production use

The MVP API uses `local-development` only as a temporary identity fallback. Before public launch:

1. Create Cognito user pool and app client.
2. Add a JWT authorizer to every API route.
3. Remove the request-body/fallback user ID and use only the validated JWT `sub`.
4. Add API throttling, per-user quotas, upload size/type/checksum enforcement, and malware scanning.
5. Narrow the Bedrock IAM resource to the chosen model/inference-profile ARN.
6. Add AWS Budgets and CloudWatch alarms.

API Gateway validates JWT signatures and claims before Lambda. Reference: [JWT authorizers for HTTP APIs](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-jwt-authorizer.html).

## 9. Update and cleanup

For a compiler change, push a new immutable image tag and run `sam deploy` with the new `CompilerImageUri`. For frontend-only changes, rebuild, sync `frontend/out`, and invalidate CloudFront.

Delete a development stack with:

```powershell
sam delete --stack-name lectureforge-dev
```

The project/frontend buckets and DynamoDB table use `Retain`; back up and explicitly remove them only when their data is no longer needed. ECR is managed separately from the stack.
