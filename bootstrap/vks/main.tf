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
  cluster_parts   = split("-", var.cluster_name)
  cluster_network = local.cluster_parts[0]
  cluster_env     = local.cluster_parts[1]
  cluster_color   = local.cluster_parts[2]

  # The release bootstrap/mirror/mirror.sh mirrors, unless the variable pins one.
  flux_operator_version = coalesce(var.flux_operator_version, trimspace(file("${path.root}/../fluxoperatorversion")))

  harbor_dockerconfigjson = jsonencode({
    auths = {
      (var.harbor_host) = {
        username = var.harbor_robot_username
        password = var.harbor_robot_token
        auth     = base64encode("${var.harbor_robot_username}:${var.harbor_robot_token}")
      }
    }
  })

  # Every Secret the module writes into flux-system, and when a cluster gets
  # it. A management cluster gets the three token Secrets whose token is set, a
  # workload cluster the two its namespaces ResourceSet copies on to
  # cert-manager and sso (shared/resourcesets/namespaces.yaml).
  # yamlencode does the quoting, so a value reaches the Secret as given. The
  # PEM values keep the form a YAML block scalar gave them: trimmed, one
  # trailing newline.
  is_management = local.cluster_env == "management"
  managed_secrets = {
    flux-system = {
      create = true
      type   = "Opaque"
      data   = { username = var.gitlab_deploy_token_username, password = var.gitlab_deploy_token }
    }
    harbor-pull = {
      create = true
      type   = "kubernetes.io/dockerconfigjson"
      data   = { ".dockerconfigjson" = local.harbor_dockerconfigjson }
    }
    harbor-ca = {
      create = true
      type   = "Opaque"
      data   = { "ca.crt" = "${trimspace(var.harbor_ca)}\n" }
    }
    gitlab-notification = {
      create = true
      type   = "Opaque"
      data   = { token = var.gitlab_notification_token }
    }
    internal-ca-keypair = {
      create = !local.is_management
      type   = "kubernetes.io/tls"
      data = {
        "tls.crt" = "${trimspace(var.internal_ca_cert)}\n"
        "tls.key" = "${trimspace(base64decode(var.internal_ca_key_b64))}\n"
      }
    }
    activedirectory-bind = {
      create = !local.is_management
      type   = "Opaque"
      data   = { password = var.ad_bind_password }
    }
    image-automation-push = {
      create = local.is_management && var.image_automation_git_token != ""
      type   = "Opaque"
      data   = { username = var.image_automation_git_token_username, password = var.image_automation_git_token }
    }
    devcontainer-git = {
      create = local.is_management && var.devcontainer_deploy_token != ""
      type   = "Opaque"
      data   = { username = var.devcontainer_deploy_token_username, password = var.devcontainer_deploy_token }
    }
    devcontainer-git-push = {
      create = local.is_management && var.devcontainer_push_token != ""
      type   = "Opaque"
      data   = { username = var.devcontainer_push_token_username, password = var.devcontainer_push_token }
    }
    sops-age = {
      create = var.sops_age_key != ""
      type   = "Opaque"
      data   = { "age.agekey" = "${trimspace(var.sops_age_key)}\n" }
    }
  }

  managed_secrets_yaml = join("---\n", [
    for name, secret in local.managed_secrets : yamlencode({
      apiVersion = "v1"
      kind       = "Secret"
      metadata   = { name = name }
      type       = secret.type
      stringData = secret.data
    }) if secret.create
  ])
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
      version    = local.flux_operator_version
      # The Harbor image and Harbor CA values, the same file the flux-operator
      # HelmRelease reads through the flux-operator-values ConfigMap.
      values_yaml = templatefile("${path.root}/../../shared/resourcesets/operator/values.yaml", {
        HARBOR_HOST    = var.harbor_host
        HARBOR_PROJECT = var.harbor_project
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
    secrets_yaml = local.managed_secrets_yaml

    runtime_info = {
      labels = {
        "reconcile.fluxcd.io/watch" = "Enabled"
      }
      data = merge(
        {
          NETWORK_DOMAIN = var.network_domain
          CLUSTER_NAME   = var.cluster_name
          # Picks the network's file in shared/resourcesets/trustedca/.
          CLUSTER_NETWORK = local.cluster_network
          CLUSTER_ENV     = local.cluster_env
          CLUSTER_COLOR   = local.cluster_color
          HARBOR_HOST     = var.harbor_host
          HARBOR_PROJECT  = var.harbor_project
          GIT_REPO_URL    = var.git_repo_url
          STORAGE_CLASS   = var.storage_class
        },
        local.is_management ? {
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
        } : {},
        local.is_management ? {} : {
          # Keycloak's Active Directory (apps/sso/configs/configcli/realm/).
          AD_CONNECTION_URL       = var.active_directory.connection_url
          AD_BIND_DN              = var.active_directory.bind_dn
          AD_SERVER_ADMINS_DN     = var.active_directory.server_admins_dn
          AD_SERVER_ADMINS_OLD_DN = var.active_directory.server_admins_old_dn
          AD_USERS_DN             = var.active_directory.users_dn
          AD_GROUPS_DN            = var.active_directory.groups_dn
          AD_STIGMAN_ADMINS_GROUP = var.active_directory.stigman_admins_group
        }
      )
    }
  }
}
