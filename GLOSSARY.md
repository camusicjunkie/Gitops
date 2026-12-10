# Glossary

**Management cluster**: The one cluster per network that hosts the platform's shared tooling (image automation, the Devcontainer Pods). It runs no Kyverno and is upgraded in place rather than replaced by a new color.

**Mirror inventory**: The one list of every chart and image copied into Harbor from an upstream registry: where each one comes from, its path in Harbor, which versions are allowed, and whether image automation tracks it.
_Avoid_: image catalogue, mirror list

**Workload cluster**: Any cluster other than the Management cluster that runs the platform components (cert-manager, Istio, Kyverno, CNPG, Keycloak): production and staging. A local test cluster is a staging Workload cluster, not an environment of its own.
_Avoid_: app cluster, downstream cluster
