# Harbor Artifact Mirroring (`flux mirror`)

This directory contains the `mirror.plugin.fluxcd.io/v1beta1` configurations and helper script used to mirror the Flux distribution and the Mirror inventory (every other upstream chart and image, for `apps/`, the bootstrap, and CI) into your internal Harbor instance.

---

## Files in This Directory

| File | Purpose |
| :--- | :--- |
| [`hosts.yaml`](hosts.yaml) | Registry credentials template for `flux mirror login` (rendered via `envsubst`) |
| [`platform.yaml`](platform.yaml) | The Mirror inventory (`docs/adr/0004`): every chart and image not covered by `flux operator distro mirror`, for `apps/`, the bootstrap (`flux-operator-bootstrap`), and CI (`gitlab-runner`, `gitlab-opentofu`, Trivy DBs) |
| [`mirror.sh`](mirror.sh) | Wrapper script that authenticates and runs `flux operator distro mirror` + `flux mirror sync`, then verifies the dhi.io signatures in Harbor |
| [`dhi.pub`](dhi.pub) | Docker's public key for dhi.io signatures ([source](https://registry.scout.docker.com/keyring/dhi/latest.pub)) |

---

## Prerequisites

1. **`flux` CLI** with the `flux-operator` / `mirror` plugin installed.
2. **`envsubst`** (from `gettext`), **`curl`** and **`jq`**.
3. **`python3`** with **PyYAML**: [`scripts/dhi-destinations`](../../scripts/dhi-destinations) lists the dhi.io entries to verify.
4. **`cosign`** v2 (verifies the dhi.io signatures).
5. **Environment variables** (provided automatically in GitLab CI when the Harbor integration is enabled, or exported manually on a jump host):
   * `HARBOR_HOST` (e.g. `harbor.example.local`)
   * `HARBOR_PROJECT` (e.g. `platform`, `bootstrap/vks`'s default)
   * `HARBOR_USERNAME` / `HARBOR_PASSWORD` (robot or user with push access to `${HARBOR_PROJECT}`)
   * Upstream pull credentials referenced in `hosts.yaml` (if pulling from authenticated registries): `DHI_USER` / `DHI_TOKEN`

---

## Usage

Run [`mirror.sh`](mirror.sh) with the desired scope (`distro`, `inventory`, or `all`):

```bash
# Mirror everything (Flux distribution + Mirror inventory)
./mirror.sh all

# Mirror only the Flux distribution
./mirror.sh distro

# Mirror only the Mirror inventory's charts and images
./mirror.sh inventory
```

`flux operator distro mirror` brings every Flux image and chart: the controllers, the `flux-operator` image and chart, and the `flux-instance` chart. To pin the Flux distribution stream (defaults to `2.10.x`) or the Flux Operator release (defaults to the version in `bootstrap/fluxoperatorversion`, which `bootstrap/vks` also reads as `flux_operator_version`'s default; bump the release in that file):

```bash
FLUX_VERSION=2.10.x FLUX_OPERATOR_VERSION=0.64.0 ./mirror.sh distro
```

### Signature Verification

After each `flux mirror sync`, `mirror.sh` runs `cosign verify` against `dhi.pub` on every tag of every `dhi.io` source in the Mirror inventory (charts and images), in Harbor. If any tag fails, the script exits non-zero and names the tags that failed.

Verification happens here and not in the clusters because `flux mirror` copies DHI signatures as OCI 1.1 referrers, while a Flux `OCIRepository`'s `spec.verify` only finds legacy `sha256-<digest>.sig` tags (camusicjunkie/Gitops#37). DHI chart signatures have no Rekor entry, so the script passes `--insecure-ignore-tlog` and trusts the key alone. If Docker rotates the key, replace `dhi.pub`.

Non-dhi.io sources (headlamp, metrics-server, stigman, the Flux distribution) are not verified.

### Air-Gapped Transfer Workflow

1. Run `./mirror.sh all` on the connected side to populate your source Harbor project (`${HARBOR_HOST}/${HARBOR_PROJECT}`).
2. Use an OCI delta-transfer tool (e.g., `skopeo` / OCI layout export) to move delta blobs across the air gap into your isolated Harbor instance.
3. Inside the air-gapped clusters, Flux `OCIRepository` resources, HelmRelease image values, and raw manifests name their artifacts at the destinations in the Mirror inventory, under `${HARBOR_HOST}/${HARBOR_PROJECT}/...`. Kyverno's `require-harbor-images` policy reports (or, with `Deny`, blocks) any Pod image outside that prefix.
