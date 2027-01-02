# Secrets and settings for a connected and a disconnected network

Date: 2027-01-01, post-quantum steps added 2027-01-02. This compares ways to run one Flux repo on two networks, where the repo is carried one way from the connected network to the disconnected one, and SOPS with GitLab CI/CD variables as the place for secrets. "Inference" marks our reasoning, not something a source says. Nothing here is a compliance decision, and the two-repo layout has not been run on a cluster.

## Short answer

- **One shared repo, identical on both networks, with no secrets in it.** On the disconnected side it is read-only.
- **One small repo per network, only on that network's GitLab.** It holds that network's SOPS secrets, its Active Directory settings and its trusted CAs. Each network has its own age key and its own passwords.
- **GitLab variables only for what a cluster needs before Flux can decrypt Git.**
- **OpenBao with the External Secrets Operator (ESO) is a later option** for the values that need read auditing or rotation.

Flux documents each building block, including [a separate secrets repo with its own GitRepository and Kustomization][sops-guide]. We found no official page on two networks with one-way transfer, so combining them this way is inference.

## Where each value belongs

If a cluster needs a value before Flux can decrypt Git, it is a bootstrap variable. If it differs per network, it goes in that network's repo, encrypted when secret. Everything else is shared. (Inference: no source gives a full list of Flux bootstrap secrets.)

| Value | Home | Later, with OpenBao |
| :--- | :--- | :--- |
| Internal CA key pair | Network repo, SOPS | Move first |
| AD bind password | Network repo, SOPS | Move early |
| App database, admin and OIDC client credentials | Network repo, SOPS | Good candidates |
| GitLab notification and webhook tokens | Network repo, SOPS | Can stay in SOPS |
| AD settings and group names | Network repo, plain ConfigMap | Stay in Git |
| Trusted CA certificates | Network repo, plain ConfigMap with the same name on each network | Stay in Git |
| Git deploy token, Harbor robot account, Harbor CA | GitLab variable | Stay |
| age private key | GitLab variable, a different key per network, with an offline backup there | Needed until no SOPS file is left |
| Domain, Harbor host, storage class | GitLab variable, then `flux-runtime-info` | Stay |
| Git URLs | Built from [GitLab's built-in variables][predefined] in `.gitlab-ci.yml`, then `flux-runtime-info` | Stay |
| Manifests, versions, names of the required values | Shared repo | Stay |

## SOPS or GitLab variables

Flux decrypts SOPS files itself, with no extra controller, and age needs no service to reach ([Flux][secrets-mgmt]). GitLab says variables suit data that "can be exposed without risk of exploitation", and that sensitive data belongs in a secrets manager. Without one, its fallback is to mask, hide and protect the variable ([GitLab][pipeline-security]).

| Question | SOPS in Git | GitLab variables | Better |
| :--- | :--- | :--- | :--- |
| Kept in step with the cluster? | Yes, [each reconcile overrides drift][kustomization] | No, [the bootstrap Job reruns only when an input changes][bootstrap-module] | SOPS |
| Review, history, rollback | Merge requests and diffs; names readable, values not | None documented; [change events need Premium or Ultimate][audit-events] | SOPS |
| Changing a value | One merge per network | One edit, then a pipeline per cluster | SOPS |
| Rebuild after losing GitLab | Any clone plus the age key | [The database plus the secrets file][gitlab-backup] | SOPS |
| Exposure in pipelines | Only the age key | [Anyone whose pipeline change runs can extract them][variable-security] | SOPS |
| Format | Normal Secret manifests | [Masking needs one line, no spaces, 8 characters or more][masking] | SOPS |
| Usable before Flux starts | No, something must deliver the key | Yes | GitLab |
| What a leaked key exposes | [Every old version in Git history][secrets-mgmt] | No ciphertext in Git | GitLab |
| Who read the value? | Not recorded | [API reads only, through audit streaming][audit-events] | Neither |
| Automatic rotation | No | None documented | Neither |

### Using SOPS well

- **Never mix networks' files in one Kustomization.** One file without a matching key fails all of it (tested).
- **Changing recipients does not protect old versions.** `sops updatekeys` keeps the data key and `sops rotate` replaces it, but a removed key still opens earlier commits (tested). SOPS says to [change the secrets themselves][sops-keys] after removing a compromised key.
- **Prefer post-quantum age keys** (`age1pq1...`, age 1.3.0 or later). age says files recorded under an [`age1...` key][age-readme] should be assumed readable in the future. SOPS 3.13.3 and kustomize-controller 1.10.3 handled the new type (tested).
- **Keep the key and the ciphertext under separate accounts**, as [Flux advises][co-locate].
- **Do not describe age as FIPS-validated.** We found no validation for it. Ask whoever approves cryptography on the network.

### Moving to post-quantum keys

On 2027-01-02 every SOPS file in this repo is encrypted to one `age1...` (X25519) key, and the GitHub repo is public. The private key is not in it, but a large enough quantum computer could compute it from the public key in `.sops.yaml`. None exists today. The values in GitHub are for testing, so old copies of them do not matter. Real values are the concern, and [re-encrypting does not protect copies already taken][pq-warning].

**A new network repo** starts with an `age1pq1...` key created on that network and new values. It never holds an `age1...` key or a value from the GitHub repo, so nothing needs migrating.

**An existing repo** moves in this order, from [DevOps Daily's tested runbook][pq-runbook]:

1. Have SOPS 3.12.1 or later everywhere that reads the files. Flux 2.10 embeds 3.13.3.
2. Create a key with `age-keygen -o pq.txt` (age 1.4.0 or later; 1.3 needs `-pq`).
3. Add its `age1pq1...` recipient to `.sops.yaml` beside the old one, and run `sops updatekeys` on every file.
4. Give Flux the new private key, and check that everything still decrypts.
5. Remove the old recipient, and run `sops updatekeys` again.
6. Run `sops rotate -i` on every file. Until then, old commits still hold the current data key, encrypted to the old recipient.
7. Replace every real value that must stay secret for years. The internal CA key comes first: it is valid for 10 years.

Keep the old private key offline until everything reads the new one, so that `git revert` is a working rollback. SOPS gives no warning about `age1...` keys and accepts both types on one file, which is then only as strong as the older key.

In step 4, do not put both keys on two lines of `TF_VAR_sops_age_key`, since [GitLab cannot mask a value with more than one line][masking].

## Layouts

Everything in a repo that is carried one way was written on the connected network. That decides the layout.

| Layout | For | Against | Verdict |
| :--- | :--- | :--- | :--- |
| Identical repo, values in GitLab variables | Simplest transfer | No history, review or drift correction for the values | Interim |
| Folder per network in one repo | Closest to [ControlPlane's example][d2-fleet]; one CI checks both | The disconnected network's settings and ciphertext are written and stored on the connected one | Only for differences that are not sensitive |
| **Shared repo plus a repo per network** | Values have full history on their own network; local changes have a place | One more repo, and the two must agree on names | **Recommended** |
| Fork on the disconnected side | Anything can change locally | Every import is a merge, and the sides drift apart | Avoid |

Big Bang, which also uses Flux and SOPS, is the closest precedent. It keeps customer values in a [separate environment repo][bigbang-first] and leaves the product repo unedited. Platform One's template asks for [a dedicated repo per impact level][p1-template], hosted at that level, even when the repos use encryption.

### How Flux reads both repos

A sketch, not run on a cluster. Bootstrap adds `NETWORK_REPO_URL` to `flux-runtime-info`.

```yaml
apiVersion: source.toolkit.fluxcd.io/v1
kind: GitRepository
metadata:
  name: network-config
  namespace: flux-system
spec:
  interval: 5m
  url: ${NETWORK_REPO_URL}
  ref:
    branch: main
  secretRef:
    name: flux-system           # if one group deploy token covers both repos
---
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: network-config
  namespace: flux-system
spec:
  interval: 10m
  retryInterval: 2m
  prune: true
  wait: true
  sourceRef:
    kind: GitRepository
    name: network-config
  path: ./workload
  decryption:
    provider: sops
    secretRef:
      name: sops-age            # the same name, a different key on each network
```

`NETWORK_REPO_URL` is the network repo's HTTPS clone address, with no credentials in it. `.gitlab-ci.yml` can build it from [GitLab's built-in variables][predefined], as it already does for the shared repo:

```yaml
TF_VAR_git_repo_url: ${CI_PROJECT_URL}.git       # today
TF_VAR_network_repo_url: ${CI_SERVER_URL}/${CI_PROJECT_NAMESPACE}/network-config.git
```

GitLab fills in the server and the group, so the line is the same on both networks and no address is committed. It needs:

- **The same place on each network:** a repo named `network-config` in the same group as this one. Where that does not fit, a `TF_VAR_network_repo_url` project or group variable [overrides the line][precedence].
- **A group deploy token** with `read_repository`, which [covers every project in the group][deploy-tokens]. With a project token, the network repo needs a token and Secret of its own.

Building it from `NETWORK_DOMAIN` is weaker: it assumes GitLab's host name is under that domain, and the group would still have to be written down.

The Kustomization writes the Secrets, a `network-settings` ConfigMap and `trusted-ca` into `flux-system`. The `namespaces` ResourceSet waits for it and copies to each namespace what it needs. App inputs such as `stigman` need a `secrets` list for that first; only components have one.

### Running it

- **Move images and charts before Git**, so Flux never points at something Harbor lacks. Big Bang says the same, and never to point a disconnected production cluster at [a moving branch][bigbang-airgap].
- **Run the shared repo's image automation on the connected side only.** Its updates arrive with the next transfer. Merging them on the other side would make the branches diverge. (Inference)
- **List the required names in the shared repo** and check them in each network repo's CI, so a new one is found before the transfer. (Inference)

## OpenBao later

OpenBao with ESO adds read auditing, central revocation and rotation without a commit. It also adds a stateful service per network, with unseal keys, backups and upgrades; if its seal key is lost, [the data cannot be recovered, even from backups][openbao-seal]. Search results, not pages we could open, say VCF offers it as a Supervisor service with an ESO add-on. Before relying on that, ask Broadcom how unseal keys are held and how backup works.

Moving is cheap if apps refer only to Secret names: each SOPS file is replaced by an `ExternalSecret` of the same name. Never let both manage one Secret.

## Tested and not tested

- **Tested outside a cluster**, with SOPS 3.13.3 and kustomize-controller 1.10.3's own decryption code: a key per folder, a file without a matching key, post-quantum keys, and removing a key. Without a `decryption` block there is no error, and the ciphertext becomes the value.
- **Not tested:** moving a running cluster from an `age1...` key to an `age1pq1...` one, the second GitRepository, its URL from the built-in variables and its ordering, copying every Secret from it, `copyFrom` with a missing source, moving live Secrets without pruning them, the transfer itself, and OpenBao or ESO.

[sops-guide]: https://fluxcd.io/flux/guides/mozilla-sops/
[secrets-mgmt]: https://fluxcd.io/flux/security/secrets-management/
[co-locate]: https://fluxcd.io/flux/security/secrets-management/#dont-co-locate-ciphertext-with-encryption-keys
[kustomization]: https://fluxcd.io/flux/components/kustomize/kustomizations/
[bootstrap-module]: https://github.com/controlplaneio-fluxcd/terraform-kubernetes-flux-operator-bootstrap/blob/main/README.md
[d2-fleet]: https://github.com/controlplaneio-fluxcd/d2-fleet/tree/main/clusters
[pipeline-security]: https://docs.gitlab.com/ci/pipeline_security/
[audit-events]: https://docs.gitlab.com/user/compliance/audit_event_types/
[gitlab-backup]: https://docs.gitlab.com/administration/backup_restore/troubleshooting_backup_gitlab/#when-the-secrets-file-is-lost
[variable-security]: https://docs.gitlab.com/ci/variables/#cicd-variable-security
[predefined]: https://docs.gitlab.com/ci/variables/predefined_variables/
[precedence]: https://docs.gitlab.com/ci/variables/#cicd-variable-precedence
[deploy-tokens]: https://docs.gitlab.com/user/project/deploy_tokens/
[masking]: https://docs.gitlab.com/ci/variables/#mask-a-cicd-variable
[sops-keys]: https://getsops.io/docs/usage/key-management/
[pq-warning]: https://age-encryption.org/pq-warning
[pq-runbook]: https://devops-daily.com/posts/age-1-4-post-quantum-sops-secrets
[age-readme]: https://github.com/FiloSottile/age/blob/v1.4.0/README.md
[bigbang-first]: https://github.com/DoD-Platform-One/bigbang/blob/master/docs/getting-started/first-deployment.md
[bigbang-airgap]: https://github.com/DoD-Platform-One/bigbang/blob/master/docs/installation/environments/airgap.md
[p1-template]: https://raw.githubusercontent.com/DoD-Platform-One/template/main/README.md
[openbao-seal]: https://github.com/openbao/openbao/blob/main/website/content/docs/concepts/seal.mdx
