# Apps run as namespace-limited ServiceAccounts; Flux multi-tenancy lockdown waits for the first external team

Every app folder (`apps/<app>/app`) is applied by Flux as a ServiceAccount that is `admin` in the app's namespace and nothing else. The app Kustomization in `flux-system` sets `serviceAccountName: app-<app>`, and an `apps.yaml` patch sets `serviceAccountName` on every HelmRelease and Kustomization the folder renders, so an app cannot opt out by leaving it blank. Kubernetes RBAC then refuses any cluster-scoped object an app folder or its chart tries to create. Anything that needs cluster-scoped objects (metrics-server, headlamp's `cluster-admin` ClusterRoleBinding, any chart that installs CRDs) is a component, not an app.

Gitops#22 first proposed a Kyverno policy instead: label every app object and deny cluster-scoped kinds outside an allowlist. We rejected it. It depends on the label reaching every object, and a Flux object nested in an app folder would not carry it; its first allowlist entry would have been headlamp's `cluster-admin` binding. Both ControlPlane reference architectures, D1 (`controlplaneio-fluxcd/d1-fleet`) and D2 (`controlplaneio-fluxcd/d2-fleet`), restrict app tenants with impersonation and no Kyverno.

We stop short of their full model. D1 and D2 also turn on Flux's multi-tenancy lockdown (`FluxInstance` `cluster.multitenant: true` with `tenantDefaultServiceAccount`), so a Flux object with a blank `serviceAccountName` runs as a namespace's default account instead of the controller's cluster-admin identity, and cross-namespace references are refused. Without it, a deliberately crafted Flux object in an app folder can still run as cluster-admin. Today only the platform team merges into app folders, so the lockdown waits for the first external team (Gitops#43). Because apps already run as limited ServiceAccounts, turning it on then needs no change to any app.

## Where we differ from D1 and D2

The app Kustomization stays in `flux-system`; D1 and D2 put each tenant's Kustomization in the tenant namespace. Flux reads `decryption.secretRef` only from the Kustomization's own namespace, and one age key (`flux-system/sops-age`) decrypts every encrypted file in this repo on every cluster. Moving the Kustomization would mean copying that key into each app namespace, where the namespace's admins can read it. kustomize-controller reads the key with its own identity, not the impersonated one, so the app ServiceAccount never needs access to `sops-age`.

## Consequences

- `apps.yaml` creates, per app, ServiceAccount `app-<app>` in `flux-system` and a ServiceAccount in the app namespace, each bound to `admin` in the app namespace only.
- `admin` does not cover Gateway API routes, so a platform ClusterRole aggregates HTTPRoute (and any other kind apps need that `admin` lacks) into it.
- A chart that installs CRDs, or any app that needs a cluster-scoped object, is moved to a component.
- Onboarding the first external team means the lockdown, a `flux` ServiceAccount per component namespace bound to `cluster-admin`, per-team SOPS keys (which then let a team's Kustomization move into its own namespace), and removing cross-namespace references such as the devcontainer ResourceSet's on the management cluster.
