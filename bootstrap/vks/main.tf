terraform {
  backend "http" {}

  required_providers {
    kubernetes = {
      source = "hashicorp/kubernetes"
      # 3.2.1 fixed creating a kubernetes_secret_v1 with data_wo.
      version = ">= 3.2.1"
    }
    helm = {
      source  = "hashicorp/helm"
      version = ">= 3.0"
    }
  }
}

locals {
  # <network>-<env>-<color> -> ["<network>", "<env>", "<color>"]
  cluster_parts = split("-", var.cluster_name)
  cluster_env   = local.cluster_parts[1]
  cluster_color = local.cluster_parts[2]

  harbor_dockerconfigjson = jsonencode({
    auths = {
      (var.harbor_host) = {
        username = var.harbor_robot_username
        password = var.harbor_robot_token
        auth     = base64encode("${var.harbor_robot_username}:${var.harbor_robot_token}")
      }
    }
  })
}

provider "kubernetes" {
  config_path = var.kubeconfig_path
}

provider "helm" {
  kubernetes = {
    config_path = var.kubeconfig_path
  }
}

# The bootstrap Job's namespace and its Harbor credentials exist before the
# module runs: the module only mounts an existing Secret. The value is
# write-only, so it never enters the state; bump bootstrap_revision to rewrite
# it after a rotation, as for the module's own secrets.
resource "kubernetes_namespace_v1" "bootstrap" {
  metadata {
    name = "flux-operator-bootstrap"
  }
}

resource "kubernetes_secret_v1" "bootstrap_registry" {
  metadata {
    name      = "harbor-pull"
    namespace = kubernetes_namespace_v1.bootstrap.metadata[0].name
  }
  type             = "kubernetes.io/dockerconfigjson"
  data_wo          = { ".dockerconfigjson" = local.harbor_dockerconfigjson }
  data_wo_revision = var.bootstrap_revision
}

module "flux_operator_bootstrap" {
  # For air-gapped environments, mirror this module to internal GitLab and update source:
  # source = "git::https://<gitlab-host>/mirrors/terraform-kubernetes-flux-operator-bootstrap.git?ref=v0.11.0"
  source  = "controlplaneio-fluxcd/flux-operator-bootstrap/kubernetes"
  version = "~> 0.11.0"

  revision = var.bootstrap_revision

  bootstrap_namespace        = kubernetes_namespace_v1.bootstrap.metadata[0].name
  create_bootstrap_namespace = false

  # The Job's helm pull of the operator chart logs in to Harbor with
  # bootstrap_registry. The module (0.11.0 is the latest) still gives the Job
  # no imagePullSecrets and no CA input, so the nodes must pull this image from
  # Harbor with their own registry credentials, and the helm pull trusts only
  # the CAs inside the image (#24; the CA input is upstream PR
  # controlplaneio-fluxcd/terraform-kubernetes-flux-operator-bootstrap#123).
  job = {
    image = {
      repository = "${var.harbor_host}/${var.harbor_project}/${var.harbor_bootstrap_image}"
    }
    registry_credentials_secret = {
      name = kubernetes_secret_v1.bootstrap_registry.metadata[0].name
    }
  }

  gitops_resources = {
    operator_chart = {
      repository = "${var.harbor_host}/${var.harbor_project}/${var.harbor_operator_chart}"
      version    = var.flux_operator_version
      # The image `flux operator distro mirror` copied next to the chart, and
      # trust in the Harbor CA (managed secret harbor-ca) for the OCI artifacts
      # the operator pulls from Harbor; Go still loads the system roots from
      # /etc/ssl/certs. Keep in step with shared/resourcesets/operator.yaml.
      values_yaml = yamlencode({
        image = {
          repository  = "${var.harbor_host}/${var.harbor_project}/flux/flux-operator"
          pullSecrets = [{ name = "harbor-pull" }]
        }
        extraVolumes      = [{ name = "harbor-ca", secret = { secretName = "harbor-ca" } }]
        extraVolumeMounts = [{ name = "harbor-ca", mountPath = "/etc/harbor-ca", readOnly = true }]
        extraEnvs         = [{ name = "SSL_CERT_FILE", value = "/etc/harbor-ca/ca.crt" }]
      })
    }
    instance_yaml = templatefile("${path.root}/../../clusters/${local.cluster_env}/flux-system/fluxinstance.yaml", {
      HARBOR_HOST    = var.harbor_host
      HARBOR_PROJECT = var.harbor_project
      GIT_REPO_URL   = var.git_repo_url
      STORAGE_CLASS  = var.storage_class
    })
  }

  managed_resources = {
    secrets_yaml = <<-YAML
      apiVersion: v1
      kind: Secret
      metadata:
        name: flux-system
      type: Opaque
      stringData:
        username: '${replace(var.gitlab_deploy_token_username, "'", "''")}'
        password: '${replace(var.gitlab_deploy_token, "'", "''")}'
      ---
      apiVersion: v1
      kind: Secret
      metadata:
        name: harbor-pull
      type: kubernetes.io/dockerconfigjson
      stringData:
        .dockerconfigjson: '${replace(local.harbor_dockerconfigjson, "'", "''")}'
      ${local.cluster_env == "management" && var.image_automation_git_token != "" ? <<-PUSH
      ---
      apiVersion: v1
      kind: Secret
      metadata:
        name: image-automation-push
      type: Opaque
      stringData:
        username: '${replace(var.image_automation_git_token_username, "'", "''")}'
        password: '${replace(var.image_automation_git_token, "'", "''")}'
      PUSH
    : ""}
      ---
      apiVersion: v1
      kind: Secret
      metadata:
        name: harbor-ca
      type: Opaque
      stringData:
        ca.crt: |
          ${indent(4, trimspace(var.harbor_ca))}
      ${local.cluster_env == "management" && var.devcontainer_deploy_token != "" ? <<-DEVC
      ---
      apiVersion: v1
      kind: Secret
      metadata:
        name: devcontainer-git
      type: Opaque
      stringData:
        username: '${replace(var.devcontainer_deploy_token_username, "'", "''")}'
        password: '${replace(var.devcontainer_deploy_token, "'", "''")}'
      DEVC
    : ""}
      ${local.cluster_env == "management" && var.devcontainer_push_token != "" ? <<-DEVCPUSH
      ---
      apiVersion: v1
      kind: Secret
      metadata:
        name: devcontainer-git-push
      type: Opaque
      stringData:
        username: '${replace(var.devcontainer_push_token_username, "'", "''")}'
        password: '${replace(var.devcontainer_push_token, "'", "''")}'
      DEVCPUSH
    : ""}
      ${var.sops_age_key != "" ? <<-SOPS
      ---
      apiVersion: v1
      kind: Secret
      metadata:
        name: sops-age
      type: Opaque
      stringData:
        age.agekey: |
          ${indent(4, trimspace(var.sops_age_key))}
      SOPS
  : ""}
    YAML

  runtime_info = {
    labels = {
      "reconcile.fluxcd.io/watch" = "Enabled"
    }
    data = merge(
      {
        NETWORK_DOMAIN = var.network_domain
        CLUSTER_NAME   = var.cluster_name
        CLUSTER_ENV    = local.cluster_env
        CLUSTER_COLOR  = local.cluster_color
        HARBOR_HOST    = var.harbor_host
        HARBOR_PROJECT = var.harbor_project
        GIT_REPO_URL   = var.git_repo_url
        STORAGE_CLASS  = var.storage_class
      },
      local.cluster_env == "management" ? {
        DEVCONTAINER_REPO_URL = var.devcontainer_repo_url
        # Site Config for the Devcontainer Pods (k8scontainer's site-config),
        # base64 so multi-line values survive substitution. Login shells source
        # site.env, so values are single-quoted. Never empty: Flux
        # substitutes after kustomize drops quotes, so "" would become null.
        DEVCONTAINER_SITE_ENV_B64 = base64encode(join("", concat(
          ["# Site Config from bootstrap (devcontainer_site_env)\n"],
          [for k in sort(keys(var.devcontainer_site_env)) : "${k}='${replace(var.devcontainer_site_env[k], "'", "'\\''")}'\n"]
        )))
        DEVCONTAINER_SITE_CA_B64     = base64encode(coalesce(var.devcontainer_site_ca, var.harbor_ca))
        DEVCONTAINER_GATEWAY_ADDRESS = var.devcontainer_gateway_address
        DEVCONTAINER_POD_CIDR        = var.devcontainer_pod_cidr
      } : {}
    )
  }
}
}
