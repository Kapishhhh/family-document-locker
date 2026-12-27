terraform {
  required_version = ">= 1.13.0, < 2.0"
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 6.0" }
    random = { source = "hashicorp/random", version = "~> 3.7" }
  }
}

variable "expected_account_id" {
  type = string
}

variable "operator_cidr" {
  description = "Public IPv4 CIDR allowed to reach the demo web and Kubernetes API endpoints."
  type        = string

  validation {
    condition     = can(cidrnetmask(var.operator_cidr)) && var.operator_cidr != "0.0.0.0/0"
    error_message = "Use a restricted IPv4 CIDR, typically your public IPv4 address followed by /32."
  }
}

variable "kubernetes_version" {
  type    = string
  default = "1.35"
}

provider "aws" {
  region              = "ap-southeast-2"
  allowed_account_ids = [var.expected_account_id]
  default_tags {
    tags = { Project = "family-document-locker" }
  }
}

data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "demo" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }

  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}

resource "aws_s3_bucket" "demo" {
  bucket_prefix = "family-locker-demo-"
}

resource "aws_s3_bucket_public_access_block" "demo" {
  bucket                  = aws_s3_bucket.demo.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

ephemeral "random_password" "session" {
  length  = 64
  special = false
}

resource "aws_ssm_parameter" "session" {
  name             = "/family-document-locker/demo/session-key"
  type             = "SecureString"
  value_wo         = ephemeral.random_password.session.result
  value_wo_version = 1
}

data "aws_iam_policy_document" "locker_bucket" {
  statement {
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.demo.arn]
  }

  statement {
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = [for prefix in ["docs", "folders", "users"] : "${aws_s3_bucket.demo.arn}/${prefix}/*"]
  }
}

locals {
  ec2_trust = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ec2.amazonaws.com" } }]
  })
}

output "demo_bucket" {
  value = aws_s3_bucket.demo.id
}

output "session_parameter" {
  value = aws_ssm_parameter.session.name
}
