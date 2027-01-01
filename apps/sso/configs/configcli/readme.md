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
  groups.yaml         every group: flux-admins, headlamp-admins, the stigman admin group
  userfederation.yaml the three Active Directory providers and their mappers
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

## Active Directory federation

`realm/userfederation.yaml` federates the realm to Active Directory, read-only, through three
LDAP providers. Keycloak asks them in priority order:

| Provider | Accounts | Username | stigman roles |
| :--- | :--- | :--- | :--- |
| `Active Directory - Server Admins` | admin accounts, new OU | `samAccountName` | from the stigman admin group only |
| `Active Directory - Server Admins Old` | admin accounts, old OU, until all have moved | `samAccountName` | from the stigman admin group only |
| `Active Directory - Users` | regular accounts | `userPrincipalName` | `user` for everyone, more from the stigman admin group |

- **Users** are imported at their first sign-in, or by a daily sync of changed users.
  Local users in Keycloak's own database keep working, also while AD is unreachable.
- **Do not change a username attribute.** stigman matches its in-app grants by
  `preferred_username`, so a changed username loses them.
- **Do not rename a provider.** config-cli matches by name, so it would delete the old one with
  every user imported through it, and with them the hand-added group members.
- **Names come from `cn`.** The `full name` mapper splits `cn` at its last space, so a directory
  whose `cn` is `Last, First` shows swapped names. If so, remove that mapper from all three
  providers; `first name` and `last name` already read `givenName` and `sn`.

### Groups: by hand or from AD, never both

The `group` mapper matches AD groups to Keycloak groups **by name only**, and creates a
Keycloak group for each AD group it does not find. config-cli leaves those created groups
alone, because it did not make them.

- **From AD:** the stigman admin group in `realm/groups.yaml` has the name of an AD group, so
  that AD group's members get its stigman roles.
- **By hand:** `flux-admins` and `headlamp-admins` get their members in the Keycloak admin
  console. `groups.ldap.filter` leaves both names out, or anyone who can create an AD group with
  one of those names could give themselves cluster-admin.

**A new group whose members are added by hand must go into `groups.ldap.filter` in the same
change.** The three providers share one `group` mapper (a YAML anchor), so there is one filter
to edit: add another `(cn=<group>)` inside `(!(|...))`.

### Active Directory settings

Each network has its own Active Directory, so nothing about it is in Git. Set two CI/CD
variables in the network's GitLab; bootstrap writes them to the cluster, and a change needs the
bootstrap pipeline to run again on each cluster.

`TF_VAR_ad_bind_password` is the password of the bind account. config-cli reads one that starts
with `{` or `[` as YAML, and expands `$(...)` in it, so bootstrap refuses both.

`TF_VAR_active_directory` holds the rest, with every field set:

```hcl
{
  connection_url       = "ldap://dc01.example.internal:389 ldap://dc02.example.internal:389"
  bind_dn              = "CN=keycloak-bind,OU=service-accounts,DC=example,DC=internal"
  server_admins_dn     = "OU=server-admins,DC=example,DC=internal"
  server_admins_old_dn = "OU=server-admins-old,DC=example,DC=internal"
  users_dn             = "OU=users,DC=example,DC=internal"
  groups_dn            = "OU=groups,DC=example,DC=internal"
  stigman_admins_group = "stigman-admins"
}
```

| Field | Used in | What it is |
| :--- | :--- | :--- |
| `connection_url` | `realm/userfederation.yaml` | the domain controllers, as `ldap://<host>:389` separated by spaces; each host name must be in that server's certificate |
| `bind_dn` | `realm/userfederation.yaml` | DN of the bind account |
| `server_admins_dn`, `server_admins_old_dn`, `users_dn` | `realm/userfederation.yaml` | the OU that holds the accounts of each of the three providers |
| `groups_dn` | `realm/userfederation.yaml` | the OU that holds the AD groups |
| `stigman_admins_group` | `realm/groups.yaml` | `cn` of the AD group for stigman admins |

In HCL a backslash in a DN is written twice (`\\,`).

Keycloak checks the domain controllers' certificates against the shared `trusted-ca` bundle
(README, "Trusted CA Bundle"), so there is no CA to set here. Check that the CA that issued them
is in the bundle:

```bash
openssl s_client -connect <dc>:389 -starttls ldap -showcerts
```

The cluster must also reach the domain controllers on TCP 389. No NetworkPolicy here limits
what Keycloak connects to, so only firewalls outside the cluster matter.

## Image

`cronjob.yaml` pins `keycloak-config-cli` at a tag built for the running Keycloak major
version (`<cli>-<keycloak>`, such as `6.6.0-26.8.1`). Image automation tracks it as
`keycloak-config-cli` in the Mirror inventory (`bootstrap/mirror/platform.yaml`); bump it
deliberately alongside Keycloak upgrades.
