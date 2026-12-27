# keycloak-config-cli: declarative `midworld` realm config

[keycloak-config-cli](https://github.com/adorsys/keycloak-config-cli) reconciles the
`midworld` realm's *config* from Git through the Keycloak admin API. It replaced the
create-only `KeycloakRealmImport`, which cannot add clients to a realm that already exists.

## Files

```
cronjob.yaml          CronJob that runs config-cli every 5 min (and ad hoc)
kustomization.yaml    builds the realm ConfigMap from realm/*
realm/
  realm.yaml          the realm itself (name, enabled)
  clientscopes.yaml   stig-manager:* scopes and the groups scope with its group-membership mapper
  clients.yaml        every app client: stigman, flux-web, headlamp
  roles.yaml          realm and client roles
  scopemappings.yaml  scope mappings, including stigman's stig-manager:* scopes
  groups.yaml         every group: flux-admins, headlamp-admins
secrets/              SOPS-encrypted Secrets the CronJob reads
  admin.yaml          keycloak-config-cli-admin: admin API credentials
  fluxweb.yaml        flux-web-client-secret
  headlamp.yaml       headlamp-client-secret
```

`kustomization.yaml` mounts the realm files into the pod as one ConfigMap,
`midworld-realm-config`, under keys with numeric prefixes (`10realm.yaml`,
`12clientscopes.yaml`, ...). config-cli imports `/config/*.yaml` in that order, so the realm
exists before anything is added to it. A new realm file needs a key in that list.

## Mental model

**You edit a file in Git; config-cli makes Keycloak match it.** It adds and updates what
the files describe and does not wipe the realm. With `IMPORT_REMOTESTATE_ENABLED=true` it
purges **only resources config-cli manages**, so users, group memberships and passwords
(data) are left alone because they are not in the files. Config in Git; data stays live.

**One file per resource type.** config-cli treats each file's list of a type (`clients:`,
`groups:`, ...) as the complete desired set for that type. A second file declaring
`clients:` would delete the first file's clients on its import, and the two would
flip-flop on every run. Every client goes in `realm/clients.yaml` and every group in
`realm/groups.yaml` (see the headers of those files and
[partial imports](https://adorsys.github.io/keycloak-config-cli/config/partial-imports/)).

## Adding or changing realm config

1. **Reference other objects by name**, never by UUID, and keep sub-objects (such as
   protocol mappers) nested inside their parent.
2. **Anything you can't confidently hand-write** (a fiddly mapper, an IdP, an auth flow):
   build it in the Keycloak admin UI, partial-export the realm (Realm Settings → Action →
   Partial export), lift just the new piece into the right file, and strip every `id`,
   `clientScopeId` and `containerId`. Stale UUIDs from an export are the most common cause
   of a broken import.
3. Commit. The ConfigMap's hash suffix changes the CronJob's template, and the next run,
   within 5 minutes, imports the change. A failed import does not show in Flux status:
   check the CronJob's last three failed Jobs (`kubectl -n sso get jobs`) and their logs.
   There is no run-once Job, because a Failed Job would keep `sso-configs` not Ready until
   someone deleted it (#94).

On a new cluster the first run makes the `midworld` realm. stigman's API Pod waits for it
in an init container (`apps/stigman/app/helmrelease.yaml`) instead of crash-looping.

To run it by hand:

```bash
kubectl create job -n sso --from=cronjob/keycloak-config-cli kcc-manual
```

## Client secrets

Confidential clients take their secret from an environment variable
(`IMPORT_VARSUBSTITUTION_ENABLED=true`), never from plaintext in `realm/clients.yaml`. Each
secret is stored twice, and both copies must hold the same value. Rotate them together:

| Client | Set from (`sso` namespace) | Read by the app from |
| :--- | :--- | :--- |
| `flux-web` | `secrets/fluxweb.yaml` (`flux-web-client-secret`) as `$(FLUX_WEB_CLIENT_SECRET)` | `shared/resourcesets/secret.yaml` (`flux-web-client`, `flux-system`) |
| `headlamp` | `secrets/headlamp.yaml` (`headlamp-client-secret`) as `$(HEADLAMP_CLIENT_SECRET)` | `apps/headlamp/controllers/secret.yaml` (`headlamp-oidc`, `headlamp`) |

## Image

`cronjob.yaml` pins `keycloak-config-cli` at a tag built for the running Keycloak major
version (`<cli>-<keycloak>`, such as `6.6.0-26.8.1`). Image automation tracks it as
`keycloak-config-cli` in the Mirror inventory (`bootstrap/mirror/platform.yaml`); bump it
deliberately alongside Keycloak upgrades.
