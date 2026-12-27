resource "aws_iam_role" "eks_cluster" {
  name = "family-locker-eks-cluster"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "eks.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy_attachment" "eks_cluster" {
  role       = aws_iam_role.eks_cluster.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEKSClusterPolicy"
}

resource "aws_eks_cluster" "locker" {
  name     = "family-locker-demo"
  version  = var.kubernetes_version
  role_arn = aws_iam_role.eks_cluster.arn

  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = true
  }

  vpc_config {
    subnet_ids              = data.aws_subnets.demo.ids
    endpoint_private_access = true
    endpoint_public_access  = true
    public_access_cidrs     = [var.operator_cidr]
  }

  depends_on = [aws_iam_role_policy_attachment.eks_cluster]
}

resource "aws_iam_role" "eks_nodes" {
  name               = "family-locker-eks-node"
  assume_role_policy = local.ec2_trust
}

resource "aws_iam_role_policy_attachment" "eks_nodes" {
  for_each = toset(["AmazonEKSWorkerNodePolicy", "AmazonEKS_CNI_Policy", "AmazonEC2ContainerRegistryPullOnly"])

  role       = aws_iam_role.eks_nodes.name
  policy_arn = "arn:aws:iam::aws:policy/${each.value}"
}

resource "aws_eks_node_group" "locker" {
  cluster_name    = aws_eks_cluster.locker.name
  node_group_name = "locker-demo"
  node_role_arn   = aws_iam_role.eks_nodes.arn
  subnet_ids      = data.aws_subnets.demo.ids
  instance_types  = ["t3.small"]
  ami_type        = "AL2023_x86_64_STANDARD"
  disk_size       = 20

  scaling_config {
    desired_size = 1
    min_size     = 1
    max_size     = 1
  }

  depends_on = [aws_iam_role_policy_attachment.eks_nodes]
}

resource "aws_eks_addon" "pod_identity" {
  cluster_name = aws_eks_cluster.locker.name
  addon_name   = "eks-pod-identity-agent"

  depends_on = [aws_eks_node_group.locker]
}

resource "aws_iam_role" "eks_locker" {
  name = "family-locker-eks-pod"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = ["sts:AssumeRole", "sts:TagSession"]
      Principal = { Service = "pods.eks.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "eks_locker" {
  name   = "locker-storage"
  role   = aws_iam_role.eks_locker.name
  policy = data.aws_iam_policy_document.locker_bucket.json
}

resource "aws_eks_pod_identity_association" "locker" {
  cluster_name    = aws_eks_cluster.locker.name
  namespace       = "default"
  service_account = "family-locker"
  role_arn        = aws_iam_role.eks_locker.arn

  depends_on = [aws_eks_addon.pod_identity, aws_iam_role_policy.eks_locker]
}

output "eks_cluster" {
  value = aws_eks_cluster.locker.name
}
