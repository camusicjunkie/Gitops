# Wait only for what you use, and create what every namespace needs with the namespace

A component's `configs/` waits for its own `controllers/`, and for those of the components listed in its `apps/<component>/inputs.yaml`. Apps wait for `istio-system-configs` and nothing else. What every namespace needs, `harbor-ca`, `harbor-pull` and the `trusted-ca` ConfigMap, is copied in by the `namespaces` ResourceSet when it creates the namespace, before any component starts.

Before this, every `configs/` waited for every `controllers/`, and every app waited for every `configs/`. One broken component stopped everything after it on a new cluster, including components and apps that never used it. It could also deadlock: trust-manager published `trusted-ca` from a `configs/` folder, so a controller that mounted it would have held up the phase that creates it. Headlamp's HelmRelease had been moved into `configs/` to avoid exactly that.

The links between components, today `istio-system` on `cert-manager`, `headlamp` on `istio-system`, and `sso` on `istio-system` and `cnpg`, mostly exist because one uses the other's CRDs. Apps share one link because the `apps` ResourceSet itself writes AuthorizationPolicies for each of them, and `istio-system/configs` holds the gateway and the ClusterRole that lets an app write its own.

## trust-manager is gone

`trusted-ca` holds the DoD CAs and the internal CA, which are both static certificates in Git, in one file per network (`shared/resourcesets/trustedca/`). A cluster copies only its own network's. trust-manager only joined and copied them, and for that it put a controller, a webhook and a dependency on cert-manager in front of every app that needs a CA. The Flux Operator's `copyFrom` annotation already did the same job for `harbor-ca`.

Bring it back, or something like it, when a CA has to come from inside the cluster instead of Git, or when an app needs a Java keystore (JKS or PKCS#12).

## Considered options

- **Keep the global phases and give the Bundle its own Kustomization.** This was rejected because it adds a link to the chain and leaves everything else waiting for components it does not use.
- **No declared links, and let Flux retry until the CRDs exist.** This was rejected because the Flux docs recommend `dependsOn` and describe retries as recovery from failure. Failed attempts also send error events, which hide real faults.
- **One table of links in `configs.yaml`.** It needs fewer files, but the links sit away from the components they describe, and every new link edits a shared file.
- **Headlamp's HelmRelease stays in `configs/`.** This was rejected to keep HelmReleases and Flux sources in `controllers/` for every component.

The evidence is in `docs/research/deploymentordering.md`.

## Consequences

- A component whose `configs/` starts using another component's CRDs needs that component in its `inputs.yaml`. Without it, the folder fails and retries every 2 minutes until the CRDs arrive.
- Links point at `controllers/` only, and no `controllers/` folder waits for another, so the links cannot form a loop.
- On a new cluster, Headlamp can run for a few minutes before its AuthorizationPolicies exist (ADR 0003). It has no route yet, and users still have to sign in. Kyverno's policies may not be in place when the first app Pods start.
- An app that needs a component other than Istio, such as CNPG or a future External Secrets, has no way to declare it yet. Give apps the same `inputs.yaml` when the first one needs it, and do not add the component to the `apps` ResourceSet's `dependsOn`.
- Nothing in the cluster checks the PEM in `trusted-ca`. `scripts/validate-certificates` does, in CI and the pre-commit hook.
- Every network gets an identical copy of this repo, so bootstrap writes the Secrets that differ per network, the internal CA's key pair and the AD bind password, to `flux-system`. The same ResourceSet copies them to the one namespace that needs each.
- A missing source in `flux-system`, such as the file of a new network, stops the `namespaces` ResourceSet, and with it new namespaces. Bootstrap therefore refuses a workload cluster without them.
