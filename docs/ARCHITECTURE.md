# LectureForge architecture

This implementation follows the agreed AWS structure. AWS owns security, storage, orchestration, status, and compute scheduling. Bedrock authors Presentation IR; deterministic Python owns PowerPoint generation.

```mermaid
flowchart TD
    Internet["Internet"] --> Frontend["Frontend - React / Next.js<br/>Topic input<br/>Template upload<br/>Project status<br/>Revisions and downloads"]
    Frontend --> ApiGateway["API Gateway - HTTP API"]
    ApiGateway --> ApiLambda["Lambda API layer<br/>Create project<br/>Get status and versions<br/>Revise deck<br/>Presigned URLs"]
    ApiLambda --> DynamoDB["DynamoDB<br/>Projects<br/>Jobs<br/>Versions<br/>Status"]
    ApiLambda --> S3["S3<br/>Uploads and templates<br/>Presentation IR<br/>Output PPTX<br/>Source ZIP"]
    ApiLambda --> Workflow["Step Functions<br/>Workflow orchestration"]
    Workflow --> Bedrock["Bedrock planner Lambda<br/>Content architecture<br/>Revisions"]
    Workflow --> Helpers["Lambda helper<br/>IR validation<br/>Version metadata<br/>S3 operations"]
    Workflow --> Fargate["ECS Fargate compiler<br/>Python and python-pptx<br/>LaTeX and matplotlib<br/>Graphviz and LibreOffice"]
    Bedrock --> S3
    Helpers --> S3
    Helpers --> DynamoDB
    Fargate --> S3
    Fargate --> DynamoDB
```

## Request flow

1. The browser creates a project. Lambda writes `request.json` to S3 and a project record to DynamoDB, then returns a presigned template-upload URL.
2. The browser uploads an optional `.pptx` template directly to S3. Large file bytes never pass through Lambda.
3. Generate or revise creates a job and version, then starts Step Functions.
4. The Bedrock Lambda creates a candidate IR. For a revision, it reads the preceding version and preserves unaffected slides.
5. The validation Lambda converts the candidate to the strict Presentation IR, stores `deck-vN.json`, and records the version.
6. Step Functions runs one Fargate task and waits for it. The task downloads that IR, renders the deck and source bundle, uploads versioned outputs, and updates project/job/version status.
7. The browser polls project status. When complete, Lambda returns short-lived S3 download URLs.

## Data ownership

| Store | Key or prefix | Responsibility |
|---|---|---|
| DynamoDB | `USER#id` + `PROJECT#id` | Current project state and current version |
| DynamoDB | `USER#id` + `PROJECT#id#JOB#id` | Individual generation or revision job |
| DynamoDB | `USER#id` + `PROJECT#id#VERSION#vN` | Immutable version metadata |
| S3 | `users/id/projects/id/input/` | Request and uploaded template |
| S3 | `users/id/projects/id/ir/` | Candidate and validated, versioned IR |
| S3 | `users/id/projects/id/versions/vN/output/` | PPTX, source ZIP, manifest, and assets |

## Deployment mapping

The Next.js app is exported as static files to a private S3 bucket and served by CloudFront Origin Access Control. API Gateway is the only browser-facing backend. Lambda stays short-lived; only the presentation compiler runs in ECS Fargate. The initial MVP uses public subnets with no inbound task rules; production should move Fargate into private subnets with NAT or VPC endpoints.
