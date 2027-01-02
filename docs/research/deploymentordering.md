# trust-manager, retries and CRD ordering on new clusters

Date: 2026-12-31. Sources are pinned to commits in the links, at the versions this repo deploys where possible. Nothing was tested on a cluster. "Inference" marks our reasoning, not something a source says.

The open decisions this informs: (a) replace trust-manager with a static `trusted-ca` copied by the `namespaces` ResourceSet, (b) let each component's configs wait only for its own controllers and leave other missing CRDs to retries, (c) let `apps` wait only for istio-system.

## Short answer

- **trust-manager does more than join files, but this repo uses little of the rest.** What (a) would really lose is the in-cluster PEM check, drift repair within seconds, a status on the Bundle, and an easy path to Java keystores or CA sources created inside the cluster.
- **`copyFrom` has one ordering advantage.** The same pass that creates a namespace also creates its ConfigMap, before any controller runs.
- **The Flux team does not document failed reconciles as a normal trade-off, as far as we could find.** Its docs recommend `dependsOn`, and the ResourceSet docs recommend waiting for CRDs. Retries are documented as recovery from failure.
- **Retries still work.** This repo already relies on them in two places. The cost is delay, error events and red commit statuses.
- **Few likely future apps would add a dependency like Istio's.** Istio is special because the `apps` ResourceSet itself creates `AuthorizationPolicy` objects for every app. The strongest other case is an app that brings its own CNPG `Cluster`, and RBAC would refuse that today even with the CRD present.
- **For (c), waiting for istio-system has to include its configs**, which in turn need cert-manager.

## 1. What trust-manager offers beyond one `ca.crt`

| Feature | Needed here now? | `copyFrom` plus our CI scripts |
|---|---|---|
| Sources: ConfigMap, Secret, inline text, [public CA package][tm-src] | Only ConfigMaps from Git | Static ConfigMap only. No public CA package |
| [JKS and PKCS#12][tm-src] output | No consumer found | Not covered |
| [Secret targets][tm-secret], off by default | No | `copyFrom` also copies Secrets |
| Namespace selection | All namespaces get it | Covered for namespaces the ResourceSet creates, not for others |
| [Strict PEM check][tm-pem]: rejects private keys and invalid certificates | Yes | `validate-certificates` checks the same and more, but only on pull requests and pre-commit. `copyFrom` [does not check content][fo-copy] |
| [Deduplication][tm-dedup] | Yes, slightly | `update-dodca` does it for the DoD list |
| [Dropping expired or non-CA certificates][tm-filter] | **Off by default, and not turned on here** | The scripts already drop or reject these in Git |
| Keeps the [last good copy][tm-error] when a source is broken | Yes | Partly: existing copies stay, but a missing source fails the whole `namespaces` ResourceSet |
| [Watches its targets][tm-watch], so it repairs changes at once | Nice to have | Repaired at the next reconcile, [1 hour][fo-interval] by default |
| New source content reaches all namespaces at once | Yes | Yes, if the source has the [`reconcile.fluxcd.io/watch: Enabled`][fo-watch] label; otherwise at the next reconcile |
| New namespaces get the bundle at once | Yes, once trust-manager runs | Yes, and before any controller runs |
| `Synced` condition, events and metrics | Used as a health check | ResourceSet status only |

**CA rotation.** The [advice][tm-rot] is to trust the old and new root together during a change, from a copy you control. That works the same with a static file.

**What keeping it costs.** A Deployment, a CRD, a webhook, a cert-manager dependency in our setup, and two mirrored artifacts. The API is also changing: [`Bundle` will be replaced by `ClusterBundle`][tm-cb] with a different spec, so users must rewrite their YAML. The new API [drops JKS][tm-alpha].

**When trust-manager would win** (inference):

- Software, often Java, that only reads `.jks` or `.p12`.
- A CA created in the cluster, for example by cert-manager, used directly as a source.
- Public CAs needed next to the DoD CAs.
- Different bundles for different namespaces, or sources owned by several teams.
- Namespaces that Flux does not create.
- An urgent CA removal on many clusters. Its docs name [a CA compromise][tm-comp] as a use case. Here both options start with the same Git change, so the difference is small.

**What (a) changes in this repo** (inference). The internal CA and the DoD list are two sources today, and `copyFrom` takes one ConfigMap. Something must still join them, such as a script, or consumers must read two keys. The scripts also have the current paths built in. A ConfigMap can hold [at most 1 MiB][k8s-cm-size].

### Removing trust-manager

- Each target ConfigMap has an [ownerReference to its Bundle][tm-owner]. **Deleting the Bundle therefore makes Kubernetes delete every `trusted-ca`** ([garbage collection][k8s-gc]).
- Deleting only the Deployment leaves the ConfigMaps in place, no longer updated.
- The chart [keeps its CRD on uninstall][tm-keep], so the Bundle stays too. Deleting the CRD deletes the Bundle and then the ConfigMaps.
- If the ResourceSet takes over the same name, the old ownerReference probably stays, because server-side apply does not remove fields owned by another manager (inference). A later Bundle deletion would then remove the new copies until the next reconcile. While both run, they overwrite each other.
- Safer orders (inference, test on staging): stop trust-manager, then delete the Bundle with `--cascade=orphan`; or use a new ConfigMap name and move the consumers first.

## 2. Does the Flux team call failed reconciles normal?

**No statement found that does.** Every ordering source we read recommends dependencies:

| Source | Status | What it says |
|---|---|---|
| [kustomize-controller spec][kc-dep] | Official | Before installing custom resources, "the CRDs and the related controller must exist in the cluster" |
| [helm-controller spec][hc-dep] | Official | Same advice, for HelmRelease `dependsOn` |
| [flux2-kustomize-helm-example][ex-dep] | Official example | `dependsOn` "ensures that the Kubernetes CRDs are registered on the cluster, before Flux applies any custom resources" |
| [Flux blog, Kyverno policies][blog-kyv] | Official blog | An explicit dependency, because the CRDs do not exist until Kyverno is installed |
| [ResourceSet docs][fo-dep] | Official, ControlPlane | "is recommended to define dependencies on CustomResourceDefinitions if the ResourceSet deploys Flux HelmReleases which contain custom resources" |
| [D2 infra README][d2i-order] | ControlPlane reference | CRDs and controllers come before custom resources |

The nearest support for retries is about recovery, not ordering. [`retryInterval`][kc-retry] is "exclusively meant for failure retries". The code comment on `RetryOnFailure` says it [retries indefinitely and clears failures on success][hc-feat]. We enable that gate.

**Evidence for lighter gates.** The official sources do not require global phases:

- D2 makes each component's configs wait for [that component's controllers][d2-infra] only. It also expects the platform team to [set dependencies between components][d2f-readme], so it is not a precedent for leaving those to retries.
- D2's guide (March 2025 [PDF][d2-pdf], page 19) dropped the earlier Kyverno-first dependency, because one policy failure stopped everything else.
- The official example does use global phases, as this repo does now.

### What a failure looks like

| Case | What happens | Retry |
|---|---|---|
| Kustomization with a missing CRD | All objects in a stage are [dry-run before any is applied][ssa-all], so one missing CRD holds back the rest of the folder. CRDs, Namespaces and ClusterRoles go in [an earlier stage][ssa-stage]. Each attempt sends an [error event][kc-err] | `retryInterval`, 2 minutes here |
| HelmRelease with a missing CRD | Helm [stops before creating anything][helm-build] | [5 minutes][hc-retry] by default |
| Kustomization waiting on `dependsOn` | Not applied. Sends an [info event][kc-wait] | [30 seconds][kc-requeue] |
| ResourceSet waiting on `dependsOn` | Not applied | [5 seconds][fo-dep] |
| Pod with a missing ConfigMap | The Pod [won't start][k8s-missing] unless the reference is optional, and starts once the ConfigMap exists. This is Kubernetes behaviour; Flux only sees a workload that is not ready | kubelet |

### What it costs

- **Time.** Up to one retry interval after the CRD appears, so 2 or 5 minutes against 5 or 30 seconds for a dependency.
- **Noise.** Our Alert sends info and error events to GitLab. The provider turns [info into success and error into failed][nc-gitlab]. So a dependency wait shows green and a missing CRD shows red until a later event replaces it. Repeats of the same message are [limited to one per 5 minutes][nc-rate].
- **Hidden faults** (inference). A real mistake, such as a wrong API version, looks the same as a CRD that has not arrived yet.
- **Not a failed pipeline by itself** (inference). `verify-flux` waits up to 30 minutes for Ready, so it tolerates temporary failures.

### This repo already relies on retries

Read from the manifests, not observed on a cluster:

- The `receiver` Kustomization contains an `HTTPRoute` and has no `dependsOn`.
- The `flux-operator` HelmRelease enables its `HTTPRoute` and has no `dependsOn`.

Both start before istio-system installs the Gateway API CRDs.

## 3. Which other CRDs could apps need first?

### What we use today

| Kinds | Supplied by | Used by |
|---|---|---|
| `Gateway`, `HTTPRoute` | istio-system controllers (vendored Gateway API) | istio-system, sso, headlamp, stigman, receiver, flux-operator |
| `AuthorizationPolicy`, `PeerAuthentication` | Istio | istio-system, sso, headlamp, stigman, **the `apps` ResourceSet for every app** |
| `Certificate`, `ClusterIssuer` | cert-manager | cert-manager configs, istio-system configs, trust-manager |
| `Cluster` (CNPG) | cnpg | sso configs |
| `Keycloak` | sso controllers | sso configs |
| `ValidatingPolicy` | kyverno | kyverno configs |
| `Bundle` | trust-manager | trust-manager configs |

So under (b), three configs folders would depend on another component (inference): **istio-system** on cert-manager, **sso** on CNPG and Istio, and **headlamp** on Istio. The other folders use only their own CRDs.

**For (c), "istio-system" must mean its configs.** The `main-gateway` and the ClusterRole that lets apps manage `AuthorizationPolicy` are both in `istio-system/configs`. That folder also holds a `Certificate`, so `apps` would still wait for cert-manager indirectly. Together with (b), it would no longer wait for Kyverno's policies, sso or CNPG. Stigman already waits for its Keycloak realm in an init container.

### Apps run as `admin`, so a CRD is not enough

[ADR 0002](../adr/0002-apps-run-as-namespace-limited-serviceaccounts.md) gives each app the `admin` role in its own namespace. `admin` covers a custom resource only if some ClusterRole [aggregates][k8s-agg] it.

| Kind | Can an app create it? |
|---|---|
| `Certificate`, `Issuer` | Yes, [cert-manager aggregates by default][cm-agg] |
| `HTTPRoute`, `AuthorizationPolicy` | Yes, through this repo's own ClusterRoles |
| `TLSRoute` and other Gateway API routes | No, not in our ClusterRole |
| CNPG `Cluster`, `ScheduledBackup` | **No.** The chart has a switch, [off by default][cnpg-agg], and we do not set it |
| Kyverno `PolicyException` | [RBAC yes][kyv-agg], but the [feature is off by default][kyv-exc] |
| `ServiceMonitor` | Not with kube-prometheus-stack defaults ([off][kps-agg]). How the work cluster is set up is unknown |
| `ExternalSecret` | Yes, [on by default][eso-agg] |
| KEDA `ScaledObject` | No, [off by default][keda-agg] |

### What we might deploy later

All rows are inference from hints in this repo, its issues and its image mirror.

| Candidate | Hint | Would apps have to wait for it? |
|---|---|---|
| Prometheus kinds (`ServiceMonitor`, `PodMonitor`) | **Strong** that they exist, **weak** that this repo supplies them. #40 was closed as not planned because the work cluster already has a Prometheus stack | Usually no. Charts we checked leave it off ([cert-manager][cm-sm], [Harbor][harbor-sm]) or skip it if the CRD is missing ([External Secrets][eso-sm], [Velero][velero-sm], [Keycloak][kc-sm]). Yes if an app turns it on |
| App with its own CNPG `Cluster` | **Medium.** CNPG is here for sso | **Yes**, there is no toggle. Also needs the RBAC switch |
| CNPG backups with the Barman Cloud plugin | **Strong**, #89 | No. It is a component that needs CNPG and [cert-manager][barman] |
| `TLSRoute` for smart cards | **Strong**, #99 | No. It belongs to sso, and Gateway API is already installed |
| GitLab, GitLab Runner | **Weak to medium**: a removed Keycloak client and a mirrored chart | Not checked |
| Velero, volume snapshots | **Weak**, "left out for now" in #89 | No, components. Snapshot CRDs are [the Kubernetes distribution's job][k8s-snap] |
| Trivy Operator, NeuVector | **Weak**, guessed from the DoD setting and Trivy mirroring | No, components |
| External Secrets | **Weak**, SOPS is in use | **Yes**, an app's Secret would be missing until it runs |
| KEDA | **No hint** | **Yes** for apps that use `ScaledObject` |

**Result.** Of these, only CNPG `Cluster`, `ExternalSecret` and `ScaledObject` would be hard needs for an app, and only the first has a real hint. Each would affect the apps that use it, not all apps. The rest are needs between components, or optional features.

### Ways to handle the next one

| Option | Evidence for | Evidence against |
|---|---|---|
| One `dependsOn` in `apps` per platform component | [D2 does this][d2-apps]: its apps wait for monitoring, and its [podinfo turns on a `ServiceMonitor`][d2-podinfo]. The expression only requires one earlier success, so later faults do not block apps | Every app waits, including those that do not need it |
| `apps` waits for a CRD | [Recommended][fo-dep] in the ResourceSet docs, checked every 5 seconds. Also works for CRDs this repo does not supply | A CRD existing does not mean its controller or webhook is ready. If the cluster never gets the CRD, no app deploys |
| `dependsOn` per app | Flux Operator's guide [passes `dependsOn` as an input][fo-app], and an ExternalArtifact can [export the list][fo-export]. Only the affected app waits | More template logic. Each app must declare its needs |
| CRDs first, in a separate step | [home-ops does this][ho-crds] to avoid "dependsOn chains on nearly every Kustomization" | A community repo, not the Flux team. CRD versions must match the charts. Does not wait for controllers |
| Retries only | Works, and needs no configuration | Not recommended by the docs above. Costs listed in section 2 |

These can be combined. Istio fits a wait for all apps, because all apps need it; the others fit a wait per app (inference).

## Not found / not verified

- **Maintainer comments.** Issues and discussions in the Flux GitHub organisation could not be read from here (403). A maintainer may have said retries are fine; we cannot confirm or rule it out. We searched the Flux website source, the controller specs and the reference repos.
- **Cluster behaviour.** Retry timing, commit statuses and the trust-manager removal steps come from docs and code, not a test.
- **The staged apply code** was read on the `main` branch of `fluxcd/pkg`, not the exact version in our kustomize-controller.
- **Hardened chart.** We deploy a hardened build of the trust-manager chart, but read the upstream chart. Its defaults could differ.
- **VKS.** Whether it ships snapshot or Prometheus CRDs was not checked.
- **Charts for possible future apps** were read at a recent commit, not a version we have chosen.
- **Istio ambient.** What happens to Pods that start before Istio is ready was not checked here. It matters for (b), and was later tested on a kind cluster: see "The Keycloak operator starts after the mesh" in ADR 0006.

[tm-src]: https://github.com/cert-manager/website/blob/cf4d3cdec4df494b5f5c5c20ed2a528c87db37b9/content/docs/trust/trust-manager/README.md?plain=1#L103-L157
[tm-comp]: https://github.com/cert-manager/website/blob/cf4d3cdec4df494b5f5c5c20ed2a528c87db37b9/content/docs/trust/trust-manager/README.md?plain=1#L350-L356
[tm-rot]: https://github.com/cert-manager/website/blob/cf4d3cdec4df494b5f5c5c20ed2a528c87db37b9/content/docs/trust/trust-manager/README.md?plain=1#L488-L519
[tm-cb]: https://github.com/cert-manager/website/blob/cf4d3cdec4df494b5f5c5c20ed2a528c87db37b9/content/announcements/2025-09-05-trust-manager-clusterbundle.md?plain=1#L10-L14
[tm-alpha]: https://github.com/cert-manager/trust-manager/blob/d2b8e492c7a99bc69a85fb6ca666ea960c60cecf/docs/alphav2-changes.md?plain=1#L14
[tm-secret]: https://github.com/cert-manager/trust-manager/blob/d2b8e492c7a99bc69a85fb6ca666ea960c60cecf/deploy/charts/trust-manager/values.yaml#L208-L225
[tm-keep]: https://github.com/cert-manager/trust-manager/blob/d2b8e492c7a99bc69a85fb6ca666ea960c60cecf/deploy/charts/trust-manager/values.yaml#L16-L21
[tm-filter]: https://github.com/cert-manager/trust-manager/blob/d2b8e492c7a99bc69a85fb6ca666ea960c60cecf/deploy/charts/trust-manager/values.yaml#L283-L289
[tm-pem]: https://github.com/cert-manager/trust-manager/blob/d2b8e492c7a99bc69a85fb6ca666ea960c60cecf/pkg/util/cert_pool.go#L99-L163
[tm-dedup]: https://github.com/cert-manager/trust-manager/blob/d2b8e492c7a99bc69a85fb6ca666ea960c60cecf/pkg/util/cert_pool.go#L165-L175
[tm-error]: https://github.com/cert-manager/trust-manager/blob/d2b8e492c7a99bc69a85fb6ca666ea960c60cecf/pkg/bundle/bundle.go#L108-L140
[tm-watch]: https://github.com/cert-manager/trust-manager/blob/d2b8e492c7a99bc69a85fb6ca666ea960c60cecf/pkg/bundle/controller.go#L162-L239
[tm-owner]: https://github.com/cert-manager/trust-manager/blob/d2b8e492c7a99bc69a85fb6ca666ea960c60cecf/pkg/bundle/internal/target/target.go#L389-L403
[fo-copy]: https://github.com/controlplaneio-fluxcd/flux-operator/blob/f0962426db6f74f1a1e39432957136bb1d5ff537/internal/copier/resources.go#L29-L94
[fo-watch]: https://github.com/controlplaneio-fluxcd/flux-operator/blob/f0962426db6f74f1a1e39432957136bb1d5ff537/docs/api/v1/resourceset.md?plain=1#L482-L503
[fo-interval]: https://github.com/controlplaneio-fluxcd/flux-operator/blob/f0962426db6f74f1a1e39432957136bb1d5ff537/docs/api/v1/resourceset.md?plain=1#L1060-L1062
[fo-dep]: https://github.com/controlplaneio-fluxcd/flux-operator/blob/f0962426db6f74f1a1e39432957136bb1d5ff537/docs/api/v1/resourceset.md?plain=1#L971-L1012
[fo-app]: https://github.com/controlplaneio-fluxcd/flux-operator/blob/f0962426db6f74f1a1e39432957136bb1d5ff537/docs/guides/resourcesets/rset-app-definition.md?plain=1#L312-L338
[fo-export]: https://github.com/controlplaneio-fluxcd/flux-operator/blob/f0962426db6f74f1a1e39432957136bb1d5ff537/docs/api/v1/resourcesetinputprovider.md?plain=1#L178-L183
[kc-dep]: https://github.com/fluxcd/kustomize-controller/blob/7981b14cca8877bbd0693880a2225bbc1c3da9a5/docs/spec/v1/kustomizations.md?plain=1#L430-L493
[kc-retry]: https://github.com/fluxcd/kustomize-controller/blob/7981b14cca8877bbd0693880a2225bbc1c3da9a5/docs/spec/v1/kustomizations.md?plain=1#L236-L241
[kc-err]: https://github.com/fluxcd/kustomize-controller/blob/7981b14cca8877bbd0693880a2225bbc1c3da9a5/internal/controller/kustomization_controller.go#L317-L328
[kc-wait]: https://github.com/fluxcd/kustomize-controller/blob/7981b14cca8877bbd0693880a2225bbc1c3da9a5/internal/controller/kustomization_controller.go#L274-L279
[kc-requeue]: https://github.com/fluxcd/kustomize-controller/blob/7981b14cca8877bbd0693880a2225bbc1c3da9a5/main.go#L125
[hc-dep]: https://github.com/fluxcd/helm-controller/blob/e398cd10d266f435cc3945730133a7e3314c98be/docs/spec/v2/helmreleases.md?plain=1#L452-L462
[hc-retry]: https://github.com/fluxcd/helm-controller/blob/e398cd10d266f435cc3945730133a7e3314c98be/docs/spec/v2/helmreleases.md?plain=1#L684-L706
[hc-feat]: https://github.com/fluxcd/helm-controller/blob/e398cd10d266f435cc3945730133a7e3314c98be/internal/features/features.go#L83-L89
[ssa-all]: https://github.com/fluxcd/pkg/blob/2af20814330b840a1d5381f7d4ebd5bd1a4f1d0e/ssa/manager_apply.go#L388-L445
[ssa-stage]: https://github.com/fluxcd/pkg/blob/2af20814330b840a1d5381f7d4ebd5bd1a4f1d0e/ssa/manager_apply.go#L453-L532
[nc-gitlab]: https://github.com/fluxcd/notification-controller/blob/8b17412fcb3447257d68687cf1a5ecc46bea1043/internal/notifier/gitlab.go#L123-L132
[nc-rate]: https://github.com/fluxcd/notification-controller/blob/8b17412fcb3447257d68687cf1a5ecc46bea1043/docs/spec/v1/events.md?plain=1#L57-L65
[helm-build]: https://github.com/helm/helm/blob/v4.3.3/pkg/action/install.go#L404-L408
[ex-dep]: https://github.com/fluxcd/flux2-kustomize-helm-example/blob/4f1a5b1051b469108d1bdf0ebec6c814427e3834/README.md?plain=1#L261-L262
[blog-kyv]: https://github.com/fluxcd/website/blob/1c796be7d7722b003e3f951037a57c0ccb82f189/content/en/blog/2022-09-01-manage-kyverno-policies-as-ocirepositories/index.md?plain=1#L163
[d2i-order]: https://github.com/controlplaneio-fluxcd/d2-infra/blob/9be8b0f25b13c51fee33c64c092f4c94fc9e5e7b/README.md?plain=1#L55-L56
[d2-infra]: https://github.com/controlplaneio-fluxcd/d2-fleet/blob/42528a7bac1e1a20fe865af2ef1ee49f9d6412b9/tenants/infra.yaml#L105-L112
[d2f-readme]: https://github.com/controlplaneio-fluxcd/d2-fleet/blob/42528a7bac1e1a20fe865af2ef1ee49f9d6412b9/README.md?plain=1#L150-L154
[d2-apps]: https://github.com/controlplaneio-fluxcd/d2-fleet/blob/42528a7bac1e1a20fe865af2ef1ee49f9d6412b9/tenants/apps.yaml#L9-L15
[d2-podinfo]: https://github.com/controlplaneio-fluxcd/d2-apps/blob/79667260d4575dcd10d9fdaa931430ee4451894c/components/frontend/base/podinfo.yaml#L32-L37
[d2-pdf]: https://github.com/controlplaneio-fluxcd/distribution/blob/ec3ac6a8e8eb297d62a4e1ee17422173f7b7c8f0/guides/ControlPlane_Flux_D2_Reference_Architecture_Guide.pdf
[ho-crds]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/bootstrap/helmfile/crds.yaml#L4-L11
[k8s-missing]: https://github.com/kubernetes/website/blob/7e299f07554187bc46c7d46b854190d8d90c74e8/content/en/docs/tasks/configure-pod-container/configure-pod-configmap.md?plain=1#L872-L878
[k8s-cm-size]: https://github.com/kubernetes/website/blob/7e299f07554187bc46c7d46b854190d8d90c74e8/content/en/docs/concepts/configuration/configmap.md?plain=1#L37
[k8s-gc]: https://github.com/kubernetes/website/blob/7e299f07554187bc46c7d46b854190d8d90c74e8/content/en/docs/concepts/architecture/garbage-collection.md?plain=1#L42
[k8s-agg]: https://github.com/kubernetes/website/blob/7e299f07554187bc46c7d46b854190d8d90c74e8/content/en/docs/reference/access-authn-authz/rbac.md?plain=1#L316-L333
[k8s-snap]: https://github.com/kubernetes/website/blob/7e299f07554187bc46c7d46b854190d8d90c74e8/content/en/docs/concepts/storage/volume-snapshots.md?plain=1#L66
[cm-agg]: https://github.com/cert-manager/cert-manager/blob/v1.21.3/deploy/charts/cert-manager/templates/rbac.yaml#L425-L471
[cm-sm]: https://github.com/cert-manager/cert-manager/blob/v1.21.3/deploy/charts/cert-manager/values.yaml#L660-L662
[cnpg-agg]: https://github.com/cloudnative-pg/charts/blob/dde087b178f0e4324c149946b8e7cade5795ea36/charts/cloudnative-pg/values.yaml#L135
[kyv-agg]: https://github.com/kyverno/kyverno/blob/v1.19.2/charts/kyverno/templates/rbac/policies.yaml#L36
[kyv-exc]: https://github.com/kyverno/kyverno/blob/v1.19.2/charts/kyverno/values.yaml#L915-L918
[kps-agg]: https://github.com/prometheus-community/helm-charts/blob/fa610f0dd7563460a976d9830a1a1153eaad2cbb/charts/kube-prometheus-stack/values.yaml#L353-L355
[eso-agg]: https://github.com/external-secrets/external-secrets/blob/80b4542966098c009db172e4993725c8ea914937/deploy/charts/external-secrets/values.yaml#L262
[eso-sm]: https://github.com/external-secrets/external-secrets/blob/80b4542966098c009db172e4993725c8ea914937/deploy/charts/external-secrets/values.yaml#L326-L343
[keda-agg]: https://github.com/kedacore/charts/blob/cb1f47943768011ca3504c506f4bc33a5ffdc23a/keda/values.yaml#L374
[harbor-sm]: https://github.com/goharbor/harbor-helm/blob/9f4c8d33cb5dc53459d60de6f6f14d2606a93fc9/values.yaml#L438-L441
[velero-sm]: https://github.com/vmware-tanzu/helm-charts/blob/2f843578cf45e7bfe0afe26ccd393cebc7aad1ef/charts/velero/templates/servicemonitor.yaml#L1
[kc-sm]: https://github.com/keycloak/keycloak/blob/26.8.2/docs/guides/operator/advanced-configuration.adoc?plain=1#L594-L600
[barman]: https://github.com/cloudnative-pg/plugin-barman-cloud/blob/1700a1fea87cd3144981821729568b266d8cba58/web/docs/intro.md?plain=1#L22-L36
