"""Fixture tests for scripts/validate-inventory, run through its command line with --root."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(SCRIPTS, "validate-inventory")
GENERATOR = os.path.join(SCRIPTS, "generate-imageautomation")
GENERATED = "clusters/management/resourcesets/imageautomation.yaml"

INVENTORY = """
apiVersion: mirror.plugin.fluxcd.io/v1beta1
kind: Config
charts:
  - name: headlamp
    source: https://kubernetes-sigs.github.io/headlamp/
    destination: oci://${HARBOR_HOST}/${HARBOR_PROJECT}/headlamp/charts
    version: "=0.46.0"
    gitops:
      policy: headlamp-chart
artifacts:
  - source: dhi.io/mysql
    destination: ${HARBOR_HOST}/${HARBOR_PROJECT}/stigman/mysql8
    selector:
      semver: ">=8.4.0 <8.5.0"
  - source: registry.example/keycloak-operator
    destination: ${HARBOR_HOST}/${HARBOR_PROJECT}/keycloak/keycloak-operator
    selector:
      semver: "=26.8.2"
"""

OCIREPOSITORY = """
apiVersion: source.toolkit.fluxcd.io/v1
kind: OCIRepository
metadata:
  name: headlamp
spec:
  url: oci://${HARBOR_HOST}/${HARBOR_PROJECT}/headlamp/charts/headlamp
  ref:
    tag: "0.46.0" # {"$imagepolicy": "flux-system:headlamp-chart:tag"}
"""

DEPLOYMENT = """
apiVersion: apps/v1
kind: Deployment
metadata:
  name: app
spec:
  template:
    spec:
      containers:
        - name: mysql
          image: ${HARBOR_HOST}/${HARBOR_PROJECT}/stigman/mysql8:8.4.13
        - name: operator
          image: ${HARBOR_HOST}/${HARBOR_PROJECT}/keycloak/keycloak-operator:26.8.2
"""

UPDATE_AUTOMATION = """
apiVersion: image.toolkit.fluxcd.io/v1
kind: ImageUpdateAutomation
metadata:
  name: apps
  namespace: flux-system
spec:
  update:
    path: ./apps
    strategy: Setters
"""

# Appended to INVENTORY's artifacts list.
PULLED_BY = """\
  - source: ghcr.io/headlamp-k8s/headlamp
    destination: ${{HARBOR_HOST}}/${{HARBOR_PROJECT}}/headlamp/headlamp
    selector:
      semver: "=0.46.0"
    gitops:
      pulledBy: {target}
"""

PASS = ("Every Mirror inventory entry is automated, pulled by a chart, used outside the manifests, "
        "or written in a manifest.")


class ValidateInventory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def write(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(text).lstrip())

    def write_repo(self, inventory=INVENTORY, ocirepository=OCIREPOSITORY, deployment=DEPLOYMENT):
        """Write the fixture repo, with the image automation the generator writes for it; the
        generator writes nothing for an inventory that breaks its own rules."""
        self.write("bootstrap/mirror/platform.yaml", inventory)
        self.write("apps/headlamp/ocirepository.yaml", ocirepository)
        self.write("apps/stigman/deployment.yaml", deployment)
        self.write("clusters/management/imageautomation/updates/apps.yaml", UPDATE_AUTOMATION)
        subprocess.run([sys.executable, GENERATOR, "--root", self.root], capture_output=True)

    def run_script(self):
        result = subprocess.run([sys.executable, SCRIPT, "--root", self.root],
                                capture_output=True, text=True)
        return result.returncode, result.stdout.splitlines()

    def test_consistent_repo_passes(self):
        self.write_repo()

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_marker_naming_undeclared_policy_fails(self):
        self.write_repo()
        self.write("apps/stigman/helmrelease.yaml", """
            apiVersion: helm.toolkit.fluxcd.io/v2
            kind: HelmRelease
            metadata:
              name: stigman
            spec:
              values:
                tag: "1.6.20" # {"$imagepolicy": "flux-system:stig-manager:tag"}
            """)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Update marker names a policy no inventory entry declares: "
                                 "apps/stigman/helmrelease.yaml: stig-manager"])
        self.assertEqual(code, 1)

    def test_marker_outside_every_update_path_fails(self):
        # The marker moves to shared/, which no ImageUpdateAutomation scans, so headlamp is not updated.
        self.write_repo(ocirepository=OCIREPOSITORY.replace(
            ' # {"$imagepolicy": "flux-system:headlamp-chart:tag"}', ""))
        self.write("shared/headlamp/ocirepository.yaml", OCIREPOSITORY)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Update marker is outside every ImageUpdateAutomation's update.path: "
                                 "shared/headlamp/ocirepository.yaml: headlamp-chart",
                                 "Automated entry has no update marker: "
                                 "headlamp/charts/headlamp (policy headlamp-chart)"])
        self.assertEqual(code, 1)

    def test_marker_in_a_folder_sharing_the_update_path_prefix_fails(self):
        # apps-extra starts with apps, but ./apps does not scan it.
        self.write_repo(ocirepository=OCIREPOSITORY.replace(
            ' # {"$imagepolicy": "flux-system:headlamp-chart:tag"}', ""))
        self.write("apps-extra/headlamp/ocirepository.yaml", OCIREPOSITORY)

        code, lines = self.run_script()

        self.assertEqual(lines[0], "Update marker is outside every ImageUpdateAutomation's update.path: "
                                   "apps-extra/headlamp/ocirepository.yaml: headlamp-chart")
        self.assertEqual(code, 1)

    def test_marker_under_a_second_update_path_passes(self):
        # Like the management ImageUpdateAutomation, written with a trailing slash.
        self.write_repo(ocirepository=OCIREPOSITORY.replace(
            ' # {"$imagepolicy": "flux-system:headlamp-chart:tag"}', ""))
        self.write("clusters/management/headlamp/ocirepository.yaml", OCIREPOSITORY)
        self.write("clusters/management/imageautomation/updates/management.yaml",
                   UPDATE_AUTOMATION.replace("./apps", "./clusters/management/"))

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_automated_entry_without_marker_fails(self):
        self.write_repo(ocirepository=OCIREPOSITORY.replace(
            ' # {"$imagepolicy": "flux-system:headlamp-chart:tag"}', ""))

        code, lines = self.run_script()

        self.assertEqual(lines, ["Automated entry has no update marker: "
                                 "headlamp/charts/headlamp (policy headlamp-chart)"])
        self.assertEqual(code, 1)

    def test_unreferenced_entry_fails(self):
        # keycloak/keycloak-operator-extra starts with keycloak/keycloak-operator; that is not a reference.
        self.write_repo(deployment=DEPLOYMENT.replace("keycloak/keycloak-operator:",
                                                      "keycloak/keycloak-operator-extra:"))

        code, lines = self.run_script()

        self.assertEqual(lines, ["Entry is not automated, pulled by a chart, or written in a manifest: "
                                 "keycloak/keycloak-operator"])
        self.assertEqual(code, 1)

    def test_image_reached_only_through_pulled_by_passes(self):
        # Like headlamp's chart defaults with only a registry override: no manifest names the image.
        self.write_repo(inventory=INVENTORY + PULLED_BY.format(target="headlamp/charts/headlamp"))

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_pulled_by_naming_no_entry_fails(self):
        self.write_repo(inventory=INVENTORY + PULLED_BY.format(target="headlamp/charts/headlamp-old"))

        code, lines = self.run_script()

        self.assertEqual(lines, ["Entry's pulledBy names no other chart entry: "
                                 "headlamp/headlamp: headlamp/charts/headlamp-old"])
        self.assertEqual(code, 1)

    def test_pulled_by_naming_an_image_entry_fails(self):
        # stigman/mysql8 is an inventory entry, but an image: it pulls nothing.
        self.write_repo(inventory=INVENTORY + PULLED_BY.format(target="stigman/mysql8"))

        code, lines = self.run_script()

        self.assertEqual(lines, ["Entry's pulledBy names no other chart entry: headlamp/headlamp: stigman/mysql8"])
        self.assertEqual(code, 1)

    def test_pulled_by_naming_its_own_entry_fails(self):
        # A chart entry under artifacts, found by its charts folder, that names itself.
        self.write_repo(inventory=INVENTORY + PULLED_BY.format(target="headlamp/charts/plugins")
                        .replace("headlamp/headlamp", "headlamp/charts/plugins"))

        code, lines = self.run_script()

        self.assertEqual(lines, ["Entry's pulledBy names no other chart entry: "
                                 "headlamp/charts/plugins: headlamp/charts/plugins"])
        self.assertEqual(code, 1)

    def test_gitops_without_exactly_one_known_key_fails(self):
        self.write_repo(inventory=INVENTORY + PULLED_BY.format(target="headlamp/charts/headlamp")
                        .replace("pulledBy:", "pulledby:"))

        code, lines = self.run_script()

        self.assertEqual(lines, ["Entry's gitops must hold exactly one of policy, pulledBy, usedBy: "
                                 "headlamp/headlamp"])
        self.assertEqual(code, 1)

    def test_entry_used_outside_the_manifests_passes(self):
        # No manifest names keycloak/keycloak-operator, but usedBy says what pulls it.
        self.write_repo(inventory=INVENTORY.replace('      semver: "=26.8.2"\n',
                                                    '      semver: "=26.8.2"\n    gitops:\n'
                                                    '      usedBy: the bootstrap pipeline\n'),
                        deployment=DEPLOYMENT.replace("keycloak/keycloak-operator:", "keycloak/other:"))

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_generated_file_edited_by_hand_fails(self):
        self.write_repo()
        path = os.path.join(self.root, GENERATED)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("range: '=0.46.0'", "range: '*'"))

        code, lines = self.run_script()

        self.assertEqual(lines, ["Generated file differs from the Mirror inventory; run "
                                 f"python scripts/generate-imageautomation: {GENERATED}"])
        self.assertEqual(code, 1)

    def test_inventory_changed_without_regenerating_fails(self):
        self.write_repo()
        self.write("bootstrap/mirror/platform.yaml", INVENTORY.replace('"=0.46.0"', '"=0.47.0"'))

        code, lines = self.run_script()

        self.assertEqual(lines, ["Generated file differs from the Mirror inventory; run "
                                 f"python scripts/generate-imageautomation: {GENERATED}"])
        self.assertEqual(code, 1)

    def test_selector_the_generator_cannot_copy_fails(self):
        self.write_repo()
        self.write("bootstrap/mirror/platform.yaml", INVENTORY.replace('    version: "=0.46.0"\n', ""))

        code, lines = self.run_script()

        self.assertEqual(lines, ["Automated entry's selector has no regex or semver to copy into its "
                                 "ImagePolicy: headlamp/charts/headlamp (policy headlamp-chart)"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
