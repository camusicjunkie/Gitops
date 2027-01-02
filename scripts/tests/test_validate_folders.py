"""Fixture tests for scripts/validate-folders, run through its command line with --root."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "validate-folders")

NAMESPACES = """
apiVersion: fluxcd.controlplane.io/v1
kind: ResourceSet
metadata:
  name: namespaces
  namespace: flux-system
spec:
  inputs:
    - name: plain
      labels: {}
    - name: mesh
      labels:
        istio.io/dataplane-mode: ambient
  resourcesTemplate: |
    apiVersion: v1
    kind: Namespace
    metadata:
      name: << inputs.name >>
"""

KUSTOMIZATION = """
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
"""

NAMESPACE = """
apiVersion: v1
kind: Namespace
metadata:
  name: demo
"""

PVC = """
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: data
"""

CNPG_CLUSTER = """
apiVersion: postgresql.cnpg.io/v1
kind: Cluster
metadata:
  name: db
"""

PASS = ("Every apps/ folder follows the folder rules, and every PersistentVolumeClaim and "
        "CNPG Cluster sets kustomize.toolkit.fluxcd.io/prune: disabled.")


class ValidateFolders(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        # A clean repo: an app, a component and an ambient component with its defaults.
        self.write("shared/resourcesets/namespaces.yaml", NAMESPACES)
        self.write("apps/inputs.yaml", "configsDependsOn: []\n")
        self.write("apps/demo/app/kustomization.yaml", KUSTOMIZATION)
        for name in ("plain", "mesh"):
            self.write(f"apps/{name}/controllers/kustomization.yaml", KUSTOMIZATION)
            self.write(f"apps/{name}/configs/kustomization.yaml", KUSTOMIZATION)
        self.write("apps/mesh/configs/authorizationpolicies/allownothing.yaml", KUSTOMIZATION)
        self.write("apps/mesh/configs/authorizationpolicies/samenamespace.yaml", KUSTOMIZATION)

    def write(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(text).lstrip())

    def remove(self, path):
        os.remove(os.path.join(self.root, path))

    def run_script(self):
        result = subprocess.run([sys.executable, SCRIPT, "--root", self.root],
                                capture_output=True, text=True)
        return result.returncode, result.stdout.splitlines()

    def test_clean_repo_passes(self):
        # A Namespace outside apps/, such as a cluster's flux-system, is not checked.
        self.write("clusters/staging/flux-system/namespace.yaml", NAMESPACE)

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_app_and_component_in_one_folder_fail(self):
        self.write("apps/plain/app/kustomization.yaml", KUSTOMIZATION)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Both an app and a component: apps/plain"])
        self.assertEqual(code, 1)

    def test_controllers_without_configs_fail(self):
        self.remove("apps/plain/configs/kustomization.yaml")
        os.rmdir(os.path.join(self.root, "apps/plain/configs"))

        code, lines = self.run_script()

        self.assertEqual(lines, ["controllers/ without configs/: apps/plain"])
        self.assertEqual(code, 1)

    def test_configs_without_controllers_fail(self):
        self.remove("apps/plain/controllers/kustomization.yaml")
        os.rmdir(os.path.join(self.root, "apps/plain/controllers"))

        code, lines = self.run_script()

        self.assertEqual(lines, ["configs/ without controllers/: apps/plain"])
        self.assertEqual(code, 1)

    def test_folder_without_app_or_controllers_fails(self):
        self.write("apps/stray/readme.md", "# Stray\n")

        code, lines = self.run_script()

        self.assertEqual(lines, ["Neither app/ nor controllers/: apps/stray"])
        self.assertEqual(code, 1)

    def test_component_without_entry_fails(self):
        self.write("apps/extra/controllers/kustomization.yaml", KUSTOMIZATION)
        self.write("apps/extra/configs/kustomization.yaml", KUSTOMIZATION)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Component without a shared/resourcesets/namespaces.yaml entry: apps/extra"])
        self.assertEqual(code, 1)

    def test_entry_without_component_fails(self):
        self.write("shared/resourcesets/namespaces.yaml",
                   NAMESPACES.replace("  resourcesTemplate", "    - name: gone\n      labels: {}\n  resourcesTemplate"))

        code, lines = self.run_script()

        self.assertEqual(lines, ["shared/resourcesets/namespaces.yaml entry without a component folder: gone"])
        self.assertEqual(code, 1)

    def test_ambient_component_without_defaults_fails(self):
        self.remove("apps/mesh/configs/authorizationpolicies/samenamespace.yaml")

        code, lines = self.run_script()

        self.assertEqual(lines, ["Ambient component without apps/mesh/configs/authorizationpolicies/samenamespace.yaml"])
        self.assertEqual(code, 1)

    def test_inputs_naming_another_component_pass(self):
        self.write("apps/plain/inputs.yaml", "# why\nconfigsDependsOn:\n  - name: mesh\n")

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_wrong_inputs_fail(self):
        path = "apps/plain/inputs.yaml"
        shape = f'Not only a configsDependsOn list of "name: <component>" entries, with or without a controllersDependsOn one: {path}'
        for text, expected in (
                ("configsDependsOn:\n  - name: msh\n", f"configsDependsOn lists msh, which is not a component: {path}"),
                # An app is not a component: it has no controllers Kustomization to wait for.
                ("configsDependsOn:\n  - name: demo\n", f"configsDependsOn lists demo, which is not a component: {path}"),
                ("configsDependsOn:\n  - name: plain\n",
                 f"configsDependsOn lists its own component: {path}"),
                ("configsDependsOn:\n  - name: mesh\n  - name: mesh\n", f"configsDependsOn lists mesh twice: {path}"),
                ("configsDependsOn: [mesh]\n", shape),
                ("configsDependsOn: mesh\n", shape),
                ("# nothing\n", shape),
                ("dependson: []\n", shape),
                ("configsDependsOn: []\nother: 1\n", shape),
                ("controllersDependsOn:\n  - name: mesh\n", shape),
                ("configsDependsOn: []\ncontrollersDependsOn: [mesh]\n", shape),
                ("configsDependsOn: []\ncontrollersDependsOn:\n  - name: msh\n",
                 f"controllersDependsOn lists msh, which is not a component: {path}")):
            with self.subTest(text):
                self.write(path, text)
                code, lines = self.run_script()
                self.assertEqual(lines, [expected])
                self.assertEqual(code, 1)

    def test_controllers_may_wait_for_controllers_that_do_not(self):
        wait = "configsDependsOn: []\ncontrollersDependsOn:\n  - name: {}\n"
        self.write("apps/plain/inputs.yaml", wait.format("mesh"))
        code, lines = self.run_script()
        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

        self.write("apps/mesh/inputs.yaml", wait.format("plain"))
        code, lines = self.run_script()
        self.assertEqual(sorted(lines), [
            "controllersDependsOn lists mesh, which has one itself: apps/plain/inputs.yaml",
            "controllersDependsOn lists plain, which has one itself: apps/mesh/inputs.yaml"])
        self.assertEqual(code, 1)

    def test_inputs_in_an_app_fail(self):
        self.write("apps/demo/inputs.yaml", "configsDependsOn: []\n")

        code, lines = self.run_script()

        self.assertEqual(lines, ["inputs.yaml outside a component: apps/demo/inputs.yaml"])
        self.assertEqual(code, 1)

    def test_default_inputs_missing_or_not_empty_fail(self):
        self.write("apps/inputs.yaml", "configsDependsOn:\n  - name: mesh\n")
        code, lines = self.run_script()
        self.assertEqual(lines, ["The default lists components: apps/inputs.yaml"])
        self.assertEqual(code, 1)

        self.remove("apps/inputs.yaml")
        code, lines = self.run_script()
        self.assertEqual(lines, ["Missing: apps/inputs.yaml"])
        self.assertEqual(code, 1)

    def test_flux_resources_in_configs_fail(self):
        for kind, api in (("HelmRelease", "helm.toolkit.fluxcd.io/v2"),
                          ("OCIRepository", "source.toolkit.fluxcd.io/v1")):
            with self.subTest(kind):
                text = f"apiVersion: {api}\nkind: {kind}\nmetadata:\n  name: plain\n"
                # In controllers/ and in an app folder they are where they belong.
                self.write("apps/plain/controllers/flux.yaml", text)
                self.write("apps/demo/app/flux.yaml", text)
                self.write("apps/plain/configs/sub/flux.yaml", text)

                code, lines = self.run_script()

                self.assertEqual(lines, [f"{kind} in configs/, not controllers/: apps/plain/configs/sub/flux.yaml"])
                self.assertEqual(code, 1)

    def test_namespace_under_apps_fails(self):
        # The Namespace is the second document, so the whole file is checked.
        self.write("apps/demo/app/namespace.yaml", KUSTOMIZATION + "---\n" + NAMESPACE)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Namespace manifest: apps/demo/app/namespace.yaml"])
        self.assertEqual(code, 1)

    def test_pvc_without_prune_disabled_fails(self):
        self.write("apps/demo/app/pvc.yaml", PVC)

        code, lines = self.run_script()

        self.assertEqual(lines, ["PersistentVolumeClaim without kustomize.toolkit.fluxcd.io/prune: disabled: "
                                 "apps/demo/app/pvc.yaml"])
        self.assertEqual(code, 1)

    def test_cnpg_cluster_without_prune_disabled_fails_anywhere_in_the_repo(self):
        self.write("clusters/staging/database.yaml", CNPG_CLUSTER)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Cluster without kustomize.toolkit.fluxcd.io/prune: disabled: "
                                 "clusters/staging/database.yaml"])
        self.assertEqual(code, 1)

    def test_annotated_data_objects_and_other_clusters_pass(self):
        annotation = "  annotations:\n    kustomize.toolkit.fluxcd.io/prune: disabled\n"
        self.write("apps/demo/app/pvc.yaml", PVC + annotation)
        self.write("apps/plain/configs/database.yaml", CNPG_CLUSTER + annotation)
        # A Cluster of another API group, such as Cluster API's, holds no data.
        self.write("apps/plain/configs/capi.yaml", CNPG_CLUSTER.replace("postgresql.cnpg.io/v1",
                                                                       "cluster.x-k8s.io/v1beta1"))

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_data_objects_in_bootstrap_and_docs_are_not_checked(self):
        # bootstrap/ is applied by hand and docs/ holds examples: neither reaches Flux.
        self.write("bootstrap/vks/pvc.yaml", PVC)
        self.write("docs/examples/database.yaml", CNPG_CLUSTER)

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_unparseable_yaml_reported_on_one_line(self):
        self.write("apps/demo/app/broken.yaml", "metadata:\n  name: [demo\n")

        code, lines = self.run_script()

        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], r"^Cannot parse YAML: apps/demo/app/broken\.yaml: .+ \(line \d+, column \d+\)$")
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
