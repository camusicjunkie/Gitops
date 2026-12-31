# How the reference projects handle cert-manager, and what it means for `trusted-ca`

Date: 2026-12-31. Sources are pinned: [d2-infra][infra], [d2-fleet][fleet], [home-ops][ho] and [cluster-template][ct] at the commits in the links. "Inference" marks our reasoning, not something a source says.

## Short answer

- **Neither project distributes a CA bundle.** trust-manager, `Bundle` and similar names appear nowhere in the four repos. No reference confirms or refutes the proposal.
- **Both order cert-manager per component, not globally.** In D2, cert-manager's configs wait only for cert-manager's controllers. Our gate, where every `configs/` waits for every `controllers/`, is stricter than either reference and is what makes `trusted-ca` late.
- **Giving the Bundle its own Kustomization that waits only for trust-manager fits D2's pattern** (inference). A plain Flux Kustomization is enough; it does not need a ResourceSet.
- **Moving Headlamp's HelmRelease is a separate choice, and we advise against it for now.** It would run Headlamp before its AuthorizationPolicies exist, and the early Bundle does not require it.

## 1. D2 reference architecture

**Layout.** Each component has `controllers/` ("CRD definitions and controllers") and `configs/` ("Custom Resources of controllers"), so CRDs and controllers reconcile first ([README][d2-readme]). The HelmRelease is in [controllers/base][d2-hr], the ClusterIssuer in [configs/base][d2-issuer].

**Ordering.** One `infra` ResourceSet creates two Kustomizations per component, in the component's own namespace. `infra-configs` has `dependsOn: infra-controllers`, and both set `wait: true` ([infra.yaml][d2-ks]). The dependency has no namespace, so it means the same component's controllers. Nothing orders cert-manager against monitoring, and there are no custom health checks for the issuer.

The `apps` ResourceSet depends only on monitoring's `infra-configs`, with `readyExpr: status.observedGeneration >= 0` ([apps.yaml][d2-apps]). So D2 apps wait for neither cert-manager nor a Ready issuer (inference from the expression).

**CRDs.** The chart installs them: `crds.enabled: true`, `keep: false` ([values][d2-crds]).

**Issuer and environments.** One Let's Encrypt `ClusterIssuer` using HTTP-01 through nginx. [Staging][d2-stg] and [production][d2-prod] patch only the ACME server URL. The controllers overlays are identical.

**Bootstrap.** Bootstrap installs the Flux Operator and a FluxInstance; cert-manager is not part of it ([README][d2-boot]). Flux installs it afterwards.

**Updates.** An [ImagePolicy][d2-policy] tracks the chart (`>=1.0.0`). Flux [pushes changes to an `image-updates` branch][d2-auto], and a [workflow][d2-pr] opens the pull request. Staging follows the `latest` artifacts and production `latest-stable` ([README][d2-tags]).

**CA bundles.** Not addressed in the repos or the [guide PDF][d2-pdf] (March 2025). The PDF does record a relevant lesson: D1 deployed Kyverno's controllers and configs before everything else, so a policy failure halted all other components, and D2 removed that dependency (page 19).

## 2. onedr0p/home-ops

**Install and bootstrap.** Helmfile installs cert-manager before Flux exists: `cilium → coredns → spegel → cert-manager → external-secrets → onepassword-connect → flux-operator → flux-instance` ([README][ho-order], [apps.yaml][ho-apps]). The templates read chart, version and values from the [same HelmRelease files][ho-tpl] that Flux later manages.

**CRDs.** [`crds.yaml`][ho-crds] applies some CRDs before any release, to avoid "dependsOn chains on nearly every Kustomization". cert-manager is not in that list; its CRDs come with the release (`crds.enabled: true`, [HelmRelease][ho-hr]), which is still before Flux.

**Issuer.** One production Let's Encrypt [`ClusterIssuer`][ho-issuer], DNS-01 through Cloudflare, profile `shortlived`. It sits in the [same folder][ho-kust] as the HelmRelease, with no controllers/configs split. That works on a new cluster because bootstrap already installed the CRDs (inference). The Kustomization is Ready only when the HelmRelease and the issuer are ([ks.yaml][ho-ks]).

**Requesting certificates.** Apps request none. One [wildcard `Certificate`][ho-cert] is created in `network`, and the Envoy [gateways][ho-gw] reference its Secret.

**Import and export.** [`certificates-import`][ho-certks] restores the certificate Secret from 1Password. `certificates-export` depends on it, creates the `Certificate`, and [pushes][ho-push] the Secret back. The [import][ho-import] runs once and carries cert-manager's annotations, apparently so that a rebuilt cluster reuses the certificate instead of ordering a new one (inference; no comment says why).

**Per-app ordering.** There are no global phases. Each app's `ks.yaml` declares its own needs:

- `dependsOn` only where needed. For example, database apps list the [CNPG catalog and plugin][ho-cnpg].
- `wait: true` or targeted `healthChecks` with CEL expressions, on some Kustomizations only.
- No `ks.yaml` outside cert-manager's folder names cert-manager. Bootstrap order and a default [`retryInterval: 2m`][ho-retry] cover the rest.

**Private CA.** None. Certificates are publicly trusted, so home-ops does not have our problem.

### Where cluster-template differs

- It always creates a [self-signed `internal-ca` issuer][ct-issuer] and uses it unless the Cloudflare add-on or a custom issuer is set ([sample config][ct-sample]). This is the closest match to our internal CA.
- It does **not** distribute that CA in the cluster. Comments and the [README][ct-readme] only say that outside clients must trust it.
- The Let's Encrypt issuer is a separate [`cloudflare-issuer` Kustomization][ct-cf] with `dependsOn: cert-manager` and its own health check. That is a small, single-purpose Kustomization depending on one controller, the shape proposed here.
- Its bootstrap is shorter, but cert-manager still comes [before Flux][ct-apps].

## 3. Comparison

| | D2 | home-ops | cluster-template | Ours |
|---|---|---|---|---|
| cert-manager installed by | Flux | Helmfile, then Flux | Helmfile, then Flux | Flux |
| Issuer location | `configs/` | with the HelmRelease | with the HelmRelease; ACME separate | `configs/` |
| Issuer waits for | its own controllers | nothing (CRDs from bootstrap) | same; ACME waits for cert-manager | **all** controllers |
| Issuer kind | ACME HTTP-01 | ACME DNS-01 | self-signed CA, or ACME DNS-01 | internal CA |
| Issuer health check | `wait` only | CEL on `Ready` | CEL on `Ready` | `wait` only |
| CA distribution | none | none | none | trust-manager `Bundle` |
| Version updates | Flux image automation | Renovate | Renovate | Flux image automation |

## 4. What this means for us

### The problem today

`component-configs` waits for `component-controllers` ([configs.yaml](../../shared/resourcesets/configs.yaml)), which waits for every controllers Kustomization to be healthy ([controllers.yaml](../../shared/resourcesets/controllers.yaml)). A Pod does not start while a non-optional ConfigMap it mounts is missing ([Kubernetes docs][k8s-cm]). A controller that mounts `trusted-ca` therefore blocks the phase that creates it.

- **Nothing is blocked today.** The two component users, [Headlamp](../../apps/headlamp/configs/helmrelease.yaml) and [Keycloak](../../apps/sso/configs/keycloak.yaml), are in `configs/`, and apps come later still.
- **The delay affects new clusters.** Once `trust-manager-configs` exists, it reconciles on its own, so later CA changes do not pass through the gate (inference).
- **The objection still holds.** Any future controller needing the bundle would have to be placed in the wrong folder, as Headlamp's HelmRelease was.

### The proposal

**Separate Bundle Kustomization: sound, with these conditions (inference unless linked).**

1. It depends on the `trust-manager` *Kustomization*, not on the `component-controllers` ResourceSet, which would bring the deadlock back. The Kustomization is Ready only once its health checks pass, and Flux's own `dependsOn` example is [cert-manager, then its custom resources][flux-dep].
2. `component-controllers` must not depend on it either. That would be a cycle.
3. `component-configs` or `apps` should wait for it. Today a broken CA source stops `apps` on a new cluster; excluding the Bundle from `component-configs` would silently drop that check. A ResourceSet can depend on a single Kustomization, as [D2's does][d2-apps].
4. It carries over `wait: true`, the `Bundle` health expression and `deletionPolicy: Orphan`.
5. It needs a name other than `trust-manager-configs`, so the old and new owners do not fight over one object. `Orphan` should keep the Bundle in place during the switch. Test this on staging.
6. cert-manager and trust-manager can never mount `trusted-ca`, nor can anything they need to become Ready. trust-manager's HelmRelease [waits for cert-manager](../../apps/trust-manager/controllers/helmrelease.yaml).

**A new ResourceSet is unnecessary.** It would generate one fixed object. A plain Flux Kustomization in `shared/resourcesets/` with `dependsOn: trust-manager` does the same. To exclude the Bundle from `component-configs`, the operator documents a [conditional `reconcile: disabled` annotation][rs-cond].

**Moving Headlamp: not needed, and it has a cost.** It would avoid the deadlock, but:

- Headlamp's namespace denies inbound traffic only through the policies in its `configs/` ([ADR 0003](../adr/0003-ambient-namespaces-deny-inbound-by-default.md)). Those need Istio's CRDs, so they stay in the later phase, and on a new cluster Headlamp would run without them until then.
- `component-controllers`, and so everything after it, would also wait for trust-manager, the Bundle and Headlamp in sequence.
- Headlamp is not a controller, and nothing depends on it. Its comment in `configs/kustomization.yaml` should be reworded to give the policy reason instead of the deadlock.

### Alternatives

| Option | Assessment (inference) |
|---|---|
| Bundle in `trust-manager/controllers/`, as home-ops places its issuer | Fails on a new cluster: the `Bundle` CRD arrives with the chart in the same Kustomization. home-ops avoids this only through its Helmfile bootstrap. |
| Every `<c>-configs` waits only for `<c>`, as in D2 | Closest to D2, but our configs use other components' CRDs (Istio, Gateway API, CNPG). Each would need explicit dependencies or rely on retries. Larger change. |
| Mount the ConfigMap as `optional: true` | Removes the deadlock, but the app starts without its CAs and needs a restart later. Weak for a trust setting. |
| Leave as is | Works today; the next controller that needs the bundle hits the same wall. |

**Recommendation:** add the separate Bundle Kustomization, make `component-configs` wait for it, and leave Headlamp where it is. This applies D2's per-component ordering to the one config that is a shared prerequisite.

Two existing choices already match trust-manager's advice: its [own trust namespace][tm-ns], and a [separate copy of the CA certificate][tm-rot] as the source instead of cert-manager's Secret.

## Not found / not verified

- **No precedent** for trust-manager, or for ordering a CA bundle, in either project. Section 4 is our reasoning.
- **Websites not reachable:** `fluxcd.control-plane.io` and `fluxoperator.dev` are blocked in this session. We read the guide PDF and the operator, Flux and trust-manager docs from their GitHub sources instead. The PDF is from March 2025, older than the repos.
- **d2-apps** was not read.
- **Nothing was run.** The deadlock, the proposal and the ownership switch come from reading manifests and docs, not from a cluster.
- **Not checked:** whether `validate-rendered` and the other scripts accept a plain Kustomization in `shared/resourcesets/`.
- **Renovate** is configured in home-ops and documented in cluster-template; we did not trace a cert-manager update through either.

[infra]: https://github.com/controlplaneio-fluxcd/d2-infra/tree/9be8b0f25b13c51fee33c64c092f4c94fc9e5e7b
[fleet]: https://github.com/controlplaneio-fluxcd/d2-fleet/tree/42528a7bac1e1a20fe865af2ef1ee49f9d6412b9
[ho]: https://github.com/onedr0p/home-ops/tree/4386d114117cfa30441b533b511860ed62e6c665
[ct]: https://github.com/onedr0p/cluster-template/tree/0aaeeb2e5588451bb44c4afa0e17489b31129608
[d2-readme]: https://github.com/controlplaneio-fluxcd/d2-infra/blob/9be8b0f25b13c51fee33c64c092f4c94fc9e5e7b/README.md?plain=1#L41-L56
[d2-hr]: https://github.com/controlplaneio-fluxcd/d2-infra/blob/9be8b0f25b13c51fee33c64c092f4c94fc9e5e7b/components/cert-manager/controllers/base/cert-manager.yaml#L14-L27
[d2-crds]: https://github.com/controlplaneio-fluxcd/d2-infra/blob/9be8b0f25b13c51fee33c64c092f4c94fc9e5e7b/components/cert-manager/controllers/base/cert-manager.yaml#L24-L27
[d2-issuer]: https://github.com/controlplaneio-fluxcd/d2-infra/blob/9be8b0f25b13c51fee33c64c092f4c94fc9e5e7b/components/cert-manager/configs/base/cluster-issuers.yaml#L2-L15
[d2-stg]: https://github.com/controlplaneio-fluxcd/d2-infra/blob/9be8b0f25b13c51fee33c64c092f4c94fc9e5e7b/components/cert-manager/configs/staging/kustomization.yaml#L5-L12
[d2-prod]: https://github.com/controlplaneio-fluxcd/d2-infra/blob/9be8b0f25b13c51fee33c64c092f4c94fc9e5e7b/components/cert-manager/configs/production/kustomization.yaml#L5-L12
[d2-policy]: https://github.com/controlplaneio-fluxcd/d2-infra/blob/9be8b0f25b13c51fee33c64c092f4c94fc9e5e7b/update-policies/cert-manager.yaml#L11-L20
[d2-pr]: https://github.com/controlplaneio-fluxcd/d2-infra/blob/9be8b0f25b13c51fee33c64c092f4c94fc9e5e7b/.github/workflows/image-updates.yaml
[d2-ks]: https://github.com/controlplaneio-fluxcd/d2-fleet/blob/42528a7bac1e1a20fe865af2ef1ee49f9d6412b9/tenants/infra.yaml#L84-L127
[d2-apps]: https://github.com/controlplaneio-fluxcd/d2-fleet/blob/42528a7bac1e1a20fe865af2ef1ee49f9d6412b9/tenants/apps.yaml#L9-L15
[d2-boot]: https://github.com/controlplaneio-fluxcd/d2-fleet/blob/42528a7bac1e1a20fe865af2ef1ee49f9d6412b9/README.md?plain=1#L136-L147
[d2-tags]: https://github.com/controlplaneio-fluxcd/d2-fleet/blob/42528a7bac1e1a20fe865af2ef1ee49f9d6412b9/README.md?plain=1#L83-L85
[d2-auto]: https://github.com/controlplaneio-fluxcd/d2-fleet/blob/42528a7bac1e1a20fe865af2ef1ee49f9d6412b9/clusters/update/automation.yaml#L90-L128
[d2-pdf]: https://github.com/controlplaneio-fluxcd/distribution/blob/ec3ac6a8e8eb297d62a4e1ee17422173f7b7c8f0/guides/ControlPlane_Flux_D2_Reference_Architecture_Guide.pdf
[ho-order]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/bootstrap/README.md?plain=1#L266-L283
[ho-apps]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/bootstrap/helmfile/apps.yaml#L67-L113
[ho-tpl]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/bootstrap/helmfile/templates/release.yaml.gotmpl#L1-L4
[ho-crds]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/bootstrap/helmfile/crds.yaml#L4-L36
[ho-hr]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/kubernetes/apps/cert-manager/cert-manager/app/helmrelease.yaml#L15-L17
[ho-issuer]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/kubernetes/apps/cert-manager/cert-manager/app/clusterissuer.yaml#L3-L21
[ho-kust]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/kubernetes/apps/cert-manager/cert-manager/app/kustomization.yaml#L5-L10
[ho-ks]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/kubernetes/apps/cert-manager/cert-manager/ks.yaml#L7-L20
[ho-cert]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/kubernetes/apps/network/certificates/export/certificate.yaml#L3-L17
[ho-gw]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/kubernetes/apps/network/envoy-gateway/app/envoy.yaml#L74-L75
[ho-certks]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/kubernetes/apps/network/certificates/ks.yaml#L3-L31
[ho-push]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/kubernetes/apps/network/certificates/export/pushsecret.yaml#L7-L28
[ho-import]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/kubernetes/apps/network/certificates/import/externalsecret.yaml#L7-L32
[ho-cnpg]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/bootstrap/README.md?plain=1#L352-L354
[ho-retry]: https://github.com/onedr0p/home-ops/blob/4386d114117cfa30441b533b511860ed62e6c665/kubernetes/apps/flux-system/flux-operator/instance/helmrelease.yaml#L35-L67
[ct-issuer]: https://github.com/onedr0p/cluster-template/blob/0aaeeb2e5588451bb44c4afa0e17489b31129608/template/config/kubernetes/apps/cert-manager/cert-manager/app/clusterissuer.yaml.j2#L1-L34
[ct-sample]: https://github.com/onedr0p/cluster-template/blob/0aaeeb2e5588451bb44c4afa0e17489b31129608/cluster.sample.toml#L215-L232
[ct-readme]: https://github.com/onedr0p/cluster-template/blob/0aaeeb2e5588451bb44c4afa0e17489b31129608/README.md?plain=1#L271
[ct-cf]: https://github.com/onedr0p/cluster-template/blob/0aaeeb2e5588451bb44c4afa0e17489b31129608/template/addons/cloudflare/config/kubernetes/apps/cert-manager/cloudflare-issuer/ks.yaml.j2#L6-L16
[ct-apps]: https://github.com/onedr0p/cluster-template/blob/0aaeeb2e5588451bb44c4afa0e17489b31129608/template/config/bootstrap/helmfile/apps.yaml.j2#L20-L50
[flux-dep]: https://github.com/fluxcd/kustomize-controller/blob/55319701487ac46a6056ce7bac8d91aab7bca672/docs/spec/v1/kustomizations.md?plain=1#L430-L493
[rs-cond]: https://github.com/controlplaneio-fluxcd/flux-operator/blob/469892fcb3d487f8593bcd2f99802d8993e773ab/docs/api/v1/resourceset.md?plain=1#L649-L675
[k8s-cm]: https://github.com/kubernetes/website/blob/7e299f07554187bc46c7d46b854190d8d90c74e8/content/en/docs/tasks/configure-pod-container/configure-pod-configmap.md?plain=1#L872-L878
[tm-ns]: https://github.com/cert-manager/website/blob/cf4d3cdec4df494b5f5c5c20ed2a528c87db37b9/content/docs/trust/trust-manager/installation.md?plain=1#L78-L94
[tm-rot]: https://github.com/cert-manager/website/blob/cf4d3cdec4df494b5f5c5c20ed2a528c87db37b9/content/docs/trust/trust-manager/README.md?plain=1#L488-L519
