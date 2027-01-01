# Flux keeps workloads when the ResourceSets that own them drop them

The `apps`, `component-controllers` and `component-configs` ResourceSets make one Flux Kustomization per input from the `apps` and `components` ResourceSetInputProviders, and the `namespaces` ResourceSet makes each app's Namespace and Secret copies from `apps`. A ResourceSet garbage-collects what it made for an input once the input is gone. A provider that is recreated (a restore, a Flux reinstall, a rename) exports nothing until its first reconcile, and in that window the `apps` ResourceSet deleted every app Kustomization, which pruned the workloads and PVCs (Gitops#86). A dropped component Kustomization is worse: it prunes the component's CRDs, which deletes every custom resource of those kinds in the cluster, such as the `keycloak-db` CNPG Cluster.

Two guards, both checked by `scripts/validate-resourcesets`:

- **Wait for the first export.** Every ResourceSet that reads a provider depends on it with `ready: true` and `readyExpr: has(status.lastExportedRevision)`. The provider sets that field only after it exports, and an empty export sets it too (the digest of `[]`), so removing the last app still works. `ready: true` alone is not enough: the provider is Ready without exporting while reconciliation is disabled or before its schedule first opens.
- **Orphan on delete.** Every Kustomization those ResourceSets make sets `deletionPolicy: Orphan`, so deleting it, on purpose or not, leaves its objects in place. Pruning a file inside the folder still deletes its objects.

This covers losing a whole folder. Keeping a stateful object that leaves Git inside a folder is `prune: disabled` on that object (Gitops#91), and a `Retain` reclaim policy is not part of either decision.

## Consequences

- Retiring an app or a component is a manual step after the folder is removed: delete the namespace, and for a component also its CRDs and other cluster-scoped objects. README "Retire an app" and "Retire a component" list the steps.
- When an app is dropped, the ResourceSets still delete its `allow-nothing` and `allow-same-namespace` AuthorizationPolicies, opening the namespace to the mesh, and its `harbor-ca`, `harbor-pull` and `trusted-ca` copies, so a pod that restarts can't pull its image. These can't move to the `namespaces` ResourceSet, which runs before Istio's CRDs exist. The README says to delete a retired app's namespace promptly.
- Renaming `apps/<app>/` orphans the old app's workloads in the old namespace and starts the new one empty.
- A provider that never exports blocks its ResourceSets with `DependencyNotReady`, instead of letting them delete.
