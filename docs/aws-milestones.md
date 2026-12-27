# Next AWS milestones

The EC2 locker and its S3 upload Lambda use the original private bucket. Beanstalk and EKS use a separate private bucket for dummy data in Sydney.

## Evidence checklist

The [full screenshot collection](../screenshots/evidence/) contains all 34 localhost, AWS Console, and deployment captures under their original filenames.

| Milestone | Evidence available | Still needed for the demonstration |
| --- | --- | --- |
| M1 · EC2 | `03-ec2-instance.png`, `05-service-running.png`, `08-api-docs.png`, and [the reflection](../REFLECTION.md) | Capture the EC2 URL again if the instance address changes. |
| M2 · S3, IAM and VPC | `01-s3-bucket.jpeg`, `02-iam-role-policy.png`, `04-security-group.png`, and `09-health-evidence.png` show the bucket, IAM and network setup, and the app using S3. | For the optional persistence test, show the same dummy document on a replacement instance. |
| M3 · Beanstalk and RDS | `17-aws-beanstalk-rds.png` shows the green Beanstalk environment, private encrypted PostgreSQL, and the successful folder and document test through the live app. | Open `/health` and repeat the dummy-folder demo when presenting. |
| M4 · Sharing and deletion | `01-s3-bucket.jpeg` shows Block Public Access enabled. `15-aws-presigned-share-delete.png` shows live EC2 and S3 responses for all three time limits, download and deletion. | The signed URLs are omitted from the evidence to keep access private. |
| M5 · Lambda | `20-console-lambda-trigger.png` shows the trigger. `32-console-lambda-image-dimensions.png` and `33-terminal-lambda-image-dimensions.png` show the CloudWatch result from a real PNG upload to the private S3 bucket. | To repeat the demo through the app, upload a fresh dummy PNG or JPEG and show its dimensions in the matching log entry. |
| M7 · Terraform | `18-aws-terraform.png` shows the registry and deployment results. `34-terminal-terraform-lambda-import.png` shows the upload function and trigger imports and the follow-up plan with no changes. | Use the stacks under `infra/` to present the infrastructure. |
| M8 · Docker, ECR and EKS | `16-aws-ecr-image.png` shows the private image and digest. `19-aws-eks-deployment.png` shows the ready pod, Kubernetes service, and successful S3 upload and download. | Use `kubectl port-forward` for the live app demo. |

The screenshots folder also contains direct AWS Console captures. Use `22-console-beanstalk.png` and `23-console-rds-postgresql.png` for M3, and `24-console-ecr-images.png` and `25-console-eks-cluster.png` for M8.

## M5 · S3 and Lambda

The `family-locker-upload-audit` function is deployed in Sydney. Its `docs/` PUT notification on the private locker bucket was verified with a real dummy S3 upload. The function's CloudWatch log group retains entries for 14 days.

The locker saves new documents with S3 `PutObject` under `docs/`. Lambda classifies each upload by extension, records its size, and flags empty files or unsupported extensions in CloudWatch. For PNG and JPEG uploads it reads at most the first 1 MiB from the private bucket to extract the width and height. The execution role can read objects and versions under `docs/`. The log records dimensions, category, size, and any flags without including the object key or image contents. [AWS S3 event format](https://docs.aws.amazon.com/AmazonS3/latest/userguide/notification-content-structure.html)

1. In the AWS Console, switch to the Region of your existing locker bucket. In **Lambda → Create function**, choose **Author from scratch**, name it `family-locker-upload-audit`, and select **Python 3.12**. Create a new role with basic Lambda permissions, or use a Lambda execution role with `AWSLambdaBasicExecutionRole`. [AWS execution role permissions](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/AWSLambdaBasicExecutionRole.html)
2. In the **Code** tab, replace the contents of `lambda_function.py` with [the upload handler](../deploy/lambda_function.py) and choose **Deploy**. The runtime handler is `lambda_function.lambda_handler`.
3. Choose **Test** and paste [the sample S3 event](../deploy/lambda-test-event.json). Expect `{"processed": 1, "flagged": 0, "skipped": 0}` and a `locker_document_upload` log entry for a 512-byte PDF.
4. In the **Function overview**, choose **Add trigger**, then select **S3** and your existing bucket. Select the specific **PUT** event (`s3:ObjectCreated:Put`) and set **Prefix** to `docs/`. Leave the suffix blank. Acknowledge the recursive invocation notice if prompted and choose **Add**. This filter targets document uploads while letting accounts, folders, and metadata-only copy operations stay outside the notification. The console grants the bucket permission to invoke the function. [AWS S3 trigger tutorial](https://docs.aws.amazon.com/lambda/latest/dg/with-s3-example.html)
5. The Lambda Terraform stack attaches the `ReadLockerImageHeaders` policy to the execution role. Upload a dummy PNG or JPEG using the existing EC2 locker. Open **Monitor → View CloudWatch logs**, then open a recent stream under `/aws/lambda/family-locker-upload-audit`. Look for `locker_document_upload` with `width` and `height` in pixels. S3 can deliver a notification more than once. [AWS S3 event notifications](https://docs.aws.amazon.com/AmazonS3/latest/userguide/EventNotifications.html)

## M3 · Elastic Beanstalk and PostgreSQL

The `infra/deployment` stack creates a single-instance Beanstalk environment and a private PostgreSQL 17 instance. RDS accepts port `5432` from the Beanstalk instance security group. The app connects over TLS with credentials loaded from the RDS-managed secret. It stores folder metadata in `locker_folders`, scoped by username and folder ID. Files and account records stay in S3. EC2 and EKS use the original application code path for S3 folder metadata when PostgreSQL is disabled. Use separate dummy accounts in the Beanstalk and EKS demonstrations. [AWS Beanstalk and RDS integration](https://docs.aws.amazon.com/elasticbeanstalk/latest/dg/AWSHowTo.RDS.html) [AWS environment secrets](https://docs.aws.amazon.com/elasticbeanstalk/latest/dg/AWSHowTo.secrets.env-vars.html)

Open the Beanstalk deployment at `http://family-locker-demo.eba-ng8frgvy.ap-southeast-2.elasticbeanstalk.com`. Its `/health` endpoint returns `backend: s3` and `folder_backend: postgresql`. Sign in with a dummy account, create a folder, reload the page, and confirm the folder is still present. The demo uses a restricted source IP for web access.

## M7 · Terraform

The `infra/lambda` stack uses import blocks for the existing upload function and the bucket's notification configuration. It packages the Python handler and manages the execution role's permission to read `docs/`. The existing S3 invocation permission stays attached in AWS. For this demonstration, initialize the `lambda` stack, review its saved plan, apply it, and run a second plan to confirm there are no pending changes. Review all destinations if someone adds another notification to the bucket, because S3 updates the notification configuration as a whole.

1. From the repo root, package the Beanstalk source files and set the deployment inputs. Replace the account ID and CIDR examples with your AWS project account ID and public IPv4 address followed by `/32`. [AWS source bundles](https://docs.aws.amazon.com/elasticbeanstalk/latest/dg/applications-sourcebundle.html)

   ```powershell
   python -m zipfile -c locker-eb.zip main.py storage.py security.py folder_db.py requirements.txt Procfile static .platform
   $projectAccountId = '<AWS project account ID>'
   $env:TF_VAR_operator_cidr = '<your public IPv4>/32'
   ```

2. Initialize, plan, and apply both stacks. Review each plan before applying. The Terraform AWS provider uses the named AWS CLI profile and can refresh its login credentials during a long deployment. [HashiCorp AWS provider authentication](https://developer.hashicorp.com/terraform/tutorials/configuration-language/configure-providers)

   ```powershell
   foreach ($stack in 'registry', 'deployment') {
       & .\infra\Invoke-LockerTerraform.ps1 -ProjectAccountId $projectAccountId -Stack $stack -Action init
       & .\infra\Invoke-LockerTerraform.ps1 -ProjectAccountId $projectAccountId -Stack $stack -Action plan -TerraformArgs @('-out=demo.tfplan')
       & .\infra\Invoke-LockerTerraform.ps1 -ProjectAccountId $projectAccountId -Stack $stack -Action apply -TerraformArgs @('demo.tfplan')
   }
   ```

The local state tracks the demo resources. Keep it available for later changes. The repository ignores state, saved plans, and the generated deployment ZIP.

The running demo uses AWS Free Plan credits. Check the available balance in AWS Settings under Billing. [AWS Free Plan details](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html)

## M8 · Docker, ECR, and Kubernetes

1. With Docker Desktop running in Linux container mode, build and start the included Dockerfile from PowerShell. The named volume gives the local demo persistent storage across container replacements. [Docker volumes](https://docs.docker.com/engine/storage/volumes/)

   ```powershell
   docker build -t family-locker:demo .
   $env:SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
   docker run --rm --name family-locker -p 127.0.0.1:8080:8000 -e STORAGE_BACKEND=local -e SECRET_KEY -v family-locker-data:/app/data family-locker:demo
   ```

2. Open `http://localhost:8080/health`, `http://localhost:8080/docs`, and the web UI. Upload a dummy file. Stop and restart the container with the same named volume and confirm the file still appears.
3. Apply the registry Terraform stack to create the private `family-document-locker` repository. Open it in ECR and choose **View push commands** to authenticate and push the image with a unique tag. [AWS image push guide](https://docs.aws.amazon.com/AmazonECR/latest/userguide/docker-push-ecr-image.html)
4. Apply the Terraform deployment stack to create the EKS cluster, one managed node, and an EKS Pod Identity association for the app's service account. Deploy the image from ECR and wait for the Kubernetes readiness probe to pass. [AWS EKS walkthrough](https://docs.aws.amazon.com/eks/latest/userguide/getting-started-console.html) [EKS Pod Identity](https://docs.aws.amazon.com/eks/latest/userguide/pod-identities.html)

   ```powershell
   & .\infra\Deploy-LockerKubernetes.ps1 -Image '<full ECR image URI including its tag>'
   kubectl --kubeconfig .venv/locker-kubeconfig.yml port-forward service/family-locker 8080:80
   ```

   Open `http://127.0.0.1:8080/health` and `/docs`. Try a dummy upload and download through the app to check the Pod Identity role's S3 access.
