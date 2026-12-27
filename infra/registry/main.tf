terraform {
  required_version = ">= 1.13.0, < 2.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

variable "expected_account_id" {
  type = string
}

provider "aws" {
  region              = "ap-southeast-2"
  allowed_account_ids = [var.expected_account_id]
  default_tags {
    tags = { Project = "family-document-locker" }
  }
}

resource "aws_ecr_repository" "locker" {
  name                 = "family-document-locker"
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }
}

output "repository_url" {
  value = aws_ecr_repository.locker.repository_url
}
