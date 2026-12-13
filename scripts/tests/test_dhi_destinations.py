"""Fixture tests for scripts/dhi-destinations, run through its command line with --root."""
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dhi-destinations")

# Keys in the order mirror.sh's old awk could not read: destination before source.
INVENTORY = """\
apiVersion: mirror.plugin.fluxcd.io/v1beta1
kind: Config
charts:
  - name: runner
    source: oci://dhi.io/gitlab-runner-chart
    destination: oci://${HARBOR_HOST}/${HARBOR_PROJECT}/gitlab/charts
    version: "*"
  - name: headlamp
    source: https://kubernetes-sigs.github.io/headlamp/
    destination: oci://${HARBOR_HOST}/${HARBOR_PROJECT}/headlamp/charts
    version: "=0.46.0"
artifacts:
  - destination: ${HARBOR_HOST}/${HARBOR_PROJECT}/stigman/mysql8
    source: dhi.io/mysql
    selector:
      semver: "*"
  - source: ghcr.io/aquasecurity/trivy-db
    destination: ${HARBOR_HOST}/${HARBOR_PROJECT}/security/trivy-db
    selector:
      semver: "*"
  - source: docker.io/dhi.io/lookalike
    destination: ${HARBOR_HOST}/${HARBOR_PROJECT}/tools/lookalike
    selector:
      semver: "*"
"""


class DhiDestinations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def run_script(self, inventory):
        path = os.path.join(self.root, "bootstrap/mirror/platform.yaml")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(inventory)
        result = subprocess.run([sys.executable, SCRIPT, "--root", self.root],
                                capture_output=True, text=True)
        return result.returncode, result.stdout.splitlines()

    def test_prints_every_dhi_io_repository_unrendered(self):
        code, lines = self.run_script(INVENTORY)

        # The chart's name is appended; other registries, even with dhi.io in the path, are left out.
        self.assertEqual(lines, ["${HARBOR_HOST}/${HARBOR_PROJECT}/gitlab/charts/runner",
                                 "${HARBOR_HOST}/${HARBOR_PROJECT}/stigman/mysql8"])
        self.assertEqual(code, 0)

    def test_unparseable_inventory_fails(self):
        code, lines = self.run_script(INVENTORY + "  - source: [\n")

        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("Cannot parse YAML: bootstrap/mirror/platform.yaml: "))
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
