# Flux-Native GitOps Repository

A clean, modern, and fully **Flux-native** GitOps repository structure supporting multi-network, multi-environment, **Blue/Green** Kubernetes clusters.

This architecture combines the failure isolation and per-app granularity of [onedr0p/home-ops](https://github.com/onedr0p/home-ops) with **native Flux and Flux Operator primitives** (`FluxInstance`, `ResourceSet`, `ResourceSetInputProvider`, `ArtifactGenerator`, controller feature gates, strategic merge patches, and strict post-build variable substitution)—without Kustomize overlays or custom CLIs.

---

## Multi-Environment & Blue/Green Architecture

1. **One directory per environment, not per cluster**: Blue and green clusters (and separate air-gapped networks) share identical manifests under `clusters/staging`, `clusters/production`, and `apps/`.
2. **Runtime facts are injected at bootstrap, never committed**: Network domain, cluster name, registry host, and color (`blue`/`green`) are written into `flux-runtime-info` by OpenTofu at bootstrap. Every network gets an identical copy of this repo, so a value that differs per network comes from that network's GitLab CI/CD variables; one that differs between staging and production is in `clusters/<env>/settings.yaml`. Public CA certificates are the exception: Git holds one file of them per network.
3. **OpenTofu bootstraps once; Flux owns everything after**: OpenTofu installs the Flux Operator, secrets, `flux-runtime-info`, and `FluxInstance`, then hands off.
4. **DNS decides which color is live**: Both blue and green clusters serve the same public hostnames (`<app>.${APPS_SUBDOMAIN}.${NETWORK_DOMAIN}`). External DNS (e.g., Infoblox) switches live traffic between gateway IPs.

| Environment | Path | `APPS_SUBDOMAIN` | Example Hostname |
| :--- | :--- | :--- | :--- |
| **Production** | `clusters/production` | `apps` | `https://headlamp.apps.<network-domain>` |
| **Staging** | `clusters/staging` | `staging.apps` | `https://headlamp.staging.apps.<network-domain>` |

### Cluster Naming Convention

Every VKS cluster follows `<env>-<color>` (for example, `staging-green` or `production-blue`), the same on every network, matching the CAPI `Cluster` object name in the vSphere Namespace. OpenTofu splits the name to select `clusters/<env>/flux-system/fluxinstance.yaml` and populate `CLUSTER_ENV` and `CLUSTER_COLOR`.

---

## Core Principles

1. **Per-App Unit of Reconciliation**: Every workload and platform component has its own dedicated Flux `Kustomization`. Modifying one app reconciles **only** that app.
2. **Zero `ks.yaml` Sprawl & Dynamic Auto-Discovery**:
   - `ArtifactGenerator`s (`generators/apps.yaml`, `generators/components.yaml`) automatically scan `apps/{app}/app` and `apps/{component}/controllers` and emit `ExternalArtifact` objects.
   - `ResourceSetInputProvider`s (`rsip/apps.yaml`, `rsip/components.yaml`) feed these discovered paths into `apps.yaml`, `controllers.yaml` and `configs.yaml`.
   - `ResourceSet`s generate each app's and component's `Kustomization`s dynamically—no manual registration lists.
3. **Wait Only for What You Use** (ADR 0006):
   - `controllers.yaml` and `configs.yaml` manage platform components (`cert-manager`, `istio-system`, `kyverno`, `cnpg`, `sso`, `metrics-server`, `headlamp`, `reloader`): the `namespaces` `ResourceSet` (`namespaces.yaml`) creates their namespaces and every app's, with what every namespace needs (the Harbor Secrets and the `trusted-ca` ConfigMap). Then the `component-controllers` `ResourceSet` deploys every `controllers/` folder in parallel, and `component-configs` deploys each `configs/` folder once its own controllers are Ready, plus those of the components its `inputs.yaml` lists. HelmReleases and Flux sources always go in `controllers/`.
   - `apps.yaml` manages standalone applications (`stigman`) in parallel once `istio-system-configs` is Ready, because every app uses the mesh and the gateway. Apps wait for no other component. Anything that needs a cluster-scoped object (a ClusterRoleBinding, an APIService, CRDs) is a component, not an app, even if its `configs/` is empty: ADR 0002 has apps run as ServiceAccounts limited to their own namespace (Gitops#22).
4. **Shared Defaults Injected Transparently**:
   - Controller feature gates (`DefaultToRetryOnFailure=true`, `CancelHealthCheckOnNewRevision=true`, `StrictPostBuildSubstitutions=true`) enable automatic recovery and fail-fast variable checks.
   - ResourceSet strategic merge patches inject CRD management (`Create` / `CreateReplace`) and drift detection (`enabled`) into all Helm releases.
5. **100% `OCIRepository`**: All Helm charts are pulled via `OCIRepository` with `layerSelector` and `chartRef`, ready for mirroring into Harbor.
6. **Strict File Hygiene**: One resource per file and lowercase, dash-free file names, checked in CI (see [File and Folder Naming](#file-and-folder-naming) for the exceptions).

---

## Variable Flow & Strict Substitution

Manifests compose hostnames as `<app>.${APPS_SUBDOMAIN}.${NETWORK_DOMAIN}`:

1. **OpenTofu creates `flux-runtime-info`** in `flux-system` with `NETWORK_DOMAIN`, `CLUSTER_NAME`, `CLUSTER_NETWORK`, `CLUSTER_ENV`, `CLUSTER_COLOR`, `HARBOR_HOST`, `HARBOR_PROJECT`, `GIT_REPO_URL`, and `STORAGE_CLASS`, plus the Active Directory settings (`AD_*`) on workload clusters. The bootstrap also renders `STORAGE_CLASS` into the `FluxInstance` (`spec.storage.class`, source-controller's volume), and every app PVC names it: `standard` on the kind lab, `workloadsgeneric` on VKS (`TF_VAR_storage_class` in `.gitlab-ci.yml`). kind's `standard` is a `WaitForFirstConsumer` class, so there a PVC no Pod mounts stays `Pending` and fails its Kustomization's health check (VKS's `workloadsgeneric` binds `Immediate`): mount every app PVC from a Pod that always runs, as a StatefulSet's `volumeClaimTemplates` do.
2. **`FluxInstance` passes `flux-runtime-info`** to the top-level `flux-system` `Kustomization`.
3. **Git provides `cluster-settings`** (`clusters/<env>/settings.yaml`) with `APPS_SUBDOMAIN`, `CLUSTER_ISSUER`, `MTLS_MODE`, and `KYVERNO_VALIDATION_ACTION`.
4. **Child `ResourceSet` Kustomizations** (`apps.yaml`, `controllers.yaml`, `configs.yaml`) reference both `cluster-settings` and `flux-runtime-info` in `postBuild.substituteFrom`.
5. **Strict Substitution (`StrictPostBuildSubstitutions=true`)** fails reconciliation if any variable is missing. A manifest that must keep literal `${...}` text carries the `kustomize.toolkit.fluxcd.io/substitute: disabled` annotation (today none). Shell scripts avoid it by writing `$VAR` instead of `${VAR}`, as the MySQL StatefulSet in `apps/stigman/app/mysql/` does.

---

## Repository Structure

```text
d:/Gitops/
├── .gitlab-ci.yml                      # Validate checks, plus the OpenTofu bootstrap, verify & smoke-test pipeline
├── .github/workflows/validate.yaml     # The same validate checks on GitHub pull requests
├── .githooks/pre-commit                # Opt-in hook running the quick validate checks before each commit
├── .sops.yaml                          # SOPS age encryption rules for Kubernetes Secrets
├── AGENTS.md                           # Instructions for coding agents (CLAUDE.md imports it)
├── GLOSSARY.md                         # Domain terms (Mirror inventory, Management and Workload cluster)
├── docs/
│   ├── adr/                            # Architecture decision records
│   ├── agents/                         # Issue tracker, triage labels & domain docs for agents
│   └── training.md                     # Team training plan, decision rationale & Mermaid diagrams
├── scripts/                            # validate-*, generate-imageautomation, update-dodca, dhi-destinations, shared modules & tests/
├── bootstrap/                          # Day-0 OpenTofu, mirroring, and Supervisor RBAC
│   ├── vks/                            # VKS/CAPI OpenTofu bootstrap (HTTP state, Harbor, SOPS, runtime info)
│   │   ├── main.tf
│   │   └── variables.tf
│   ├── fluxoperatorversion             # Flux Operator release, read by vks/ and mirror/mirror.sh
│   ├── mirror/                         # flux mirror configs (hosts.yaml, platform.yaml, mirror.sh)
│   └── supervisor/                     # vSphere Supervisor ServiceAccount, RBAC, and kubeconfig generator
│
├── shared/                             # Shared ResourceSets, Notifications & Webhook Receiver
│   ├── resourcesets/                   # generators/, rsip/, trustedca/ (CA certificates, one file per network), namespaces.yaml, controllers.yaml, configs.yaml, apps.yaml, operator/ (ResourceSet + values.yaml shared with bootstrap/vks)
│   ├── notifications/                  # gitlab/ Provider, Secret, and Alert
│   └── receiver/                       # GitLab push webhook Receiver, Secret, and HTTPRoute
│
├── clusters/                           # Day-1+: Flux root sync manifests (cluster entrypoints only)
│   ├── management/                     # Management cluster (ImageRepository, ImagePolicy, ImageUpdateAutomation)
│   │   ├── flux-system/                # FluxInstance with image-reflector + image-automation controllers
│   │   ├── gatewayapi/                 # Standard Gateway API v1.7.0 CRDs (management-only)
│   │   ├── imageautomation/            # Push GitRepository + ImageUpdateAutomations committing tags back to Git
│   │   ├── resourcesets/               # Management-only ResourceSets, applied by flux-system (not shared/resourcesets)
│   │   │   ├── istio.yaml              # Self-contained Istio gateway-only ResourceSet (istio-base + istiod, no mesh)
│   │   │   ├── devcontainer.yaml       # Self-contained ResourceSet syncing + automating the devcontainer repository
│   │   │   └── imageautomation.yaml    # Generated from the Mirror inventory: an ImageRepository + ImagePolicy per tracked entry
│   │   └── notifications.yaml          # Flux Kustomization -> shared/notifications
│   ├── production/                     # Production entrypoint (APPS_SUBDOMAIN: apps)
│   │   ├── settings.yaml               # Environment ConfigMap cluster-settings (see Variable Flow)
│   │   ├── flux-system/                # FluxInstance 'flux' with strict postBuild & feature gates
│   │   ├── resourcesets.yaml           # Flux Kustomization -> shared/resourcesets
│   │   ├── notifications.yaml          # Flux Kustomization -> shared/notifications
│   │   └── receiver.yaml               # Flux Kustomization -> shared/receiver
│   └── staging/                        # Staging entrypoint (APPS_SUBDOMAIN: staging.apps)
│       ├── settings.yaml
│       ├── flux-system/
│       ├── resourcesets.yaml
│       ├── notifications.yaml
│       └── receiver.yaml
│
└── apps/                               # Shared catalog (Single Source of Truth, 0 duplicate manifests)
    ├── inputs.yaml                     # Default dependencies of a component's configs/: none
    ├── cert-manager/
    │   ├── controllers/                # cert-manager
    │   └── configs/                    # ca/ (internal CA issuer)
    ├── cnpg/
    │   ├── controllers/                # CloudNativePG operator
    │   └── configs/                    # empty
    ├── headlamp/
    │   ├── inputs.yaml                 # configs/ also waits for istio-system
    │   ├── controllers/                # Headlamp UI, OIDC secret, cluster-admin binding
    │   └── configs/                    # httproute, authorizationpolicies/
    ├── istio-system/
    │   ├── inputs.yaml                 # configs/ also waits for cert-manager
    │   ├── controllers/                # gatewayapi/, base/, istiod/, cni/, ztunnel/
    │   └── configs/                    # gateway, certificate, peerauthentication, clusterrole
    ├── kyverno/
    │   ├── controllers/                # kyverno controller
    │   └── configs/                    # policies/
    ├── metrics-server/
    │   ├── controllers/                # metrics-server (ClusterRole, APIService)
    │   └── configs/                    # empty
    ├── reloader/
    │   ├── controllers/                # Reloader (restarts workloads that opt in when a ConfigMap changes)
    │   └── configs/                    # empty
    ├── sso/
    │   ├── inputs.yaml                 # configs/ also waits for istio-system and cnpg
    │   ├── controllers/                # Keycloak operator & crds/
    │   └── configs/                    # keycloak, database/, configcli/, httproute, networkpolicy, authorizationpolicies/
    └── stigman/app/                    # Stigman API, httproute, authorizationpolicy, mysql/ backing store
```

### File and Folder Naming

These rules cover Kubernetes manifests. Other YAML, such as tool configs (`bootstrap/mirror/`) and data files (`configcli/realm/`), is named after its subject.

1. **One manifest per file.** Vendored files are the only exception: they keep upstream's contents, name and extension (`apps/sso/controllers/operator/operator.yml`, `crds/`), so a refresh script can overwrite them.
2. **Lowercase, words run together:** `helmrelease.yaml`, `samenamespace.yaml`, `harborimages.yaml`. A folder named after a namespace keeps its hyphens (`apps/cert-manager/`). Extension `.yaml`.
3. **A file is named after its kind** (`helmrelease.yaml`, `statefulset.yaml`, `clusterrolebinding.yaml`), and so is a Kustomize patch, which `patches:` in `kustomization.yaml` marks as one (`operator/deployment.yaml`). Two kinds say nothing about what they hold, so they are named after their subject instead: a Flux Kustomization after what it deploys (`clusters/staging/notifications.yaml`), and a ConfigMap after what it configures (`clusters/staging/settings.yaml`, `stigman/app/mysql/mycnf.yaml`). A Secret stays `secret.yaml`, or `secrets/<subject>.yaml`, because those are the only names `.sops.yaml` encrypts. Two ways to shorten a kind:
   - Drop the part of the kind the folder already says (`policy.yaml` for an ImagePolicy in a folder of image automation objects).
   - Use the kind's kubectl short name if it is on this list: `pvc` (PersistentVolumeClaim). Adding a short name to the list is a decision for this README, not for one file.
4. **Several objects of one kind go in a folder named after the kind, in the plural** (`authorizationpolicies/`, `secrets/`), or its short form only where the parent folder leaves no doubt (`kyverno/configs/policies/`, `imageautomation/updates/`). Inside it, each file is named after its subject: what the object checks, protects or serves (`policies/harborimages.yaml`, `updates/management.yaml`). An AuthorizationPolicy's subject is the workload it opens to other namespaces (`authorizationpolicies/keycloak.yaml`); the two namespace defaults are named after what they do (`allownothing.yaml`, `samenamespace.yaml`). The Flux Kustomizations in `clusters/<env>/` are the exception: they sit at the root of the cluster folder, as in Flux's own repository layout, because that folder is the cluster's entry point.
5. **Objects of different kinds that make up one thing go in a folder named after that thing** (`mysql/`, `database/`, `operator/`, `istio-system/controllers/cni/`), and the rules above apply inside it.

A folder appears at the second file: a lone object stays beside its siblings (`stigman/app/authorizationpolicy.yaml`). Every folder Kustomize reads has a `kustomization.yaml` listing its files and subfolders, and a comment that applies to the whole folder goes there.

CI enforces the mechanical parts on every pull request; run the same scripts locally with `python scripts/<name>`. To run them before every commit, enable the repo's [`pre-commit`](.githooks/pre-commit) hook once per clone with `git config core.hooksPath .githooks`. It runs `validate-secrets`, `validate-decryption`, `validate-inventory`, `validate-names`, `validate-folders`, `validate-resourcesets`, `validate-certificates` and `validate-manifests` (about 10 s). `validate-rendered` (about 20 s on Windows) and `validate-deletions` run in CI only.
- [`scripts/validate-names`](scripts/validate-names): lowercase names, `.yaml`, and one manifest per file, with vendored files exempt.
- [`scripts/validate-folders`](scripts/validate-folders): the folder rules of [Adding a New Application](#adding-a-new-application-developer-self-service). Each `apps/<name>/` has `app/` or `controllers/` and `configs/`, never both; component folders and `shared/resourcesets/namespaces.yaml` entries match one to one; a component keeps its HelmReleases and Flux sources in `controllers/`, never `configs/`; an `inputs.yaml` lists only other components that exist; an ambient component has `configs/authorizationpolicies/allownothing.yaml` and `samenamespace.yaml`; no file under `apps/` holds a `Namespace`; and every `PersistentVolumeClaim` and CNPG `Cluster` outside `bootstrap/` and `docs/` carries `kustomize.toolkit.fluxcd.io/prune: disabled`, so leaving Git does not delete its data.
- [`scripts/validate-manifests`](scripts/validate-manifests): every file and subfolder is listed in its folder's `kustomization.yaml`, and every kustomization root renders.
- [`scripts/validate-resourcesets`](scripts/validate-resourcesets): every `ResourceSet` that reads a `ResourceSetInputProvider` depends on it with `ready: true` and `readyExpr: has(status.lastExportedRevision)`, and every Flux `Kustomization` it makes sets `deletionPolicy: Orphan` (ADR 0005).
- [`scripts/validate-certificates`](scripts/validate-certificates): every `shared/resourcesets/trustedca/<network>.yaml` holds ConfigMap `trusted-ca-<network>` with both its sections, DoD CAs and internal CA, and they hold only valid CA certificates and no private key, none with fewer than 14 days left, and the internal CA is not among the DoD certificates. It also fails, on any pull request, once a certificate gets that close to expiry: see [Trusted CA bundle](#trusted-ca-bundle).
- [`scripts/validate-rendered`](scripts/validate-rendered): what Flux applies on each cluster, `ResourceSet` templates included, matches its schemas. A shell script, run with `sh scripts/validate-rendered`. For each `clusters/<cluster>/` it renders the folder and every path a Flux Kustomization on the `flux-system` GitRepository points at, substitutes them strictly with that cluster's `cluster-settings` and placeholder `flux-runtime-info` values, builds every `ResourceSet` it finds (inputs for `inputsFrom` come from the repo folders the ArtifactGenerators' `pathPattern` matches and the `inputs.yaml` they export), then renders what each Flux Kustomization on an `ExternalArtifact` applies, such as the generated ones for `apps/<name>/app`, `controllers` and `configs`: it rebuilds the artifact from the generators' copy rules, builds the Kustomization's path with `flux build kustomization --dry-run` (its patches and labels) and substitutes it strictly as its `postBuild` would, with the same values. It validates the lot with `flux-schema`. SOPS-encrypted Secrets are skipped; any other kind with no schema fails unless it is on the short allowlist in the script (the image's catalog has Kubernetes, OpenShift and Flux, so the allowlist names the component CRDs the folders use: Istio `AuthorizationPolicy` and `PeerAuthentication`, cert-manager `Certificate` and `ClusterIssuer`, CNPG `Cluster`, `Keycloak` and Kyverno `ValidatingPolicy`). It needs `kubectl`, `flux`, `flux-operator` and `flux-schema` (or the flux `operator` and `schema` plugins): CI runs it in the `flux-operator-cli` image; it is not in the pre-commit hook, so run it locally with those tools on `PATH` when you want the answer before CI.

[`scripts/validate-inventory`](scripts/validate-inventory) keeps the Mirror inventory, [`bootstrap/mirror/platform.yaml`](bootstrap/mirror/platform.yaml), in step with the manifests (ADR 0004). Each entry's optional `gitops:` key says how it is used: `{policy: <name>}` when image automation tracks it under that ImagePolicy, `{pulledBy: <path>}` when a chart's defaults pull it through a registry override (`<path>` is that chart entry's Harbor path, such as `kyverno/charts/kyverno`), `{usedBy: <text>}` when something outside this repo's manifests pulls it, such as OpenTofu or CI, and no key when a manifest writes its `${HARBOR_HOST}/${HARBOR_PROJECT}/<path>`. It fails on an update marker naming a policy no entry declares, an update marker outside every ImageUpdateAutomation's `update.path` (image automation would never update it), an automated entry no marker uses, an entry with no key that no manifest names, a `pulledBy` that names no other chart entry, a `gitops:` without exactly one of the three keys, and an image automation file that is not what the generator would write now. `flux mirror` ignores the key. CI runs it on every pull request; run it locally with `python scripts/validate-inventory`.

[`scripts/validate-deletions`](scripts/validate-deletions) fails a pull request that deletes a HelmRelease, Flux Kustomization, ResourceSet, PersistentVolumeClaim, CNPG `Cluster` or StatefulSet, by `kind/namespace/name`, or that removes an `apps/<name>/app`, `controllers` or `configs` folder (the folders the ArtifactGenerators in `shared/resourcesets/generators/` match). Its generated Kustomization is deleted with `deletionPolicy: Orphan`, so the workloads and PVCs stay, but for an app the ResourceSets also delete its ServiceAccounts, RoleBinding, `allow-nothing` and `allow-same-namespace` AuthorizationPolicies and its `harbor-ca`, `harbor-pull` and `trusted-ca` copies (see [Retire an app](#retire-an-app)). Flux sees a rename as a delete plus a create, so renaming one of these objects fails too; moving it to another file does not. To let an intended deletion through, add a trailer to any commit in the pull request, one per object or app: `Allow-Delete: HelmRelease/stigman/stigman` or `Allow-Delete: apps/<name>`. The failure message lists each deletion with its trailer. It runs in CI only, on merge requests against `CI_MERGE_REQUEST_DIFF_BASE_SHA` and on GitHub pull requests against the base commit, with full history; the pre-commit hook skips it because the commit message does not exist yet. Run it locally with `python scripts/validate-deletions --base origin/main`.

[`scripts/generate-imageautomation`](scripts/generate-imageautomation) writes [`clusters/management/resourcesets/imageautomation.yaml`](clusters/management/resourcesets/imageautomation.yaml) from the inventory: one ImageRepository and one ImagePolicy, named after `policy`, for every entry with `gitops: {policy: <name>}`. Each policy copies its entry's selector, so a version range is written only in the inventory. A regex selector becomes `filterTags` with the same pattern and extract, ranked by a semver range that admits every extracted version (`>=0.0.0-0`); a semver selector, or a chart's `version`, becomes the semver range; any other selector fails. Do not edit the file: change the inventory and run `python scripts/generate-imageautomation`.

[`scripts/update-dodca`](scripts/update-dodca) rewrites the DoD section of one network's `shared/resourcesets/trustedca/<network>.yaml` from a DoD PKCS#7 release (see [Update the DoD CAs](#update-the-dod-cas)).

The scripts share [`scripts/repo.py`](scripts/repo.py), which finds the repo root, walks its folders and YAML files and reports parse errors on one line. A script built on it, so far `validate-secrets`, `validate-decryption`, `validate-inventory`, `validate-names`, `validate-folders`, `validate-resourcesets`, `validate-certificates`, `validate-manifests`, `validate-deletions`, `generate-imageautomation` and `update-dodca`, takes `--root <folder>` to work on another folder instead of this repo. `validate-inventory` and `generate-imageautomation` also share [`scripts/inventory.py`](scripts/inventory.py), which reads the Mirror inventory's entries and their Harbor paths and renders the image automation file, so the check compares against exactly what the generator writes. `validate-certificates` and `update-dodca` share [`scripts/cacerts.py`](scripts/cacerts.py), which reads a CA certificate with Python's own `ssl` module, so neither needs `openssl` or a Python package the CI image lacks. The fixture tests in [`scripts/tests/`](scripts/tests/) build small repos in temporary folders and run the script against them; CI runs them next to the checks, and locally with `python -m unittest discover -s scripts/tests`. They need only Python and PyYAML, except the `validate-manifests` tests, which also need `kubectl` and are skipped without it, and the `validate-rendered` tests, which need its tools and are skipped without them. CI runs those nowhere: the `test-scripts` image has no Flux tools and the `validate-rendered` image (`flux-operator-cli`) has no Python, so run them locally with the tools on `PATH` before changing the script, until one image ships both (camusicjunkie/container-images#1). Only their check that the `flux-runtime-info` placeholders match `bootstrap/vks/main.tf` needs no tools and runs in CI.

---

## Adding a New Application (Developer Self-Service)

To onboard a new application `my-service`:

1. **Create the directory** under `apps/my-service/app/`:
   ```text
   apps/my-service/app/
   ├── ocirepository.yaml
   ├── helmrelease.yaml
   ├── httproute.yaml
   ├── authorizationpolicy.yaml
   └── kustomization.yaml
   ```
2. **Use standard domain substitution** in `httproute.yaml` and `helmrelease.yaml`:
   ```text
   my-service.${APPS_SUBDOMAIN}.${NETWORK_DOMAIN}
   ```
   `ocirepository.yaml` sets `certSecretRef: harbor-ca` and `secretRef: harbor-pull`. Every image the app runs is named at its Harbor path, `${HARBOR_HOST}/${HARBOR_PROJECT}/<destination>` from `bootstrap/mirror/platform.yaml` (add the chart and its images there, as the next step says), with `harbor-pull` as an image pull secret (ADR 0001). The `require-harbor-images` Kyverno policy reports any image that is not, except in `kube-system`, `kube-public` and `kube-node-lease`, so do not deploy into those.
3. **Declare the chart and images in the Mirror inventory**, `bootstrap/mirror/platform.yaml`, and say how each is used with `gitops:` (the `scripts/validate-inventory` notes under [File and Folder Naming](#file-and-folder-naming) list the three ways). For a chart or image whose tag image automation should move, add `gitops: {policy: <name>}`, put its version range in the entry's selector, put an update marker (`# {"$imagepolicy": "flux-system:<name>:tag"}`) on the tag in your manifest, and run `python scripts/generate-imageautomation`. Commit the inventory, the regenerated `clusters/management/resourcesets/imageautomation.yaml` and the manifests together; `scripts/validate-inventory` fails CI if they disagree.
4. **Deploy into the namespace named after the folder** (`my-service`). The `namespaces` `ResourceSet` (`shared/resourcesets/namespaces.yaml`) creates it for every app folder the `apps` provider finds, so an app needs no entry there, and copies `harbor-ca`, `harbor-pull` and `trusted-ca` into it from `flux-system` (`fluxcd.controlplane.io/copyFrom` only works on objects a `ResourceSet` applies). It labels the namespace `istio.io/dataplane-mode: ambient`, so the app joins the Istio ambient mesh, and `app.kubernetes.io/part-of: apps`, which the `require-ambient-dataplane` Kyverno policy selects to check the first label. Both annotations `fluxcd.controlplane.io/prune` and `kustomize.toolkit.fluxcd.io/prune` are `disabled`, so removing the folder keeps the namespace. The objects in the folder are pruned: one that leaves Git, removed or renamed, is deleted (helm-controller uninstalls a `HelmRelease`'s chart) unless it carries `kustomize.toolkit.fluxcd.io/prune: disabled`. Give that annotation to every `PersistentVolumeClaim` and CNPG `Cluster`, which `scripts/validate-folders` enforces anywhere Flux applies from (all but `bootstrap/` and `docs/`), and to a `HelmRelease` that holds data, as `apps/stigman/app/helmrelease.yaml` does; the check can't tell which charts own data. To delete an annotated object on purpose, including the old name after a rename, merge its removal from Git first, then run `kubectl delete <kind>/<name> -n my-service`; deleting a PVC this way loses its data if its PersistentVolume's reclaim policy is `Delete`. Do not add a `Namespace` to the folder. Components work the same way: `apps/<component>/controllers` and `apps/<component>/configs` (both required, `configs` may be an empty `kustomization.yaml`) deploy into the namespace `<component>`. If its `configs/` uses another component's CRDs, such as an `HTTPRoute` or a `Certificate`, list that component under `dependsOn` in `apps/<component>/inputs.yaml`, as `apps/sso/inputs.yaml` does; without that file, `configs/` waits only for its own `controllers/`. The `namespaces` `ResourceSet` (`shared/resourcesets/namespaces.yaml`) creates it, so a new component also needs an entry there, with any Namespace labels it needs (as `istio-system` and `sso` have). A component that joins the mesh with `istio.io/dataplane-mode: ambient` also needs `configs/authorizationpolicies/` with `allownothing.yaml`, `samenamespace.yaml` and an allow per workload other namespaces call, as `sso` and `headlamp` have: the `namespaces` `ResourceSet` runs before Istio's CRDs exist, so it can't create them. Do not add a `Namespace` to a component folder either: the Flux Operator strips labels that kustomize-controller applied to a Namespace it owns. App and component folder names must differ, since each owns the namespace of its name. `scripts/validate-folders` checks these folder rules in CI.
5. **Stay inside the namespace**: Flux applies the folder, and the charts its HelmReleases install, as ServiceAccounts that are `admin` in `my-service` and nothing else (ADR 0002). The `apps` `ResourceSet` creates them and sets `serviceAccountName` on the app's Kustomization and on every `HelmRelease` and `Kustomization` the folder renders, so do not set it yourself. Anything cluster-scoped, such as a `ClusterRole`, a `ClusterRoleBinding`, or a chart that installs CRDs, is refused: make it a component instead. `admin` also covers HTTPRoutes, through `apps/istio-system/controllers/gatewayapi/clusterrole.yaml`; add any other namespaced kind an app needs there.
6. **Admit your callers**: the `apps` `ResourceSet` gives the namespace two AuthorizationPolicies, `allow-nothing` and `allow-same-namespace`, so ztunnel refuses every inbound connection from another namespace (ADR 0003). `authorizationpolicy.yaml` admits each caller the app needs: its `selector` picks the app's pods, and each rule names the caller's ServiceAccount (`cluster.local/ns/<ns>/sa/<sa>`) and the container port. An app with an HTTPRoute needs at least the gateway, `cluster.local/ns/istio-system/sa/main-gateway-istio`, on the port the route's Service targets (`apps/stigman/app/authorizationpolicy.yaml` is an example). A caller outside the mesh has no identity, so it can only be admitted by port. A refused connection shows up in the ztunnel logs as `connection closed due to policy rejection`. Calls the app makes to other namespaces are the callee's to allow.
7. **Commit and push to Git**: You do **not** need to touch `clusters/` by hand; the generator writes the one file there that changes.

### Sign in through Keycloak

An app that signs in through the `midworld` realm also needs:

1. **A client in the realm**, in `apps/sso/configs/configcli/realm/clients.yaml`, with redirect URIs and web origins built from `https://my-service.${APPS_SUBDOMAIN}.${NETWORK_DOMAIN}`. Every client goes in that one file: keycloak-config-cli treats each file's `clients:` list as the complete set, so a client in a second file deletes the others. Roles go in `roles.yaml`, groups in `groups.yaml` ([configcli readme](apps/sso/configs/configcli/readme.md)).
2. **The client secret twice**, for a confidential client: a SOPS Secret in `apps/sso/configs/configcli/secrets/`, passed to the CronJob as an environment variable and written into `clients.yaml` as `$(MY_SERVICE_CLIENT_SECRET)`, and a Secret in `my-service` that the app reads. Add the pair to **Pairs** under [Secrets Management](#secrets-management-sops--age).
3. **A way to reach Keycloak.** By default give the app the public issuer, `https://keycloak.${APPS_SUBDOMAIN}.${NETWORK_DOMAIN}/realms/midworld`, through the gateway, and trust the internal CA by mounting the ConfigMap `trusted-ca` ([Trusted CA bundle](#trusted-ca-bundle)), as headlamp does (`apps/headlamp/controllers/helmrelease.yaml`), not with a cert-manager `Certificate`. If the app reads the file only at startup, [let Reloader restart it](#restart-an-app-when-a-configmap-changes). The in-cluster URL, `http://keycloak-service.sso.svc.cluster.local:8080/realms/midworld`, works only for an app that also takes a separate browser-facing URL, because tokens always carry the public issuer: stigman does this with `api.oidc.clientProvider`. It is plain `http://`, so the app needs no CA. That app's ServiceAccount must also be added to `apps/sso/configs/authorizationpolicies/keycloak.yaml`, or ztunnel refuses the call.
4. **A startup wait, only if the app needs the realm when it starts.** On a new cluster the realm exists only after keycloak-config-cli's first run (every 5 min), and Flux cannot order an app after it. An app that looks Keycloak up only at login, or keeps retrying, needs nothing, as headlamp and flux-web don't. To find out, start the app with the realm missing (delete it on the lab). If it crash-loops or stays broken, give its Pod an init container that polls `<issuer>/.well-known/openid-configuration` until it answers, through the chart's `initContainers` value or a `HelmRelease` `postRenderers` patch, as `apps/stigman/app/helmrelease.yaml` does. Its image must come from Harbor, like every other.

People sign in with their Active Directory accounts, through the realm's user federation. A group's members come either from the AD group of the same name or are added by hand in Keycloak; a group with hand-added members must also be excluded in the federation's group filter ([configcli readme](apps/sso/configs/configcli/readme.md#groups-by-hand-or-from-ad-never-both)). Hand-added members live in Keycloak's database, not in Git, so a new cluster color starts without them ([cutover](#bluegreen-cutover--retirement)).

### Restart an app when a ConfigMap changes

Flux does not restart a workload when a ConfigMap it mounts changes. The kubelet updates the mounted file within about a minute, but an app that reads the file only at startup keeps the old content until its Pod restarts. Reloader (`apps/reloader/`) restarts such an app. Name the ConfigMap in an annotation on the Deployment, StatefulSet or DaemonSet itself, not on its Pod template:

```yaml
metadata:
  annotations:
    configmap.reloader.stakater.com/reload: trusted-ca
```

- **Use it only for an app that needs the restart.** First check whether the app picks up a changed file by itself. A ConfigMap read through environment variables always needs the restart.
- **Opt-in, and ConfigMaps only.** A workload without the annotation never restarts, and Reloader has no access to Secrets.
- **It restarts on a change it sees happen.** A change made while Reloader is down restarts nothing later; run `kubectl rollout restart` yourself.
- **Flux leaves the restart alone.** Reloader restarts a workload by setting the annotation `reloader.stakater.com/last-reloaded-from` on its Pod template, which drift detection does not report or undo.

### Retire an app

1. **Remove `apps/<app>/`** and push. The `apps` `ResourceSet` deletes the app's Kustomization with `deletionPolicy: Orphan`, so its workloads, Services and PVCs keep running (ADR 0005). It also deletes the app's ServiceAccounts, RoleBinding and the `allow-nothing` and `allow-same-namespace` AuthorizationPolicies, so the namespace is open to the whole mesh, and the `namespaces` `ResourceSet` deletes its `harbor-ca`, `harbor-pull` and `trusted-ca` copies, so a pod that restarts can't pull its image.
2. **Delete the namespace promptly**: `kubectl delete namespace <app>`. That deletes the orphaned workloads and the app's data. Its `prune: disabled` annotations keep Flux from doing it for you.

Renaming a folder is a retirement plus a new app: the old namespace and its workloads stay until you delete them, and the new app starts empty.

### Retire a component

1. **Remove `apps/<component>/` and its entry in `shared/resourcesets/namespaces.yaml`** and push. `component-controllers` and `component-configs` delete its Kustomizations with `deletionPolicy: Orphan`, so the component's CRDs, the custom resources of those kinds across the cluster and its other objects stay.
2. **Delete the namespace**: `kubectl delete namespace <component>`.
3. **Delete its cluster-scoped objects by hand**: the CRDs (which deletes every custom resource of those kinds), ClusterRoles, ClusterRoleBindings, webhook configurations and APIServices the component installed. `kubectl get <kind> -l kustomize.toolkit.fluxcd.io/name=<component>` lists what the `<component>` Kustomization applied itself; CRDs and other objects its HelmReleases installed are found by their API group or the chart's name.

---

## Bootstrap Pipeline & Operating Procedures

[`.gitlab-ci.yml`](.gitlab-ci.yml) runs in two modes:

| Trigger | Stages | Purpose |
| :--- | :--- | :--- |
| Merge request / default branch | `validate` | Runs `tofu fmt`, `tofu validate`, `tofu test` (the Secrets bootstrap writes, [`bootstrap/vks/tests/`](bootstrap/vks/tests/)), the `scripts/validate-*` checks (`validate-deletions` on merge requests only) and the script tests (`test-scripts`), which [`.github/workflows/validate.yaml`](.github/workflows/validate.yaml) also runs on every GitHub pull request |
| Run with `CLUSTER=<name>` | `plan` → `apply` → `verify` | Waits for CAPI `Cluster` readiness, fetches kubeconfig, and bootstraps Flux. `apply` waits for a manual start on `production` and `management` clusters. `verify-flux` waits for the `FluxInstance` and every Kustomization to be Ready; on workload clusters `smoke-test` then tests apps via `curl --resolve` |

### Required CI/CD Variables

With **GitLab's Harbor integration** enabled (providing `HARBOR_HOST`, `HARBOR_PROJECT`, `HARBOR_USERNAME`, and `HARBOR_PASSWORD` automatically) and `$CI_PROJECT_URL.git` for the repo URL, you only need to configure:

| Variable | Scope | Purpose |
| :--- | :--- | :--- |
| `TOFU_CI_IMAGE` | project / group | CI image containing `tofu`, `kubectl`, `curl`, and provider mirror, for the `plan`, `apply` and `verify` jobs. The `validate-*` jobs use public images pinned in `.gitlab-ci.yml` |
| `VSPHERE_NS` | project / group | vSphere Supervisor namespace hosting CAPI `Cluster` objects |
| `SUPERVISOR_KUBECONFIG` | project (File, protected) | Long-lived service account kubeconfig for the vSphere Namespace |
| `INTERNAL_CA_BUNDLE` | project (File) | Internal CA bundle for `smoke-test` HTTPS checks |
| `SMOKE_APPS` | project | Space-separated app hostnames to probe (e.g. `headlamp keycloak`) |
| `TF_VAR_network` | group | This network's name, `connected` or `disconnected`: picks its file in `shared/resourcesets/trustedca/`, as `CLUSTER_NETWORK` |
| `TF_VAR_network_domain` | group | Network DNS suffix (set per GitLab instance, never committed) |
| `TF_VAR_gitlab_notification_token` | project (Masked, protected) | Project access token of this GitLab (Developer role, `api` scope), stored as `gitlab-notification` in `flux-system`: Flux posts commit statuses with it |
| `TF_VAR_internal_ca_cert` | project | PEM certificate of this network's internal CA. Bootstrap refuses one that is not in `shared/resourcesets/trustedca/<network>.yaml` (workload clusters only) |
| `TF_VAR_internal_ca_key_b64` | project (Masked, protected) | Its PEM private key, base64-encoded on one line, since GitLab cannot mask several. Stored with the certificate as `internal-ca-keypair` (workload clusters only) |
| `TF_VAR_ad_bind_password` | project (Masked, protected) | Password of the account Keycloak binds to Active Directory with, stored as `activedirectory-bind` (workload clusters only) |
| `TF_VAR_active_directory` | project | The domain controllers, DNs and stigman admin group of this network's Active Directory, as one HCL object: see [its fields](apps/sso/configs/configcli/readme.md#active-directory-settings) (workload clusters only) |
| `TF_VAR_gitlab_deploy_token_username` | project (Masked, protected) | Flux Git Deploy Token username (`read_repository` only) |
| `TF_VAR_gitlab_deploy_token` | project (Masked, protected) | Flux Git Deploy Token (`read_repository` only) |
| `TF_VAR_image_automation_git_token_username` | project, `management-*` (Masked, protected) | GitLab Project Access Token username for image automation (management clusters only) |
| `TF_VAR_image_automation_git_token` | project, `management-*` (Masked, protected) | GitLab Project Access Token (`write_repository` scope), stored as `image-automation-push` on management clusters only |
| `TF_VAR_harbor_ca` | project | PEM CA of Harbor's certificate, stored as `harbor-ca` (`ca.crt`) in `flux-system`. Required on every cluster: every ImageRepository and OCIRepository trusts Harbor through it |
| `TF_VAR_devcontainer_repo_url` | group | Devcontainer repository URL on this GitLab, stored as `DEVCONTAINER_REPO_URL` (management clusters only) |
| `TF_VAR_devcontainer_deploy_token_username` | project, `management-*` (Masked, protected) | Devcontainer repository `read_repository` Deploy Token username (management clusters only) |
| `TF_VAR_devcontainer_deploy_token` | project, `management-*` (Masked, protected) | Devcontainer repository `read_repository` Deploy Token, stored as `devcontainer-git` (management clusters only) |
| `TF_VAR_devcontainer_push_token_username` | project, `management-*` (Masked, protected) | Devcontainer image automation push token username (management clusters only) |
| `TF_VAR_devcontainer_push_token` | project, `management-*` (Masked, protected) | GitLab Project/Group Access Token (`write_repository` scope) for devcontainer image automation, stored as `devcontainer-git-push` (management clusters only) |
| `TF_VAR_devcontainer_site_env` | project, `management-*` | Map of the Devcontainer Pods' Site Config `site.env` values (`KLOGIN_SERVERS`, `KLOGIN_NAMESPACES`, `KLOGIN_CLUSTERS`, `KLOGIN_INSECURE`, `AI_GATEWAY_URL`), e.g. `{KLOGIN_SERVERS="sup1.example"}`; values are written single-quoted, since login shells source `site.env`; stored base64 as `DEVCONTAINER_SITE_ENV_B64` (management clusters only) |
| `TF_VAR_devcontainer_site_ca` | project, `management-*` | PEM CAs the Devcontainer Pods trust (Site Config `site-ca.crt`); empty uses `TF_VAR_harbor_ca`; stored base64 as `DEVCONTAINER_SITE_CA_B64` (management clusters only) |
| `TF_VAR_devcontainer_gateway_address` | project, `management-*` | IP to pin on the Devcontainer Pods' shared Gateway (`DEVCONTAINER_GATEWAY_ADDRESS`); give it a DNS name in Infoblox. Empty: the Roster's default `none`, and the load balancer picks one (management clusters only) |
| `TF_VAR_devcontainer_pod_cidr` | project, `management-*` | The management cluster's Pod CIDR, kept out of the Devcontainer Pods' egress (`DEVCONTAINER_POD_CIDR`). Default `192.168.0.0/16`, VKS's default (management clusters only) |
| `TF_VAR_sops_age_key` | project (Masked, protected) | Private `age` key stored as `sops-age` in `flux-system` for SOPS decryption |

### Secrets Management (SOPS + `age`)

One `age` key serves every cluster. Its public key is the recipient in [`.sops.yaml`](.sops.yaml); the private key is stored only in GitLab CI/CD as `TF_VAR_sops_age_key`, plus an offline backup. The creation rule matches only Secret manifests: files named `secret.yaml`, or files under a `secrets/` directory. Only `data` and `stringData` are encrypted, so `metadata` stays readable.

* **Edit** an encrypted Secret with `sops <file>`. sops finds the private key at its default path (`%APPDATA%\sops\age\keys.txt` on Windows, `~/.config/sops/age/keys.txt` elsewhere) or in `SOPS_AGE_KEY_FILE`.
* **Add** a Secret by naming it `secret.yaml` (or putting it under `secrets/`), then running `sops --encrypt --in-place <file>`.
* **Pairs** must hold the same value. Rotate both sides together:
  * `apps/headlamp/controllers/secret.yaml` and `apps/sso/configs/configcli/secrets/headlamp.yaml`
  * `shared/resourcesets/secret.yaml` and `apps/sso/configs/configcli/secrets/fluxweb.yaml`
  * `apps/sso/configs/secret.yaml` and `apps/sso/configs/configcli/secrets/admin.yaml` (Keycloak admin password)
* **Per network, so not in Git**: the internal CA's key pair, the AD bind password and the GitLab notification token are CI/CD variables of each network's GitLab ([Required CI/CD Variables](#required-cicd-variables)). Bootstrap writes them to `flux-system`, and the `namespaces` `ResourceSet` copies the first two on to `cert-manager` and `sso`. After changing one, run the bootstrap pipeline again for each cluster; the copies follow within an hour. To replace the internal CA, see [Rotate the internal CA](#rotate-the-internal-ca).
* **GitLab notifications**: on gitlab.com, `TF_VAR_gitlab_notification_token` is the `flux-notification` project access token of the Gitops project (expires 2027-11-28). Rotate it before then under Settings → Access tokens.
* **Teams alerts are on hold**: `shared/notifications/msteams/` was removed until a webhook URL exists. To bring it back, restore it from Git history (`git log --diff-filter=D -- shared/notifications/msteams`), encrypt its `secret.yaml`, and add `msteams` back to `shared/notifications/kustomization.yaml`.

[`scripts/validate-secrets`](scripts/validate-secrets) fails when any `kind: Secret` file has no `sops:` block, or sits at a path no `.sops.yaml` `path_regex` matches (the next `sops <file>` would fail with "no matching creation rule"). Service account token Secrets, such as [`bootstrap/supervisor/secret.yaml`](bootstrap/supervisor/secret.yaml), are exempt because they hold no data. CI runs it on every pull request; run it locally with `python scripts/validate-secrets`.

Comments above a SOPS-encrypted file's data can be edited without the key, because the MAC in SOPS 3.13.3 covers values only.

During Day-0 bootstrap, OpenTofu injects `TF_VAR_sops_age_key` into `flux-system/sops-age`, and both `flux-system` and `ResourceSet` Kustomizations decrypt secrets automatically via `spec.decryption.provider: sops`. A Flux Kustomization without `decryption` applies the ciphertext as-is and still reports Ready, so every Flux Kustomization whose source is this repo sets it, whether or not its path holds a Secret today.

[`scripts/validate-decryption`](scripts/validate-decryption) fails when one does not. It reads every Flux Kustomization whose `sourceRef` is GitRepository `flux-system` or an ExternalArtifact (the `apps` and `components` ArtifactGenerators): those written as files, those in `ResourceSet` templates (read as written, not rendered), and the root `flux-system` Kustomization, through the FluxInstance patch that adds `/spec/decryption`. Kustomizations that read another repo, such as the management cluster's `devcontainer`, are not checked. `sops-age` lives in `flux-system` and `decryption.secretRef` is namespace-local, so a Kustomization an app folder renders in its own namespace (ADR 0002) cannot decrypt. None exist; one that reads this repo without `decryption` fails the check, and how it should decrypt is decided then. CI runs it on every pull request; run it locally with `python scripts/validate-decryption`.

### Trusted CA Bundle

Every component and app namespace has the ConfigMap `trusted-ca` (key `ca.crt`), with the CAs of the cluster's own network only. Each network has a file in [`shared/resourcesets/trustedca/`](shared/resourcesets/trustedca/), named as in `TF_VAR_network`: `connected.yaml` or `disconnected.yaml`. The `namespaces` `ResourceSet` copies that file's ConfigMap, `trusted-ca-<network>`, when it creates the namespace, so any Pod can mount it and nothing has to wait for it (ADR 0006). It holds no public CAs, only two sections, each opened by a marker line that must stay:

- `# == DoD CAs ==`: written by `scripts/update-dodca`. In this repo they are stand-ins named `CHANGEME`.
- `# == Internal CA ==`: the public certificate of the internal CA. Edited by hand; no script changes it.

A merged change reaches every namespace at once. Nothing in the cluster checks the certificates: `validate-certificates` does, in CI and the pre-commit hook. A copy that someone changes or deletes by hand comes back at the ResourceSet's next reconcile, within an hour.

To add a network, copy `connected.yaml` to `<network>.yaml`, name its ConfigMap `trusted-ca-<network>`, list the file in `kustomization.yaml` there, and replace the certificates of both sections. Do it before the network's first bootstrap, which refuses a workload cluster whose network has no file.

#### Update the DoD CAs

Do this every quarter, when DoD publishes a release, and when `validate-certificates` reports a DoD CA near expiry.

1. **Download and unpack** the PKCS#7 bundle ("PKI CA Certificate Bundles: PKCS#7 for DoD PKI Only") from <https://cyber.mil/pki-pke/>.
2. **Verify it** with the steps in its `README.txt`: the root's fingerprint, then the signature over the checksums. The script does not check either.
3. **Rewrite the DoD section**: `python scripts/update-dodca <network> <folder>/Certificates_PKCS7_<version>_DoD.der.p7b`. It names the certificates it leaves out because they are expired or have fewer than 14 days left.
4. **Review the diff** (each certificate has its name and expiry date above it), run `python scripts/validate-certificates` and open a pull request.

#### Rotate the internal CA

Certificates of the old CA stay in use until each one is reissued, so the internal CA's section of the network's file in `shared/resourcesets/trustedca/` holds both CAs in between. Its 10 years end in 2036; start months before, because `validate-certificates` only fails 14 days ahead.

1. **Trust the new CA first**: create its key pair outside the repo, add its certificate below the old one in that section, and add it to the file behind `INTERNAL_CA_BUNDLE` and to anything outside the clusters that trusts the old CA. Merge, and check that `trusted-ca` holds both on every cluster.
2. **Switch the issuer**: set `TF_VAR_internal_ca_cert` and `TF_VAR_internal_ca_key_b64` to the new pair, and run the bootstrap pipeline for each of the network's workload clusters. `cert-manager` gets the copy within an hour.
3. **Reissue every certificate** of the `internal-ca` ClusterIssuer: `cmctl renew --all --all-namespaces`, or wait for each to renew.
4. **Remove the old certificate** from the network's file and `INTERNAL_CA_BUNDLE` once no certificate of the old CA is left.

### Notifications & GitLab Webhook Receiver

1. **GitLab Commit Status**:
   * [`shared/notifications/gitlab/`](shared/notifications/gitlab/provider.yaml) posts green/red commit statuses (`eventSeverity: info`) using a GitLab `api`-scoped token from `TF_VAR_gitlab_notification_token`.
2. **GitLab Push Webhook (`Receiver`)**:
   * After `shared/receiver/` reconciles on a workload cluster, retrieve the generated webhook path:
     ```bash
     kubectl -n flux-system get receiver gitlab -o jsonpath='{.status.webhookPath}'
     ```
   * In your GitLab project under **Settings → Webhooks**, add:
     * **URL**: `https://flux-webhook.<apps-subdomain>.<network-domain><webhookPath>`
     * **Secret token**: The same plaintext token encrypted in `shared/receiver/secret.yaml`
     * **Trigger**: `Push events`

### Management Cluster (`ImageUpdateAutomation`)

1. Every cluster's `TF_VAR_gitlab_deploy_token` is a Deploy Token with **`read_repository`** scope only. When bootstrapping a management cluster (`CLUSTER=management-<color>`), also supply `TF_VAR_image_automation_git_token` (and its username) as a **GitLab Project Access Token** (or Group Access Token) with **`write_repository`** scope (GitLab Deploy Tokens only support `read_repository`). Scope those CI variables to `management-*`—OpenTofu also guards injection with `local.cluster_env == "management"`, storing it as `image-automation-push` solely for `ImageUpdateAutomation`. Without it, automation cannot push.
2. As `mirror.sh` + Charon land new chart or image tags in Harbor, the ImagePolicies that `clusters/management/resourcesets/imageautomation.yaml` generates from the Mirror inventory pick the newest tag in each entry's range, and the ImageUpdateAutomations in `clusters/management/imageautomation/updates/` commit pinned `tag:` updates to the **`image-updates`** branch—review and merge the MR to promote them to `staging` and `production`.
3. Every ImageRepository on the management cluster sets `certSecretRef: harbor-ca`: Flux's controllers run in Pods and do not see the nodes' trust of Harbor (a Supervisor service's certificate). Supply `TF_VAR_harbor_ca`.

### Management Cluster: Devcontainer Pods

The admins' Devcontainer Pods (the `k8scontainer` repository) run on the management cluster, apart from workload clusters. `clusters/management/` is self-contained and independent of `apps/` and `shared/resourcesets/`:

* **`gatewayapi/`**: vendors the standard Gateway API `v1.7.0` CRDs (`TCPRoute` GA at `v1`) directly for the management cluster.
* **`resourcesets/namespaces.yaml`**: the only writer of the management cluster's Namespaces, `istio-system` (without `privileged` PSA) and `devcontainer` (`restricted` PSA). Each carries `prune: disabled` for both the `ResourceSet` and kustomize-controller, so devcontainer's admin PVCs are never pruned, and gets `harbor-ca` and `harbor-pull` copied from `flux-system`. It is a deliberate copy of the workload `namespaces` template without app inputs; a new `ResourceSet` that deploys into a namespace of its own needs an entry here.
* **`resourcesets/istio.yaml`**: a patch-free `ResourceSet` that waits for Gateway API CRDs and the `namespaces` `ResourceSet`, and deploys `istio-base` and `istiod` (`1.32.1`) directly without `istio-cni`, `ztunnel`, or the ambient profile so `gatewayClassName: istio` Gateways get a gateway Deployment and nothing joins a mesh. As on the Workload clusters, `OCIRepository` sources configure `certSecretRef: harbor-ca` and `secretRef: harbor-pull`, and `istiod` names its images at their Harbor paths (`image: pilot`, `global.proxy.image` and `global.proxy_init.image: proxyv2`, `global.hub: ${HARBOR_HOST}/${HARBOR_PROJECT}/istio`, `global.tag`) with `global.imagePullSecrets: [harbor-pull]`. One input, `version`, sets both chart tags and the image tag.
* **`resourcesets/devcontainer.yaml`**: a `ResourceSet` that waits for the `namespaces` `ResourceSet` and `HelmRelease/istiod` (`ready: true`), configures `ServiceAccount/default` (`prune: disabled`, `harbor-pull`, `automountServiceAccountToken: false`), defines the read-only (`devcontainer`, secret `devcontainer-git`) and push (`devcontainer-push`, secret `devcontainer-git-push`) `GitRepository` objects, syncs `./manifests/devcontainer` with `postBuild.substituteFrom: flux-runtime-info` and no patches, and runs the namespace's `ImageUpdateAutomation`, which commits only the Roster's `imageTag` to `image-updates`. The devcontainer repository commits nothing network-specific: its Registry, Site Config, Gateway address and Pod CIDR are Flux variables named after runtime facts (`HARBOR_HOST`, `HARBOR_PROJECT` and the `DEVCONTAINER_*` facts below), and its `tests/site/facts.env` is the contract. A fact added there is added to `bootstrap/vks` in the same change; with `StrictPostBuildSubstitutions` a missing one fails the sync. Its copy on another network differs only in the Roster's admins (see its Release Owner guide, "Carrying this repository to another network").

Supply the `TF_VAR_devcontainer_*` variables when bootstrapping the management cluster (`TF_VAR_harbor_ca` is required on every cluster). Because GitLab Deploy Tokens only support `read_repository`, a GitLab group deploy token can serve as both read tokens (`gitlab_deploy_token` and `devcontainer_deploy_token`), while `TF_VAR_devcontainer_push_token` requires a Project or Group Access Token with `write_repository`.

**Not blue/green.** The management cluster holds every admin's State Directory on cluster-local volumes, so it is upgraded in place (VKS rolling node upgrades), not replaced by a new color: the vSphere CSI volumes stay, and each Devcontainer Pod moves to another node, dropping its admin's live session. Announce those windows. Its name still carries a color (`<network>-management-<color>`), because bootstrap requires one. Blue/green here would mean moving the admins' volumes at each cutover and running two image automations against one repository.

**Outside this repository.** These settings live in other systems, so no check here sees them:

* **Infoblox:** a DNS name for `TF_VAR_devcontainer_gateway_address`. Admins give it to the devcontainer installer (`-GatewayHost`), so the address can change behind the name.
* **NetApp:** a snapshot policy on the datastore behind the management cluster's StorageClass. The devcontainer spec puts volume backups out of scope, but in-place upgrades and a mistaken PVC deletion both depend on the admins' volumes surviving. Ask the storage engineer; SnapMirror to another site covers losing the datastore.
* **Harbor and GitLab** settings for the devcontainer Releases (tag immutability, the `image-updates` merge request with `[skip ci]`): the devcontainer repository's Release Owner guide, "Settings outside this repository".

**Gateway API and Istio versions.** Both `apps/istio-system/controllers/gatewayapi/crds.yaml` and `clusters/management/gatewayapi/crds.yaml` vendor the **standard** v1.7.0 bundle, and Istio is 1.32.1: Istio reads TCPRoute at `v1` (GA in Gateway API v1.6.0) only from 1.31 (istio/istio#60766); 1.30 read `v1alpha2`, which the standard channel no longer serves. From v1.7.0 the bundle carries a `safe-upgrades` ValidatingAdmissionPolicy (Kubernetes 1.30+) that refuses CRD downgrades. Istio 1.31+ publishes upstream charts at `blob.istio.io/istio-release/charts` (OCI: `ghcr.io/istio/release/charts`); this repository mirrors DHI's builds (`bootstrap/mirror/platform.yaml`).

### Blue/Green Cutover & Retirement

1. **Build & Verify**: Trigger the pipeline with `CLUSTER=<env>-<new-color>`. `smoke-test` verifies every app over HTTPS against the new cluster's gateway IP (`--resolve`) before DNS changes.
2. **Cut Over / Roll Back**: Repoint the wildcard DNS record (`*.<apps-subdomain>.<network-domain>`) to the new cluster's gateway IP (or back to the old IP to roll back).
3. **Re-add the Admins**: Once each admin has signed in on the new color, add them again to `flux-admins` and `headlamp-admins` by hand in the Keycloak admin console (realm `midworld`). Until then they have no access to the Flux UI and Headlamp.
4. **Retire Old Color**: Delete the old CAPI `Cluster` manifest from your management repo, then delete its state under **Operate → Terraform states** in GitLab.

The new color's Keycloak starts with an empty database. Active Directory users are imported again at their first sign-in, with their AD groups and stigman roles. Local users and hand-added group members do not move across. An admin account that moves out of the `Active Directory - Server Admins Old` OU probably needs step 3 too, on a running cluster: Keycloak may import it as a new user.

---

## Documentation

* [Team Training Plan & Architecture Flowcharts](docs/training.md)
* [Architecture Decision Records](docs/adr/)
* [Glossary](GLOSSARY.md)
* [vSphere Supervisor CI Access Setup](bootstrap/supervisor/readme.md)
* [Harbor Artifact Mirroring (`flux mirror`)](bootstrap/mirror/readme.md)
* [Keycloak realm config (`keycloak-config-cli`)](apps/sso/configs/configcli/readme.md)
