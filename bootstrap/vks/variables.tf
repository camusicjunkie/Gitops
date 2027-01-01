variable "cluster_name" {
  type        = string
  description = "CAPI Cluster name: <env>-<color>, the same on every network"

  validation {
    condition     = can(regex("^(staging|production|management)-(blue|green)$", var.cluster_name))
    error_message = "Use <env>-<color>, e.g. staging-green."
  }
}

variable "kubeconfig_path" {
  type        = string
  description = "Path to the target cluster's kubeconfig (written by the pipeline)"
}

variable "network" {
  type        = string
  description = "Name of the network, e.g. connected or disconnected, as CLUSTER_NETWORK in flux-runtime-info: picks its file in shared/resourcesets/trustedca/. Set per GitLab instance."

  validation {
    condition     = can(regex("^[a-z0-9]+$", var.network))
    error_message = "network must be lowercase letters and digits, e.g. connected."
  }
}

variable "network_domain" {
  type        = string
  description = "Network DNS suffix (e.g. corp.local). Set per GitLab instance, never committed."
}

variable "bootstrap_revision" {
  type        = number
  default     = 1
  description = "Bump to force the bootstrap Job to re-run without other changes"
}

variable "harbor_host" {
  type        = string
  description = "Container registry host (from GitLab Harbor integration HARBOR_HOST)"
}

variable "harbor_project" {
  type        = string
  default     = "platform"
  description = "Harbor project name (from GitLab Harbor integration HARBOR_PROJECT)"
}

variable "harbor_bootstrap_image" {
  type        = string
  default     = "flux/flux-operator-bootstrap"
  description = "Image path for flux-operator-bootstrap inside <harbor_host>/<harbor_project>"
}

variable "flux_operator_version" {
  type        = string
  default     = null
  description = "flux-operator chart and image version. Null reads bootstrap/fluxoperatorversion, the release bootstrap/mirror/mirror.sh mirrors."
}

variable "harbor_operator_chart" {
  type        = string
  default     = "flux/charts/flux-operator"
  description = "Chart path for flux-operator inside <harbor_host>/<harbor_project>"
}

variable "git_repo_url" {
  type        = string
  description = "Fleet Git repository URL for Flux sync. Set per GitLab instance, never committed."
}

variable "storage_class" {
  type        = string
  description = "StorageClass for the cluster's PVCs: source-controller's storage (FluxInstance spec.storage.class) and, as STORAGE_CLASS in flux-runtime-info, every app volume. VKS: workloadsgeneric (set in .gitlab-ci.yml); the kind lab: standard. No default, so a cluster never gets another environment's class."

  validation {
    condition     = can(regex("^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$", var.storage_class))
    error_message = "storage_class must be a StorageClass name, e.g. workloadsgeneric."
  }
}

variable "gitlab_deploy_token_username" {
  type      = string
  sensitive = true
}

variable "gitlab_deploy_token" {
  type      = string
  sensitive = true
}

variable "image_automation_git_token_username" {
  type      = string
  sensitive = true
  default   = ""
}

variable "image_automation_git_token" {
  type        = string
  sensitive   = true
  default     = ""
  description = "GitLab Project/Group Access Token (write_repository scope) for ImageUpdateAutomation; stored as image-automation-push on management clusters only"
}

variable "harbor_ca" {
  type        = string
  description = "PEM CA of Harbor's certificate (stored as harbor-ca in flux-system, key ca.crt). Required on every cluster: every ImageRepository and OCIRepository trusts Harbor through it, since Flux's controllers do not see the nodes' trust."

  validation {
    condition     = trimspace(var.harbor_ca) != ""
    error_message = "harbor_ca must be the PEM CA of Harbor's certificate."
  }
}

variable "devcontainer_repo_url" {
  type        = string
  default     = ""
  description = "Devcontainer repository URL (k8scontainer) on this network's GitLab, as DEVCONTAINER_REPO_URL in flux-runtime-info. Management clusters only. Set per GitLab instance, never committed."
}

variable "devcontainer_site_env" {
  type        = map(string)
  default     = {}
  description = "Site Config site.env for the Devcontainer Pods (KLOGIN_SERVERS, KLOGIN_NAMESPACES, KLOGIN_CLUSTERS, KLOGIN_INSECURE, AI_GATEWAY_URL), as DEVCONTAINER_SITE_ENV_B64 in flux-runtime-info. Management clusters only. Never committed."
  validation {
    condition     = alltrue([for k, v in var.devcontainer_site_env : can(regex("^[A-Z_][A-Z0-9_]*$", k)) && !can(regex("[\\r\\n]", v))])
    error_message = "devcontainer_site_env keys must be shell variable names and values single lines."
  }
}

variable "devcontainer_site_ca" {
  type        = string
  default     = ""
  description = "PEM CA certificates the Devcontainer Pods trust (Site Config site-ca.crt), as DEVCONTAINER_SITE_CA_B64. Empty: harbor_ca. Management clusters only."
}

variable "devcontainer_gateway_address" {
  type        = string
  default     = ""
  description = "IP address to pin on the Devcontainer Pods' shared Gateway (the Roster's gatewayAddress), as DEVCONTAINER_GATEWAY_ADDRESS. Give it a DNS name in Infoblox. Empty: the Roster's default `none`, and the load balancer picks one, which can change if the Gateway is recreated. Management clusters only."
  validation {
    condition     = var.devcontainer_gateway_address == "" || (can(regex("^[0-9]+(\\.[0-9]+){3}$", var.devcontainer_gateway_address)) && can(cidrhost("${var.devcontainer_gateway_address}/32", 0)))
    error_message = "devcontainer_gateway_address must be empty or an IPv4 address."
  }
}

variable "devcontainer_pod_cidr" {
  type        = string
  default     = "192.168.0.0/16"
  description = "The management cluster's Pod CIDR, which the Devcontainer Pods' NetworkPolicy keeps them from reaching, as DEVCONTAINER_POD_CIDR. Default: VKS's default Pod network. Management clusters only."
  validation {
    condition     = can(cidrnetmask(var.devcontainer_pod_cidr))
    error_message = "devcontainer_pod_cidr must be an IPv4 CIDR."
  }
}

variable "devcontainer_deploy_token_username" {
  type      = string
  sensitive = true
  default   = ""
}

variable "devcontainer_deploy_token" {
  type        = string
  sensitive   = true
  default     = ""
  description = "read_repository token for the devcontainer repository (stored as devcontainer-git in flux-system); management clusters only"
}

variable "devcontainer_push_token_username" {
  type      = string
  sensitive = true
  default   = ""
}

variable "devcontainer_push_token" {
  type        = string
  sensitive   = true
  default     = ""
  description = "write_repository token for the devcontainer repository's image automation (stored as devcontainer-git-push in flux-system); management clusters only"
}

variable "harbor_robot_username" {
  type      = string
  sensitive = true
}

variable "harbor_robot_token" {
  type      = string
  sensitive = true
}

variable "sops_age_key" {
  type        = string
  sensitive   = true
  default     = ""
  description = "Private age key for Flux SOPS decryption (stored as sops-age Secret in flux-system)"
}

variable "gitlab_notification_token" {
  type        = string
  sensitive   = true
  description = "Project Access Token (api scope) of this network's GitLab, with which Flux posts commit statuses (stored as gitlab-notification in flux-system)"

  validation {
    condition     = var.gitlab_notification_token != ""
    error_message = "gitlab_notification_token must not be empty."
  }
}

# The next four are required on workload clusters. A management cluster runs neither
# cert-manager nor Keycloak and ignores them.
variable "internal_ca_cert" {
  type        = string
  default     = ""
  description = "PEM certificate of this network's internal CA (tls.crt of internal-ca-keypair). Workload clusters only."

  # The issuer may only switch to a CA the apps already trust. During a rotation the file
  # holds both, so this passes for the old and the new one.
  validation {
    condition = startswith(var.cluster_name, "management-") || (trimspace(var.internal_ca_cert) != "" && strcontains(
      try(replace(file("${path.root}/../../shared/resourcesets/trustedca/${var.network}.yaml"), "/\\s/", ""), ""),
      replace(var.internal_ca_cert, "/\\s/", "")
    ))
    error_message = "internal_ca_cert must be the PEM certificate of this network's internal CA, and be in shared/resourcesets/trustedca/<network>.yaml."
  }
}

variable "internal_ca_key_b64" {
  type        = string
  sensitive   = true
  default     = ""
  description = "Base64 of the PEM private key of this network's internal CA (tls.key of internal-ca-keypair): one line, so GitLab can mask it. Workload clusters only."

  validation {
    condition     = startswith(var.cluster_name, "management-") || can(regex("^-----BEGIN [A-Z ]*PRIVATE KEY-----", base64decode(var.internal_ca_key_b64)))
    error_message = "internal_ca_key_b64 must be the base64 of a PEM private key."
  }
}

variable "ad_bind_password" {
  type        = string
  sensitive   = true
  default     = ""
  description = "Password of the account Keycloak binds to Active Directory with (stored as activedirectory-bind). Workload clusters only."

  validation {
    condition     = startswith(var.cluster_name, "management-") || (var.ad_bind_password != "" && !can(regex("^[{\\[]|\\$\\(", var.ad_bind_password)))
    error_message = "ad_bind_password must be set, not start with { or [, and not hold $(: keycloak-config-cli would read those as YAML or a variable."
  }
}

variable "active_directory" {
  type = object({
    connection_url       = string
    bind_dn              = string
    server_admins_dn     = string
    server_admins_old_dn = string
    users_dn             = string
    groups_dn            = string
    stigman_admins_group = string
  })
  default     = null
  description = "This network's Active Directory, as AD_* in flux-runtime-info: apps/sso/configs/configcli/readme.md describes each field. Workload clusters only. Never committed."

  # The realm files put each value in a single-quoted YAML string, and config-cli expands $(...).
  validation {
    condition = startswith(var.cluster_name, "management-") || (var.active_directory != null && try(alltrue([
      for value in values(var.active_directory) : can(regex("^[^'\\r\\n$]+$", value))
    ]), false))
    error_message = "active_directory needs every field, each a single line without ' or $."
  }
}
