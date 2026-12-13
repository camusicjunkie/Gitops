# The Mirror inventory drives image automation

`bootstrap/mirror/platform.yaml`, the Mirror inventory, is the only place a chart or image copied from an upstream registry is declared. Images built for this platform and pushed to Harbor, such as k8scontainer's Standard Image, are not in it and keep their own image automation. An entry that image automation tracks carries `gitops: {policy: <name>}`. A script, `scripts/generate-imageautomation`, turns those entries into one ResourceSet, `clusters/management/resourcesets/imageautomation.yaml`, that creates each ImageRepository and ImagePolicy. The 13 hand-written folders under `clusters/management/imageautomation/` go away. Each ImagePolicy copies its entry's selector: a regex selector becomes `filterTags` with the same pattern and extract, and a semver selector becomes the policy's semver range. The selector is the only place a version range is written.

Before this, each tracked image's Harbor path was written three or four times: in the inventory, in the ImageRepository, and in each update marker. Its version range lived in the mirror selector, while 12 of the 13 ImagePolicies said `range: "*"`. That only worked while Harbor held nothing but allowed tags. `flux mirror` never deletes at the destination, so after a version line moves the old tags stay in Harbor, and `"*"` can pick one of them. That is why the Keycloak policy carried its own copy of the range, and why moving the Keycloak minor line touched four files (Gitops#26).

## Considered options

- **A separate list of automated images next to `platform.yaml`.** This was rejected because it brings back a second list to keep in step.
- **Hand-written ResourceSet inputs, cross-checked by CI.** This was rejected because the check would catch the drift, but every change would still be written twice.
- **Keep the folders and add only a check.** This was rejected because it leaves about 40 near-identical files and the `"*"` range problem.

## Consequences

- `flux mirror` ignores unknown fields today, so it does not mind `gitops:`. The plugin is in preview. If it turns strict, `mirror.sh` strips the key before syncing, and that change stays inside the mirror code.
- An entry that is neither automated nor written literally in a manifest carries `gitops: {pulledBy: <chart path>}`, naming the inventory entry of the chart that pulls it. `scripts/validate-inventory` fails CI on:
  - an update marker that names an undeclared policy,
  - an automated entry with no marker,
  - an entry nobody references,
  - a stale generated file.
- A pinned entry (`=0.46.0`) gets a policy pinned to the same version, so image automation moves Git only after the pin in the inventory moves.
- The existing ImagePolicy names stay, so the update markers in `apps/` do not change.
- The Keycloak operator pin and `apps/sso/controllers/update.sh` still move with the Keycloak line by hand. Those are two places, down from four.
- Added later (Gitops#74): `bootstrap/mirror/bootstrap.yaml`, a second list of upstream artifacts for the bootstrap and CI, was folded into `platform.yaml`, so the Mirror inventory really is one list. Those entries are pulled from outside this repo's manifests (OpenTofu, CI, Harbor's scanner), so they carry `gitops: {usedBy: <text>}`, which names the user and is not checked further. `mirror.sh`'s scopes are now `distro`, `inventory` and `all`. `scripts/inventory.py` holds every inventory rule: the generator refuses an entry with more than one `gitops:` key, `mirror.sh` asks `scripts/dhi-destinations` which entries to verify instead of parsing the file, and `validate-inventory` also fails on an update marker outside every ImageUpdateAutomation's `update.path`.
