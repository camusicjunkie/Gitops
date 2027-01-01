# The Secrets OpenTofu hands the bootstrap module as managed_resources.secrets_yaml:
# which ones each cluster type gets, and that every value reaches the cluster
# unchanged. Run from bootstrap/vks: tofu init -backend=false && tofu test
# Nothing here reaches a cluster: the providers are mocked and the module is
# replaced, so the run only evaluates this root module.

mock_provider "kubernetes" {}
mock_provider "helm" {}

override_module {
  target = module.flux_operator_bootstrap
}

variables {
  cluster_name                 = "staging-green"
  network                      = "connected"
  kubeconfig_path              = "/nonexistent/kubeconfig"
  network_domain               = "corp.example.test"
  harbor_host                  = "harbor.example.test"
  git_repo_url                 = "https://gitlab.example.test/platform/gitops.git"
  storage_class                = "standard"
  gitlab_deploy_token_username = "deploy-user"
  gitlab_deploy_token          = "deploy-token"
  harbor_robot_username        = "robot-bootstrap"
  harbor_robot_token           = "robot-token"
  harbor_ca                    = "\n-----BEGIN CERTIFICATE-----\nMIIBharbor\n-----END CERTIFICATE-----\n\n"
  sops_age_key                 = ""
  gitlab_notification_token    = "notify-token"
  # The public certificate in shared/resourcesets/trustedca/connected.yaml, which the variable's
  # validation compares it with. The key is not a real one.
  internal_ca_cert    = "-----BEGIN CERTIFICATE-----\nMIIBfzCCASSgAwIBAgIUV4qax3Wyp1QqblZb/6913GHQmS0wCgYIKoZIzj0EAwIw\nHTEbMBkGA1UEAwwSR2l0b3BzIEludGVybmFsIENBMB4XDTI2MTEyOTExNDkwNFoX\nDTM2MTEyNjExNDkwNFowHTEbMBkGA1UEAwwSR2l0b3BzIEludGVybmFsIENBMFkw\nEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEOMeYE+q9WpdARYYxbQmXKfjBBGI6rj6C\nfWaKSubROz1fALR6bN6PNRBY15522ER8SFMNeN4DOfCN2ml20966R6NCMEAwDwYD\nVR0TAQH/BAUwAwEB/zAOBgNVHQ8BAf8EBAMCAQYwHQYDVR0OBBYEFCCUithZ3a1f\nQwy8/ey3T3wECz+2MAoGCCqGSM49BAMCA0kAMEYCIQCbZnfyPSVIDX6ukwtBU4rv\nVUWKOOXJROGpxm4AzhilbQIhAOsm69hiRt6wW4GdMBKsmhS9GSKuXM3Dg8ToH7FJ\n6Iid\n-----END CERTIFICATE-----\n"
  internal_ca_key_b64 = "LS0tLS1CRUdJTiBQUklWQVRFIEtFWS0tLS0tCk1JSUJmYWtlCi0tLS0tRU5EIFBSSVZBVEUgS0VZLS0tLS0K"
  ad_bind_password    = "bind: 'password'"
  active_directory = {
    connection_url       = "ldap://dc01.example.test:389"
    bind_dn              = "CN=Bind\\, Keycloak,DC=example,DC=test"
    server_admins_dn     = "OU=admins,DC=example,DC=test"
    server_admins_old_dn = "OU=old,DC=example,DC=test"
    users_dn             = "OU=users,DC=example,DC=test"
    groups_dn            = "OU=groups,DC=example,DC=test"
    stigman_admins_group = "stigman-admins"
  }
}

run "workload_cluster_gets_the_shared_secrets" {
  command = plan

  assert {
    condition = { for d in [for s in split("\n---\n", nonsensitive(local.managed_secrets_yaml)) : yamldecode(s) if trimspace(s) != ""] : d.metadata.name => d } == {
      flux-system = {
        apiVersion = "v1"
        kind       = "Secret"
        metadata   = { name = "flux-system" }
        type       = "Opaque"
        stringData = { username = "deploy-user", password = "deploy-token" }
      }
      harbor-pull = {
        apiVersion = "v1"
        kind       = "Secret"
        metadata   = { name = "harbor-pull" }
        type       = "kubernetes.io/dockerconfigjson"
        stringData = {
          ".dockerconfigjson" = "{\"auths\":{\"harbor.example.test\":{\"auth\":\"cm9ib3QtYm9vdHN0cmFwOnJvYm90LXRva2Vu\",\"password\":\"robot-token\",\"username\":\"robot-bootstrap\"}}}"
        }
      }
      harbor-ca = {
        apiVersion = "v1"
        kind       = "Secret"
        metadata   = { name = "harbor-ca" }
        type       = "Opaque"
        stringData = { "ca.crt" = "-----BEGIN CERTIFICATE-----\nMIIBharbor\n-----END CERTIFICATE-----\n" }
      }
      gitlab-notification = {
        apiVersion = "v1"
        kind       = "Secret"
        metadata   = { name = "gitlab-notification" }
        type       = "Opaque"
        stringData = { token = "notify-token" }
      }
      internal-ca-keypair = {
        apiVersion = "v1"
        kind       = "Secret"
        metadata   = { name = "internal-ca-keypair" }
        type       = "kubernetes.io/tls"
        stringData = {
          "tls.crt" = var.internal_ca_cert
          "tls.key" = "-----BEGIN PRIVATE KEY-----\nMIIBfake\n-----END PRIVATE KEY-----\n"
        }
      }
      activedirectory-bind = {
        apiVersion = "v1"
        kind       = "Secret"
        metadata   = { name = "activedirectory-bind" }
        type       = "Opaque"
        stringData = { password = "bind: 'password'" }
      }
    }
    error_message = "A workload cluster without a SOPS key must get exactly the six Secrets every workload cluster has."
  }
}

run "workload_cluster_never_gets_management_tokens" {
  command = plan

  variables {
    image_automation_git_token_username = "push-user"
    image_automation_git_token          = "push-token"
    devcontainer_deploy_token_username  = "devc-user"
    devcontainer_deploy_token           = "devc-token"
    devcontainer_push_token_username    = "devc-push-user"
    devcontainer_push_token             = "devc-push-token"
    sops_age_key                        = "# created: 2026-01-01\nAGE-SECRET-KEY-1TEST\n"
  }

  assert {
    condition     = join(",", keys({ for d in [for s in split("\n---\n", nonsensitive(local.managed_secrets_yaml)) : yamldecode(s) if trimspace(s) != ""] : d.metadata.name => d })) == join(",", ["activedirectory-bind", "flux-system", "gitlab-notification", "harbor-ca", "harbor-pull", "internal-ca-keypair", "sops-age"])
    error_message = "A workload cluster must get only its own six Secrets and sops-age, whatever management tokens are set."
  }

  assert {
    condition = { for d in [for s in split("\n---\n", nonsensitive(local.managed_secrets_yaml)) : yamldecode(s) if trimspace(s) != ""] : d.metadata.name => d }["sops-age"] == {
      apiVersion = "v1"
      kind       = "Secret"
      metadata   = { name = "sops-age" }
      type       = "Opaque"
      stringData = { "age.agekey" = "# created: 2026-01-01\nAGE-SECRET-KEY-1TEST\n" }
    }
    error_message = "sops-age must hold the trimmed age key, ending in one newline."
  }
}

run "management_cluster_gets_every_secret_it_has_a_token_for" {
  command = plan

  variables {
    cluster_name                        = "management-blue"
    image_automation_git_token_username = "push-user"
    image_automation_git_token          = "push-token"
    devcontainer_deploy_token_username  = "devc-user"
    devcontainer_deploy_token           = "devc-token"
    devcontainer_push_token_username    = "devc-push-user"
    devcontainer_push_token             = "devc-push-token"
    sops_age_key                        = "AGE-SECRET-KEY-1TEST"
  }

  assert {
    condition     = join(",", keys({ for d in [for s in split("\n---\n", nonsensitive(local.managed_secrets_yaml)) : yamldecode(s) if trimspace(s) != ""] : d.metadata.name => d })) == join(",", ["devcontainer-git", "devcontainer-git-push", "flux-system", "gitlab-notification", "harbor-ca", "harbor-pull", "image-automation-push", "sops-age"])
    error_message = "A management cluster with every token set must get all eight Secrets, and neither the internal CA's key nor the AD password."
  }

  assert {
    condition = { for k, d in { for d in [for s in split("\n---\n", nonsensitive(local.managed_secrets_yaml)) : yamldecode(s) if trimspace(s) != ""] : d.metadata.name => d } : k => [d.type, d.stringData] if contains(["image-automation-push", "devcontainer-git", "devcontainer-git-push"], k) } == {
      image-automation-push = ["Opaque", { username = "push-user", password = "push-token" }]
      devcontainer-git      = ["Opaque", { username = "devc-user", password = "devc-token" }]
      devcontainer-git-push = ["Opaque", { username = "devc-push-user", password = "devc-push-token" }]
    }
    error_message = "The management-only Secrets must carry their own token pairs."
  }
}

run "management_cluster_skips_secrets_without_a_token" {
  command = plan

  # Nor does it need the variables only workload clusters use.
  variables {
    cluster_name        = "management-blue"
    internal_ca_cert    = ""
    internal_ca_key_b64 = ""
    ad_bind_password    = ""
    active_directory    = null
  }

  assert {
    condition     = join(",", keys({ for d in [for s in split("\n---\n", nonsensitive(local.managed_secrets_yaml)) : yamldecode(s) if trimspace(s) != ""] : d.metadata.name => d })) == join(",", ["flux-system", "gitlab-notification", "harbor-ca", "harbor-pull"])
    error_message = "A management cluster with no optional token and no SOPS key must get only flux-system, harbor-pull, harbor-ca and gitlab-notification."
  }
}

run "values_with_quotes_colons_and_newlines_round_trip" {
  command = plan

  variables {
    cluster_name                        = "management-blue"
    gitlab_deploy_token_username        = "o'brien: \"deploy\""
    gitlab_deploy_token                 = "it's: a token\n  with # a second line\n"
    image_automation_git_token_username = "- push: 'user'"
    image_automation_git_token          = "line one\nline 'two': \"x\""
    harbor_robot_username               = "robot$o'brien"
    harbor_robot_token                  = "tok: 'en'\""
  }

  assert {
    condition = { for k, d in { for d in [for s in split("\n---\n", nonsensitive(local.managed_secrets_yaml)) : yamldecode(s) if trimspace(s) != ""] : d.metadata.name => d } : k => d.stringData if contains(["flux-system", "image-automation-push"], k) } == {
      flux-system           = { username = "o'brien: \"deploy\"", password = "it's: a token\n  with # a second line\n" }
      image-automation-push = { username = "- push: 'user'", password = "line one\nline 'two': \"x\"" }
    }
    error_message = "Token values with quotes, colons and newlines must reach the Secrets unchanged."
  }

  assert {
    condition     = jsondecode({ for d in [for s in split("\n---\n", nonsensitive(local.managed_secrets_yaml)) : yamldecode(s) if trimspace(s) != ""] : d.metadata.name => d }["harbor-pull"].stringData[".dockerconfigjson"]).auths["harbor.example.test"].password == "tok: 'en'\""
    error_message = "The Harbor robot token must reach harbor-pull unchanged."
  }
}

run "workload_cluster_needs_its_network_values" {
  command = plan

  variables {
    internal_ca_cert    = ""
    internal_ca_key_b64 = ""
    ad_bind_password    = ""
    active_directory    = null
  }

  expect_failures = [var.internal_ca_cert, var.internal_ca_key_b64, var.ad_bind_password, var.active_directory]
}

run "internal_ca_missing_from_the_networks_trusted_ca_is_refused" {
  command = plan

  variables {
    internal_ca_cert = "-----BEGIN CERTIFICATE-----\nMIIBother\n-----END CERTIFICATE-----\n"
  }

  expect_failures = [var.internal_ca_cert]
}

run "network_without_a_trusted_ca_file_is_refused" {
  command = plan

  variables {
    network = "nofile"
  }

  expect_failures = [var.internal_ca_cert]
}

run "values_the_realm_files_cannot_hold_are_refused" {
  command = plan

  variables {
    ad_bind_password = "{secret"
    active_directory = {
      connection_url       = "ldap://dc01.example.test:389"
      bind_dn              = "CN=O'Brien,DC=example,DC=test"
      server_admins_dn     = "OU=admins,DC=example,DC=test"
      server_admins_old_dn = "OU=old,DC=example,DC=test"
      users_dn             = "OU=users,DC=example,DC=test"
      groups_dn            = "OU=groups,DC=example,DC=test"
      stigman_admins_group = "stigman-admins"
    }
  }

  expect_failures = [var.ad_bind_password, var.active_directory]
}
