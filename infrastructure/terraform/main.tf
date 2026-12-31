
terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region = "eu-north-1"
}

# VPC - Ana ağımız
resource "aws_vpc" "corebank_vpc" {
  cidr_block = "10.0.0.0/16"

  tags = {
    Name = "corebank-vpc"
  }
}

# Public Subnet
resource "aws_subnet" "corebank_public_subnet" {
  vpc_id                  = aws_vpc.corebank_vpc.id
  cidr_block              = "10.0.1.0/24"
  availability_zone       = "eu-north-1a"
  map_public_ip_on_launch = true

  tags = {
    Name = "corebank-public-subnet"
  }
}

# Private Subnet
resource "aws_subnet" "corebank_private_subnet" {
  vpc_id            = aws_vpc.corebank_vpc.id
  cidr_block        = "10.0.2.0/24"
  availability_zone = "eu-north-1a"

  tags = {
    Name = "corebank-private-subnet"
  }
}

# Internet Gateway
resource "aws_internet_gateway" "corebank_igw" {
  vpc_id = aws_vpc.corebank_vpc.id

  tags = {
    Name = "corebank-igw"
  }
}

# Public Route Table
resource "aws_route_table" "corebank_public_rt" {
  vpc_id = aws_vpc.corebank_vpc.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.corebank_igw.id
  }

  tags = {
    Name = "corebank-public-rt"
  }
}

# Public Subnet - Route Table bağlantısı
resource "aws_route_table_association" "corebank_public_association" {
  subnet_id      = aws_subnet.corebank_public_subnet.id
  route_table_id = aws_route_table.corebank_public_rt.id
}

# Security Group
resource "aws_security_group" "corebank_ec2_sg" {
  name        = "corebank-ec2-sg"
  description = "Security group for CoreBank EC2"
  vpc_id      = aws_vpc.corebank_vpc.id

  ingress {
    description = "Allow SSH from my IP"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = ["31.145.216.80/32"]
  }

  ingress {
    description = "Allow HTTP access"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    description = "Allow HTTPS access"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "corebank-ec2-sg"
  }
}

# EC2 SSH Key Pair
resource "aws_key_pair" "corebank_key" {
  key_name   = "corebank-ec2-key"
  public_key = file(pathexpand("~/.ssh/corebank-ec2.pub"))
}

# EC2 Instance
resource "aws_instance" "corebank_ec2" {
  ami                    = "ami-0f6185fb89017a175"
  instance_type          = "t3.micro"
  subnet_id              = aws_subnet.corebank_public_subnet.id
  vpc_security_group_ids = [aws_security_group.corebank_ec2_sg.id]
  key_name               = aws_key_pair.corebank_key.key_name

  tags = {
    Name = "corebank-ec2"
  }
}

# EC2 Public IP
output "corebank_ec2_public_ip" {
  value = aws_instance.corebank_ec2.public_ip
}

# AWS Account Information
data "aws_caller_identity" "current" {}

# GitHub OIDC Provider
resource "aws_iam_openid_connect_provider" "github" {
  url = "https://token.actions.githubusercontent.com"

  client_id_list = [
    "sts.amazonaws.com"
  ]

  tags = {
    Name = "github-actions-oidc"
  }
}

# GitHub Actions IAM Role
resource "aws_iam_role" "github_actions" {
  name = "CoreBankGitHubActionsRole"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"

    Statement = [{
      Effect = "Allow"

      Principal = {
        Federated = aws_iam_openid_connect_provider.github.arn
      }

      Action = "sts:AssumeRoleWithWebIdentity"

      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
        }

        StringLike = {
          "token.actions.githubusercontent.com:sub" = "repo:mehlikauzuner/corebank-cloud-platform:ref:refs/heads/master"
        }
      }
    }]
  })

  tags = {
    Name = "corebank-github-actions-role"
  }
}

# GitHub Actions SSM Deployment Permissions
resource "aws_iam_role_policy" "github_ssm_deployment" {
  name = "CoreBankSSMDeploymentPolicy"
  role = aws_iam_role.github_actions.id

  policy = jsonencode({
    Version = "2012-10-17"

    Statement = [
      {
        Effect = "Allow"

        Action = [
          "ssm:SendCommand"
        ]

        Resource = [
          "arn:aws:ec2:eu-north-1:${data.aws_caller_identity.current.account_id}:instance/${aws_instance.corebank_ec2.id}",
          "arn:aws:ssm:eu-north-1::document/AWS-RunShellScript"
        ]
      },
      {
        Effect = "Allow"

        Action = [
          "ssm:GetCommandInvocation",
          "ssm:ListCommandInvocations"
        ]

        Resource = "*"
      }
    ]
  })
}

# GitHub Actions Role ARN
output "github_actions_role_arn" {
  value = aws_iam_role.github_actions.arn
}

# EC2 Instance ID
output "corebank_ec2_instance_id" {
  value = aws_instance.corebank_ec2.id
}