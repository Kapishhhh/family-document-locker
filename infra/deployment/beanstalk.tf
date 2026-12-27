data "aws_elastic_beanstalk_solution_stack" "python" {
  most_recent = true
  name_regex  = "64bit Amazon Linux 2023 v[0-9.]+ running Python 3\\.12"
}

resource "aws_security_group" "beanstalk" {
  name   = "family-locker-demo-web"
  vpc_id = data.aws_vpc.default.id
}

resource "aws_vpc_security_group_ingress_rule" "beanstalk" {
  security_group_id = aws_security_group.beanstalk.id
  cidr_ipv4         = var.operator_cidr
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
}

resource "aws_vpc_security_group_egress_rule" "beanstalk" {
  security_group_id = aws_security_group.beanstalk.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

resource "aws_security_group" "database" {
  name   = "family-locker-demo-db"
  vpc_id = data.aws_vpc.default.id
}

resource "aws_vpc_security_group_ingress_rule" "database" {
  security_group_id            = aws_security_group.database.id
  referenced_security_group_id = aws_security_group.beanstalk.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_db_subnet_group" "demo" {
  name       = "family-locker-demo"
  subnet_ids = data.aws_subnets.demo.ids
}

resource "aws_db_instance" "demo" {
  identifier                  = "family-locker-demo"
  engine                      = "postgres"
  engine_version              = "17"
  instance_class              = "db.t4g.micro"
  allocated_storage           = 20
  storage_type                = "gp3"
  storage_encrypted           = true
  db_name                     = "locker"
  username                    = "lockeradmin"
  manage_master_user_password = true
  db_subnet_group_name        = aws_db_subnet_group.demo.name
  vpc_security_group_ids      = [aws_security_group.database.id]
  publicly_accessible         = false
  backup_retention_period     = 1
  skip_final_snapshot         = true
}

resource "aws_iam_role" "beanstalk_service" {
  name = "family-locker-beanstalk-service"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "elasticbeanstalk.amazonaws.com" }
      Condition = { StringEquals = { "sts:ExternalId" = "elasticbeanstalk" } }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "beanstalk_health" {
  role       = aws_iam_role.beanstalk_service.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSElasticBeanstalkEnhancedHealth"
}

resource "aws_iam_role" "beanstalk_instance" {
  name               = "family-locker-beanstalk-instance"
  assume_role_policy = local.ec2_trust
}

resource "aws_iam_instance_profile" "beanstalk" {
  name = "family-locker-beanstalk-instance"
  role = aws_iam_role.beanstalk_instance.name
}

resource "aws_iam_role_policy_attachment" "beanstalk_web" {
  role       = aws_iam_role.beanstalk_instance.name
  policy_arn = "arn:aws:iam::aws:policy/AWSElasticBeanstalkWebTier"
}

resource "aws_iam_role_policy" "beanstalk_bucket" {
  role   = aws_iam_role.beanstalk_instance.name
  name   = "locker-storage"
  policy = data.aws_iam_policy_document.locker_bucket.json
}

resource "aws_iam_role_policy" "beanstalk_app" {
  role = aws_iam_role.beanstalk_instance.name
  name = "locker-app-configuration"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:GetObject"], Resource = aws_s3_object.beanstalk.arn },
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = aws_db_instance.demo.master_user_secret[0].secret_arn },
      { Effect = "Allow", Action = ["ssm:GetParameter", "ssm:GetParameters"], Resource = aws_ssm_parameter.session.arn },
    ]
  })
}

resource "aws_elastic_beanstalk_application" "locker" {
  name = "family-document-locker"
}

locals {
  bundle_path = "${path.module}/../../locker-eb.zip"
  bundle_id   = substr(filesha256(local.bundle_path), 0, 16)
}

resource "aws_s3_object" "beanstalk" {
  bucket = aws_s3_bucket.demo.id
  key    = "deploy/locker-${local.bundle_id}.zip"
  source = local.bundle_path

  lifecycle {
    create_before_destroy = true
  }

  depends_on = [aws_s3_bucket_public_access_block.demo]
}

resource "aws_elastic_beanstalk_application_version" "locker" {
  name        = "locker-${local.bundle_id}"
  application = aws_elastic_beanstalk_application.locker.name
  bucket      = aws_s3_bucket.demo.id
  key         = aws_s3_object.beanstalk.key

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_elastic_beanstalk_environment" "locker" {
  name                   = "family-locker-demo"
  application            = aws_elastic_beanstalk_application.locker.name
  solution_stack_name    = data.aws_elastic_beanstalk_solution_stack.python.name
  version_label          = aws_elastic_beanstalk_application_version.locker.name
  wait_for_ready_timeout = "30m"

  dynamic "setting" {
    for_each = flatten([for namespace, options in {
      "aws:elasticbeanstalk:environment" = {
        EnvironmentType = "SingleInstance"
        ServiceRole     = aws_iam_role.beanstalk_service.name
      }
      "aws:autoscaling:launchconfiguration" = {
        IamInstanceProfile             = aws_iam_instance_profile.beanstalk.name
        SecurityGroups                 = aws_security_group.beanstalk.id
        DisableDefaultEC2SecurityGroup = "true"
        DisableIMDSv1                  = "true"
      }
      "aws:ec2:instances" = { InstanceTypes = "t3.micro" }
      "aws:ec2:vpc" = {
        VPCId                    = data.aws_vpc.default.id
        Subnets                  = join(",", sort(data.aws_subnets.demo.ids))
        AssociatePublicIpAddress = "true"
      }
      "aws:elasticbeanstalk:application:environment" = {
        AWS_REGION      = "ap-southeast-2"
        S3_BUCKET_NAME  = aws_s3_bucket.demo.id
        STORAGE_BACKEND = "s3"
        PGHOST          = aws_db_instance.demo.address
        PGDATABASE      = aws_db_instance.demo.db_name
        PORT            = "8000"
      }
      "aws:elasticbeanstalk:application:environmentsecrets" = {
        SECRET_KEY           = aws_ssm_parameter.session.arn
        DATABASE_CREDENTIALS = aws_db_instance.demo.master_user_secret[0].secret_arn
      }
      "aws:elasticbeanstalk:healthreporting:system" = { SystemType = "enhanced" }
      } : [for name, value in options : {
        namespace = namespace
        name      = name
        value     = value
      }]
    ])
    content {
      namespace = setting.value.namespace
      name      = setting.value.name
      value     = setting.value.value
    }
  }

  depends_on = [aws_iam_role_policy_attachment.beanstalk_health, aws_iam_role_policy_attachment.beanstalk_web,
    aws_iam_role_policy.beanstalk_app, aws_iam_role_policy.beanstalk_bucket, aws_vpc_security_group_ingress_rule.beanstalk,
  aws_vpc_security_group_egress_rule.beanstalk, aws_vpc_security_group_ingress_rule.database]
}

output "beanstalk_endpoint" {
  value = aws_elastic_beanstalk_environment.locker.cname
}

output "postgresql_instance" {
  value = aws_db_instance.demo.identifier
}
