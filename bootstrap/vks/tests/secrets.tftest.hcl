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
  cluster_name                 = "example-stg-green"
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
    }
    error_message = "A workload cluster without a SOPS key must get exactly flux-system, harbor-pull and harbor-ca."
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
    condition     = join(",", keys({ for d in [for s in split("\n---\n", nonsensitive(local.managed_secrets_yaml)) : yamldecode(s) if trimspace(s) != ""] : d.metadata.name => d })) == join(",", ["flux-system", "harbor-ca", "harbor-pull", "sops-age"])
    error_message = "A workload cluster must get only flux-system, harbor-pull, harbor-ca and sops-age, whatever management tokens are set."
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
    cluster_name                        = "example-mgmt"
    image_automation_git_token_username = "push-user"
    image_automation_git_token          = "push-token"
    devcontainer_deploy_token_username  = "devc-user"
    devcontainer_deploy_token           = "devc-token"
    devcontainer_push_token_username    = "devc-push-user"
    devcontainer_push_token             = "devc-push-token"
    sops_age_key                        = "AGE-SECRET-KEY-1TEST"
  }

  assert {
    condition     = join(",", keys({ for d in [for s in split("\n---\n", nonsensitive(local.managed_secrets_yaml)) : yamldecode(s) if trimspace(s) != ""] : d.metadata.name => d })) == join(",", ["devcontainer-git", "devcontainer-git-push", "flux-system", "harbor-ca", "harbor-pull", "image-automation-push", "sops-age"])
    error_message = "A management cluster with every token set must get all seven Secrets."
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

  variables {
    cluster_name = "example-mgmt"
  }

  assert {
    condition     = join(",", keys({ for d in [for s in split("\n---\n", nonsensitive(local.managed_secrets_yaml)) : yamldecode(s) if trimspace(s) != ""] : d.metadata.name => d })) == join(",", ["flux-system", "harbor-ca", "harbor-pull"])
    error_message = "A management cluster with no optional token and no SOPS key must get only flux-system, harbor-pull and harbor-ca."
  }
}

run "values_with_quotes_colons_and_newlines_round_trip" {
  command = plan

  variables {
    cluster_name                        = "example-mgmt"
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

run "name_without_a_known_ending_is_refused" {
  command = plan

  variables {
    cluster_name = "example-staging-green"
  }

  expect_failures = [var.cluster_name]
}

run "unknown_network_is_refused" {
  command = plan

  variables {
    network = "neta"
  }

  expect_failures = [var.network]
}

run "stg_follows_staging" {
  command = plan

  variables {
    cluster_name = "two-part-stg-blue"
  }

  assert {
    condition     = local.cluster_env == "staging"
    error_message = "two-part-stg-blue must follow clusters/staging."
  }
}

run "prd_follows_production" {
  command = plan

  variables {
    cluster_name = "example-prd-blue"
  }

  assert {
    condition     = local.cluster_env == "production"
    error_message = "example-prd-blue must follow clusters/production."
  }
}

run "mgmt_follows_management" {
  command = plan

  variables {
    cluster_name = "example-mgmt"
  }

  assert {
    condition     = local.cluster_env == "management"
    error_message = "example-mgmt must follow clusters/management."
  }
}

run "prefix_is_optional_and_does_not_count" {
  command = plan

  variables {
    cluster_name = "mgmt-prd-green"
  }

  assert {
    condition     = local.cluster_env == "production"
    error_message = "mgmt-prd-green must follow clusters/production."
  }
}

run "management_with_a_color_is_refused" {
  command = plan

  variables {
    cluster_name = "example-mgmt-blue"
  }

  expect_failures = [var.cluster_name]
}

run "workload_cluster_without_a_color_is_refused" {
  command = plan

  variables {
    cluster_name = "example-prd"
  }

  expect_failures = [var.cluster_name]
}
