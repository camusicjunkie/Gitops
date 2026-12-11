"""Fixture tests for scripts/validate-manifests, run through its command line with --root.

The script renders each kustomization root with kubectl kustomize, so these tests need
kubectl; CI's image ships it, and they are skipped where it is missing.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "validate-manifests")

CONFIGMAP = """
apiVersion: v1
kind: ConfigMap
metadata:
  name: demo
"""

PASS = "All 1 kustomization roots render and list every file."


@unittest.skipUnless(shutil.which("kubectl"), "needs kubectl for kubectl kustomize; CI's image ships it")
class ValidateManifests(unittest.TestCase):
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

    def test_clean_repo_passes(self):
        self.write("apps/demo/kustomization.yaml", """
            resources:
              - configmap.yaml
        """)
        self.write("apps/demo/configmap.yaml", CONFIGMAP)
        # Dot folders and the skip folders are not Kustomize input.
        self.write(".github/workflows/validate.yaml", "on: push\n")
        self.write("docs/example.yaml", CONFIGMAP)

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_unlisted_file_fails(self):
        self.write("apps/demo/kustomization.yaml", """
            resources:
              - configmap.yaml
        """)
        self.write("apps/demo/configmap.yaml", CONFIGMAP)
        self.write("apps/demo/service.yaml", CONFIGMAP)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Not listed in apps/demo/kustomization.yaml: apps/demo/service.yaml"])
        self.assertEqual(code, 1)

    def test_patch_and_generator_env_files_count_as_listed(self):
        # Regression for 89e7f13: files named by patchesJson6902 and generator envs
        # and env were reported as not listed.
        self.write("apps/demo/kustomization.yaml", """
            resources:
              - configmap.yaml
            patchesJson6902:
              - target:
                  version: v1
                  kind: ConfigMap
                  name: demo
                path: patch.yaml
            configMapGenerator:
              - name: settings
                envs:
                  - settings.yaml
              - name: extra
                env: extra.yaml
        """)
        self.write("apps/demo/configmap.yaml", CONFIGMAP)
        self.write("apps/demo/patch.yaml", """
            - op: add
              path: /data
              value:
                mode: demo
        """)
        self.write("apps/demo/settings.yaml", "LOG_LEVEL=debug\n")
        self.write("apps/demo/extra.yaml", "REGION=lab\n")

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_helm_chart_values_files_count_as_listed(self):
        # Regression for 89e7f13: helmCharts valuesFile and additionalValuesFiles were
        # reported as not listed. kubectl kustomize runs without --enable-helm, so this
        # root fails to render; only the listing check is under test here.
        self.write("apps/demo/kustomization.yaml", """
            helmCharts:
              - name: demo
                repo: oci://example.invalid/charts
                version: 1.0.0
                valuesFile: values.yaml
                additionalValuesFiles:
                  - values-lab.yaml
        """)
        self.write("apps/demo/values.yaml", "replicas: 1\n")
        self.write("apps/demo/values-lab.yaml", "replicas: 2\n")

        _, lines = self.run_script()

        self.assertEqual([line for line in lines if line.startswith("Not listed")], [])

    def test_parent_path_into_child_folder_counts_as_listed(self):
        # Regression for c9d0534: a file the parent names through a path into a child
        # Kustomize folder was reported as missing from the child's list.
        self.write("apps/demo/kustomization.yaml", """
            resources:
              - base
            patches:
              - path: base/patch.yaml
        """)
        self.write("apps/demo/base/kustomization.yaml", """
            resources:
              - configmap.yaml
        """)
        self.write("apps/demo/base/configmap.yaml", CONFIGMAP)
        self.write("apps/demo/base/patch.yaml", """
            apiVersion: v1
            kind: ConfigMap
            metadata:
              name: demo
            data:
              mode: demo
        """)

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_root_that_fails_to_render_fails(self):
        self.write("apps/demo/kustomization.yaml", """
            resources:
              - configmap.yaml
              - missing.yaml
        """)
        self.write("apps/demo/configmap.yaml", CONFIGMAP)

        code, lines = self.run_script()

        self.assertEqual(lines[0], "kubectl kustomize apps/demo failed:")
        self.assertRegex("\n".join(lines[1:]), r"missing\.yaml")
        self.assertEqual(code, 1)

    def test_unparseable_kustomization_reported_on_one_line(self):
        self.write("apps/demo/kustomization.yaml", "resources: [configmap.yaml\n")
        self.write("apps/demo/configmap.yaml", CONFIGMAP)

        code, lines = self.run_script()

        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], r"^Cannot parse YAML: apps/demo/kustomization\.yaml: .+ \(line \d+, column \d+\)$")
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
