terraform {
  required_version = ">= 1.13.0, < 2.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
  }
}

variable "expected_account_id" {
  type = string
}

provider "aws" {
  region              = "ap-southeast-2"
  allowed_account_ids = [var.expected_account_id]
}

locals {
  bucket_name   = "family-locker-kapish-2026"
  function_name = "family-locker-upload-audit"
}

data "aws_iam_role" "upload_audit" {
  name = "family-locker-upload-audit-role"
}

data "archive_file" "upload_audit" {
  type        = "zip"
  source_file = "${path.module}/../../deploy/lambda_function.py"
  output_path = "${path.module}/.terraform/upload-audit.zip"
}

resource "aws_iam_role_policy" "image_read" {
  name = "ReadLockerImageHeaders"
  role = data.aws_iam_role.upload_audit.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:GetObjectVersion"]
      Resource = "arn:aws:s3:::${local.bucket_name}/docs/*"
    }]
  })
}

import {
  to = aws_lambda_function.upload_audit
  id = local.function_name
}

resource "aws_lambda_function" "upload_audit" {
  function_name    = local.function_name
  description      = "Records upload category, size, and image dimensions for private locker documents"
  role             = data.aws_iam_role.upload_audit.arn
  runtime          = "python3.12"
  handler          = "lambda_function.lambda_handler"
  timeout          = 5
  memory_size      = 128
  architectures    = ["x86_64"]
  filename         = data.archive_file.upload_audit.output_path
  source_code_hash = data.archive_file.upload_audit.output_base64sha256

  depends_on = [aws_iam_role_policy.image_read]

  lifecycle {
    prevent_destroy = true
  }
}

import {
  to = aws_s3_bucket_notification.upload_audit
  id = local.bucket_name
}

# Keep the existing S3 invocation permission attached in AWS.
resource "aws_s3_bucket_notification" "upload_audit" {
  bucket = local.bucket_name

  lambda_function {
    id                  = "family-locker-audit-docs-put"
    lambda_function_arn = aws_lambda_function.upload_audit.arn
    events              = ["s3:ObjectCreated:Put"]
    filter_prefix       = "docs/"
  }

  lifecycle {
    prevent_destroy = true
  }
}
