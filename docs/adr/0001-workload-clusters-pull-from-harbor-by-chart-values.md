# Workload clusters pull from Harbor by chart values, not Kyverno's rewrite

Every chart and image a Workload cluster runs is named in Git at its Harbor path: each HelmRelease's registry values, and each raw manifest (the Keycloak operator, the CNPG `Cluster`, the config-cli CronJob), point at `${HARBOR_HOST}/${HARBOR_PROJECT}/<path>`. This is how the Management cluster already works. The `<path>` is whatever the `bootstrap/mirror/*.yaml` destination stores: the mirror config is the only contract. Values adapt to it, so a chart's default image name may be overridden, and no path is derived from a namespace.

We replaced Kyverno's `rewrite-image-registry-to-harbor` (Gitops#12, #13). The rewrite only reached Pods created after `kyverno-policies` was Ready, so on a fresh cluster which Pods pulled from upstream depended on timing. It also sent every image to `<namespace>/<last path segment>`, which the mirror does not store. Gating every Kustomization on `kyverno-policies` would have fixed the timing, but it would still have tied mirror paths to namespaces and left Kyverno itself outside the policy. A validating policy (`KYVERNO_VALIDATION_ACTION`) now requires Pod images to come from `${HARBOR_HOST}/${HARBOR_PROJECT}/`, so a value the charts miss shows up as a report instead of an upstream pull.

## Consequences

- `harbor-ca` and `harbor-pull` are required on every cluster, not only on management (Gitops#15). Every component OCIRepository sets `certSecretRef: harbor-ca` and `secretRef: harbor-pull`. Each component namespace gets both Secrets by `fluxcd.controlplane.io/copyFrom`, and every Pod source references `harbor-pull` as an image pull secret.
- The registry host is called `HARBOR_HOST` everywhere (OpenTofu `harbor_host`, the `flux-runtime-info` key, every `${HARBOR_HOST}` substitution), the name GitLab's Harbor integration and the mirror configs already use. `HARBOR_REGISTRY` is gone.
- There is no `insecure` registry path, so the laptop environment is removed. A local test is a staging Workload cluster on kind, bootstrapped by `bootstrap/vks` against a TLS registry with auth.
