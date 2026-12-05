# Ambient namespaces deny inbound mesh traffic by default; the callee names its callers

Every namespace in the Istio ambient mesh (every app namespace, plus the `sso` and `headlamp` components) has two AuthorizationPolicies: `allow-nothing`, which makes ztunnel refuse every inbound connection, and `allow-same-namespace`, which lets back in any caller whose identity is in that namespace. A caller from another namespace gets in only through an ALLOW policy in the namespace it calls, kept beside the workload it admits (`apps/sso/configs/authorizationpolicy.yaml`, `apps/headlamp/configs/authorizationpolicy.yaml`, `apps/stigman/app/authorizationpolicy.yaml`). That policy names the caller's ServiceAccount principal, `cluster.local/ns/<ns>/sa/<sa>`, and the port. Gitops#38 asked for this. Before it, any pod in the cluster could open a connection to Keycloak, its database, or any app.

`apps.yaml` generates the two defaults for every app, so a new app folder is closed until it says otherwise. The `sso` and `headlamp` components carry them in their own `configs/` folders. The namespaces ResourceSet would be the natural place, but it runs before Istio's CRDs are installed. Callee-owned allows put the decision with the service being exposed, and a reviewer sees all of a service's callers in one file. Caller-owned or central allow lists would split that view across the repo.

The policies are L4 only: ztunnel checks the caller's identity and the destination port, not HTTP paths or methods. L7 rules would need a waypoint proxy per namespace, and nothing needs them yet. PeerAuthentication stays PERMISSIVE (`MTLS_MODE`), so callers outside the mesh can still connect where a policy allows any caller. No Kyverno policy checks for the defaults: the ResourceSets create them, and an app folder that deletes them gets them back on the next reconcile.

## Consequences

- Callers outside the mesh have no identity, so a policy can admit them only by port. The CNPG operator, which polls each `keycloak-db` instance's status port (8000), is admitted that way. Postgres itself (5432) stays closed to other namespaces.
- `admin` gains AuthorizationPolicies through an aggregated ClusterRole (`apps/istio-system/configs/clusterrole.yaml`), so an app ServiceAccount (ADR 0002) can write its own allows. It can also write an allow that opens its namespace; review of app folders is the control.
- A new cross-namespace call fails with ztunnel's `connection closed due to policy rejection` in the ztunnel logs until the callee adds an allow.
- A Prometheus outside the mesh scraping Keycloak's management port (9000) or any app's metrics port is refused. A cluster that runs one needs a port allow (or a principal allow, if Prometheus joins the mesh) for each scraped port.
- Kubelet probes are not affected: Istio ambient exempts them.
