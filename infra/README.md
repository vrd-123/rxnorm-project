# RxNorm Pipeline — AWS Infrastructure Setup Guide

This document explains every manual AWS step needed to run the pipeline in production
on an EC2 t2.micro with a monthly CloudWatch Events schedule.

---

## 1. Create an S3 Bucket

If you haven't already:

```bash
aws s3api create-bucket \
  --bucket rxnorm-project--bucket \
  --region us-east-1
```

Enable versioning (recommended):
```bash
aws s3api put-bucket-versioning \
  --bucket rxnorm-project--bucket \
  --versioning-configuration Status=Enabled
```

---

## 2. Create an IAM Role for EC2

```bash
# 1. Create the trust policy (allows EC2 to assume this role)
aws iam create-role \
  --role-name RxNormPipelineRole \
  --assume-role-policy-document '{
    "Version": "2012-10-17",
    "Statement": [{
      "Effect": "Allow",
      "Principal": {"Service": "ec2.amazonaws.com"},
      "Action": "sts:AssumeRole"
    }]
  }'

# 2. Attach the inline policy (grants S3 + CloudWatch access)
aws iam put-role-policy \
  --role-name RxNormPipelineRole \
  --policy-name RxNormS3CloudWatchAccess \
  --policy-document file://infra/iam_policy.json

# 3. Create an instance profile and attach the role
aws iam create-instance-profile --instance-profile-name RxNormPipelineProfile
aws iam add-role-to-instance-profile \
  --instance-profile-name RxNormPipelineProfile \
  --role-name RxNormPipelineRole
```

> **With the IAM role attached, you do NOT need `AWS_ACCESS_KEY_ID` or
> `AWS_SECRET_ACCESS_KEY` in the `.env` file on EC2.** Remove or leave blank
> those two variables on the EC2 instance.

---

## 3. Launch an EC2 t2.micro Instance

```bash
aws ec2 run-instances \
  --image-id ami-0c02fb55956c7d316 \   # Amazon Linux 2023 (us-east-1)
  --instance-type t2.micro \
  --iam-instance-profile Name=RxNormPipelineProfile \
  --key-name <your-key-pair> \
  --security-group-ids <your-sg-id> \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=rxnorm-pipeline}]'
```

---

## 4. Bootstrap the EC2 Instance

SSH into the instance, copy the project, then run:

```bash
sudo bash infra/ec2_bootstrap.sh
```

This will:
- Install Python 3.11
- Create a `rxnorm` system user
- Set up a virtualenv and install the pipeline package
- Register a monthly cron job on the 1st of each month at 06:00 UTC

---

## 5. CloudWatch Events Schedule (Optional Alternative to Cron)

If you prefer CloudWatch Events to trigger the pipeline via AWS Lambda or
Systems Manager Run Command instead of a cron job:

```bash
# Create the rule (fires at 06:00 UTC on the 1st of every month)
aws events put-rule \
  --name "rxnorm-monthly-pipeline" \
  --schedule-expression "cron(0 6 1 * ? *)" \
  --state ENABLED \
  --description "Monthly RxNorm release ingestion pipeline trigger"
```

Then attach a target (Systems Manager Run Command or Lambda) to this rule.
For the simple EC2+cron approach, the `ec2_bootstrap.sh` script handles this.

---

## 6. Monitor Logs in CloudWatch

The pipeline logs to stdout. With the EC2 CloudWatch Agent configured,
logs stream to:

```
Log Group:  /rxnorm-pipeline/pipeline
Log Stream: <instance-id>/<date>
```

Install the CloudWatch Agent:
```bash
sudo yum install amazon-cloudwatch-agent -y
```

Then configure it to tail `/var/log/rxnorm-pipeline/pipeline.log`.

---

## 7. Manual Run (Anytime)

To trigger the pipeline immediately on the EC2 instance:

```bash
sudo -u rxnorm /opt/rxnorm-pipeline/.venv/bin/python -m rxnorm_pipeline.pipeline
```

Or from your local machine (with `.env` configured):

```bash
cd "RxNorm Project"
python -m rxnorm_pipeline.pipeline
```

---

## 8. Summary of AWS Resources

| Resource | Name | Purpose |
|---|---|---|
| S3 Bucket | `rxnorm-project--bucket` | Raw ZIP, processed .txt, bronze Parquet, manifests, validation reports |
| IAM Role | `RxNormPipelineRole` | EC2 service role — no static credentials needed |
| IAM Policy | `RxNormS3CloudWatchAccess` | Grants S3 bucket + CloudWatch Logs write access |
| EC2 Instance | `rxnorm-pipeline` t2.micro | Compute for monthly pipeline runs |
| CloudWatch Events Rule | `rxnorm-monthly-pipeline` | Monthly trigger (optional, cron fallback included) |
| CloudWatch Log Group | `/rxnorm-pipeline/pipeline` | Pipeline run logs |
