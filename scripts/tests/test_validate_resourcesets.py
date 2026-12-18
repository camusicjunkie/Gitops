"""Fixture tests for scripts/validate-resourcesets, run through its command line with --root."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "validate-resourcesets")

# A provider-fed ResourceSet that follows both rules: it waits for the provider's first
# export, and the Kustomization it makes keeps its objects when it is dropped.
GUARDED = """
apiVersion: fluxcd.controlplane.io/v1
kind: ResourceSet
metadata:
  name: apps
  namespace: flux-system
spec:
  dependsOn:
    - apiVersion: fluxcd.controlplane.io/v1
      kind: ResourceSetInputProvider
      name: apps
      namespace: flux-system
      ready: true
      readyExpr: has(status.lastExportedRevision)
  inputsFrom:
    - kind: ResourceSetInputProvider
      name: apps
  resources:
    - apiVersion: kustomize.toolkit.fluxcd.io/v1
      kind: Kustomization
      metadata:
        name: << inputs.app >>
        namespace: flux-system
      spec:
        deletionPolicy: Orphan
        prune: true
"""

PASS = "Every provider-fed ResourceSet waits for its providers and orphans its Kustomizations."


class ValidateResourceSets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def write(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(text).lstrip())

    def run_script(self):
        result = subprocess.run([sys.executable, SCRIPT, "--root", self.root],
                                capture_output=True, text=True)
        return result.returncode, result.stdout.splitlines()

    def test_guarded_resourceset_passes(self):
        self.write("shared/resourcesets/apps.yaml", GUARDED)

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_provider_without_export_guard_fails(self):
        # ready: true alone passes before the first export: a provider created with
        # reconciliation disabled, or outside its schedule, is Ready with no inputs.
        self.write("shared/resourcesets/apps.yaml",
                   GUARDED.replace("      readyExpr: has(status.lastExportedRevision)\n", ""))
        self.write("shared/resourcesets/configs.yaml", """
            apiVersion: fluxcd.controlplane.io/v1
            kind: ResourceSet
            metadata:
              name: component-configs
              namespace: flux-system
            spec:
              dependsOn:
                - apiVersion: fluxcd.controlplane.io/v1
                  kind: ResourceSet
                  name: component-controllers
                  namespace: flux-system
                  ready: true
              inputsFrom:
                - kind: ResourceSetInputProvider
                  name: components
              resources: []
        """)

        code, lines = self.run_script()

        self.assertEqual(lines, [
            "No export guard: shared/resourcesets/apps.yaml: ResourceSet apps reads provider apps"
            " without a dependsOn on it with ready: true and readyExpr: has(status.lastExportedRevision)",
            "No export guard: shared/resourcesets/configs.yaml: ResourceSet component-configs reads"
            " provider components without a dependsOn on it with ready: true and"
            " readyExpr: has(status.lastExportedRevision)",
        ])
        self.assertEqual(code, 1)

    def test_kustomization_without_orphan_fails(self):
        self.write("shared/resourcesets/apps.yaml",
                   GUARDED.replace("        deletionPolicy: Orphan\n", ""))
        # A ResourceSet with only inline inputs never loses one to a provider, so its
        # Kustomizations may prune when deleted.
        self.write("clusters/management/resourcesets/static.yaml", """
            apiVersion: fluxcd.controlplane.io/v1
            kind: ResourceSet
            metadata:
              name: static
              namespace: flux-system
            spec:
              inputs:
                - name: demo
              resources:
                - apiVersion: kustomize.toolkit.fluxcd.io/v1
                  kind: Kustomization
                  metadata:
                    name: << inputs.name >>
                    namespace: flux-system
                  spec:
                    prune: true
        """)

        code, lines = self.run_script()

        self.assertEqual(lines, [
            "Not orphaned: shared/resourcesets/apps.yaml: ResourceSet apps makes Kustomization"
            " << inputs.app >> without deletionPolicy: Orphan",
        ])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
