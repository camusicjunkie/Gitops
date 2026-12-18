"""Fixture tests for scripts/validate-decryption, run through its command line with --root."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "validate-decryption")

PASS = "Every Flux Kustomization this repo is the source of sets spec.decryption."

KUSTOMIZATION = """
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: receiver
  namespace: flux-system
spec:
  interval: 10m
  prune: true
  sourceRef:
    kind: GitRepository
    name: flux-system
  path: ./shared/receiver
"""

DECRYPTION = """
  decryption:
    provider: sops
    secretRef:
      name: sops-age
"""


class ValidateDecryption(unittest.TestCase):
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

    def test_kustomization_with_decryption_passes(self):
        self.write("clusters/staging/receiver.yaml", KUSTOMIZATION + DECRYPTION)

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_kustomization_without_decryption_fails(self):
        self.write("clusters/staging/receiver.yaml", KUSTOMIZATION)

        code, lines = self.run_script()

        self.assertEqual(lines, ["No spec.decryption: clusters/staging/receiver.yaml: Kustomization receiver"])
        self.assertEqual(code, 1)

    def test_resourceset_template_kustomization_without_decryption_fails(self):
        self.write("shared/resourcesets/apps.yaml", """
            apiVersion: fluxcd.controlplane.io/v1
            kind: ResourceSet
            metadata:
              name: apps
              namespace: flux-system
            spec:
              resources:
                - apiVersion: v1
                  kind: ServiceAccount
                  metadata:
                    name: flux
                    namespace: << inputs.app >>
                - apiVersion: kustomize.toolkit.fluxcd.io/v1
                  kind: Kustomization
                  metadata:
                    name: << inputs.app >>
                    namespace: << inputs.provider.namespace >>
                  spec:
                    sourceRef:
                      kind: ExternalArtifact
                      name: << inputs.name >>
                    path: ./
                    # A patch target named _ is not a Kustomization of its own.
                    patches:
                      - target:
                          group: kustomize.toolkit.fluxcd.io
                          kind: Kustomization
                        patch: |
                          apiVersion: kustomize.toolkit.fluxcd.io/v1
                          kind: Kustomization
                          metadata:
                            name: _
                          spec:
                            serviceAccountName: flux
            """)

        code, lines = self.run_script()

        self.assertEqual(lines, ["No spec.decryption: shared/resourcesets/apps.yaml: "
                                 "ResourceSet apps: Kustomization << inputs.app >>"])
        self.assertEqual(code, 1)

    def test_kustomization_from_another_repo_is_not_checked(self):
        # The management cluster's devcontainer reads the k8scontainer repo.
        self.write("clusters/management/resourcesets/devcontainer.yaml", """
            apiVersion: fluxcd.controlplane.io/v1
            kind: ResourceSet
            metadata:
              name: devcontainer
              namespace: flux-system
            spec:
              resources:
                - apiVersion: kustomize.toolkit.fluxcd.io/v1
                  kind: Kustomization
                  metadata:
                    name: devcontainer
                    namespace: flux-system
                  spec:
                    sourceRef:
                      kind: GitRepository
                      name: devcontainer
                    path: ./manifests/devcontainer
            """)

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_kustomize_config_kustomization_is_not_checked(self):
        self.write("clusters/staging/kustomization.yaml", """
            apiVersion: kustomize.config.k8s.io/v1beta1
            kind: Kustomization
            resources:
              - receiver.yaml
            """)

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def write_fluxinstance(self, patch):
        self.write("clusters/staging/flux-system/fluxinstance.yaml", textwrap.dedent("""
            apiVersion: fluxcd.controlplane.io/v1
            kind: FluxInstance
            metadata:
              name: flux
              namespace: flux-system
            spec:
              sync:
                kind: GitRepository
                url: "${GIT_REPO_URL}"
                path: "clusters/staging"
              kustomize:
                patches:
                  - target:
                      kind: Deployment
                      name: kustomize-controller
                    patch: |
                      - op: add
                        path: /spec/template/spec/containers/0/args/-
                        value: --feature-gates=StrictPostBuildSubstitutions=true
                  - target:
                      kind: Kustomization
                      name: flux-system
                    patch: |
            """).lstrip() + textwrap.indent(textwrap.dedent(patch).lstrip(), " " * 10))

    def test_fluxinstance_patch_adding_decryption_passes(self):
        self.write_fluxinstance("""
            - op: add
              path: /spec/postBuild
              value:
                substituteFrom:
                  - kind: ConfigMap
                    name: flux-runtime-info
            - op: add
              path: /spec/decryption
              value:
                provider: sops
                secretRef:
                  name: sops-age
            """)

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_fluxinstance_patch_without_decryption_fails(self):
        self.write_fluxinstance("""
            - op: add
              path: /spec/postBuild
              value:
                substituteFrom:
                  - kind: ConfigMap
                    name: flux-runtime-info
            """)

        code, lines = self.run_script()

        self.assertEqual(lines, ["No spec.decryption: clusters/staging/flux-system/fluxinstance.yaml: "
                                 "FluxInstance flux: Kustomization flux-system"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
