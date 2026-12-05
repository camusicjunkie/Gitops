#!/usr/bin/env bash
# Authenticate and mirror Flux distribution + bootstrap + platform artifacts into Harbor.
# Uses HARBOR_HOST, HARBOR_PROJECT, HARBOR_USERNAME, and HARBOR_PASSWORD
# (automatically populated by GitLab's Harbor integration).

# Strict mode: exit on error (-e), error on unset variables (-u), fail on pipeline errors (pipefail).
set -euo pipefail

# Absolute path to bootstrap/mirror/ so we can locate hosts.yaml, bootstrap.yaml, and platform.yaml from anywhere.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# First argument chooses what to mirror; defaults to "all" if no argument is passed.
SCOPE="${1:-all}"

# Flux version stream to mirror; uses existing FLUX_VERSION env var or defaults to "2.10.x".
FLUX_VERSION="${FLUX_VERSION:-2.10.x}"

# Flux Operator release whose manifests pick the images to mirror. It is the
# operator image and chart version too, so keep it equal to bootstrap/vks's
# flux_operator_version.
FLUX_OPERATOR_VERSION="${FLUX_OPERATOR_VERSION:-0.64.0}"

# Verify all four Harbor environment variables are set and non-empty before doing any work.
# The ":?" syntax prints the message and aborts if a variable is missing.
: "${HARBOR_HOST:?HARBOR_HOST must be set}"
: "${HARBOR_PROJECT:?HARBOR_PROJECT must be set}"
: "${HARBOR_USERNAME:?HARBOR_USERNAME must be set}"
: "${HARBOR_PASSWORD:?HARBOR_PASSWORD must be set}"

# Docker's public key for dhi.io signatures (https://registry.scout.docker.com/keyring/dhi/latest.pub).
DHI_KEY="${DIR}/dhi.pub"

# Create a temporary file to hold the rendered hosts.yaml (which contains credentials).
TMP_HOSTS="$(mktemp)"

# A private Docker config for cosign's Harbor login, so the job leaves ~/.docker untouched.
export DOCKER_CONFIG="$(mktemp -d)"

# Ensure the temporary files are always deleted when the script exits (even if an error occurs).
trap 'rm -rf "${TMP_HOSTS}" "${DOCKER_CONFIG}"' EXIT

# Substitute ${VAR} placeholders in hosts.yaml with real environment variable values, then log in.
envsubst < "${DIR}/hosts.yaml" > "${TMP_HOSTS}"
flux mirror login -f "${TMP_HOSTS}"
printf '%s' "${HARBOR_PASSWORD}" | cosign login "${HARBOR_HOST}" -u "${HARBOR_USERNAME}" --password-stdin

# Verify every tag of every dhi.io artifact in a rendered mirror config against
# DHI_KEY, in Harbor after the sync. Flux's OCIRepository verify only finds
# legacy .sig tags, and `flux mirror` copies DHI signatures as OCI 1.1
# referrers, so this is where dhi.io charts and images get verified (#37).
# DHI chart signatures have no Rekor entry, hence --insecure-ignore-tlog: the
# key is the trust anchor.
verify_dhi() {
  local rendered="$1" dest tags tag out failed=0
  # The destination line that follows each dhi.io source.
  for dest in $(awk '{sub(/\r$/, "")}
                     /^[[:space:]]*- source: dhi\.io\//{dhi=1; next}
                     dhi && /^[[:space:]]*destination:/{gsub(/"/, "", $2); print $2; dhi=0}' "${rendered}"); do
    # Skip the sha256-<digest> tags that hold referrers on registries without the referrers API.
    if ! tags="$(curl -fsS -K - "https://${HARBOR_HOST}/v2/${dest#"${HARBOR_HOST}/"}/tags/list" \
                   <<< "user = \"${HARBOR_USERNAME}:${HARBOR_PASSWORD}\"" \
                   | jq -er '.tags[] | select(startswith("sha256-") | not)')"; then
      echo "Could not list tags: ${dest}" >&2
      failed=1
      continue
    fi
    for tag in ${tags}; do
      # Print cosign's output only when a tag fails.
      if ! out="$(cosign verify --key "${DHI_KEY}" --experimental-oci11 --insecure-ignore-tlog \
                    "${dest}:${tag}" 2>&1)"; then
        echo "Signature verification failed: ${dest}:${tag}" >&2
        echo "${out}" >&2
        failed=1
      fi
    done
  done
  return "${failed}"
}

# Helper function to render a mirror config file with envsubst and run `flux mirror sync`.
sync_config() {
  local src="$1"            # Path to the source YAML template (e.g. bootstrap.yaml)
  local rendered
  rendered="$(mktemp)"      # Temporary file for the rendered YAML
  envsubst < "${src}" > "${rendered}"
  flux mirror sync "${rendered}" --no-progress
  verify_dhi "${rendered}" || { rm -f "${rendered}"; exit 1; }
  rm -f "${rendered}"       # Clean up the temporary file immediately
}

# Branch based on the requested scope argument.
case "${SCOPE}" in
  bootstrap)
    # Mirror core Flux controllers and manifests, then Day-0 bootstrap extras.
    flux operator distro mirror "${HARBOR_HOST}/${HARBOR_PROJECT}/flux" \
      --version "${FLUX_VERSION}" --variant upstream-alpine --immutable \
      --distribution-artifact "oci://ghcr.io/controlplaneio-fluxcd/flux-operator-manifests:v${FLUX_OPERATOR_VERSION}"
    sync_config "${DIR}/bootstrap.yaml"
    ;;
  platform)
    # Mirror only steady-state application charts and container images.
    sync_config "${DIR}/platform.yaml"
    ;;
  all)
    # Mirror everything: Flux distro, bootstrap extras, and steady-state platform artifacts.
    flux operator distro mirror "${HARBOR_HOST}/${HARBOR_PROJECT}/flux" \
      --version "${FLUX_VERSION}" --variant upstream-alpine --immutable \
      --distribution-artifact "oci://ghcr.io/controlplaneio-fluxcd/flux-operator-manifests:v${FLUX_OPERATOR_VERSION}"
    sync_config "${DIR}/bootstrap.yaml"
    sync_config "${DIR}/platform.yaml"
    ;;
  *)
    # Unknown argument: print usage to stderr (>&2) and exit with failure code 1.
    echo "Usage: $0 [bootstrap|platform|all]" >&2
    exit 1
    ;;
esac
