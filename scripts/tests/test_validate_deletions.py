"""Fixture tests for scripts/validate-deletions, run through its command line with --root
and --base against small git repos."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "validate-deletions")

HELMRELEASE = """
apiVersion: helm.toolkit.fluxcd.io/v2
kind: HelmRelease
metadata:
  name: demo
  namespace: demo
"""

PASS = "No reconciler or stateful object is deleted."

# What removing an app or component folder deletes, since the generated Kustomizations
# orphan what they applied (ADR 0005, README "Retire an app").
FOLDER_TAIL = (" (deletionPolicy: Orphan keeps their workloads and PVCs) and, for an app, its "
               "ServiceAccounts, RoleBinding, allow-nothing and allow-same-namespace "
               "AuthorizationPolicies and its harbor-ca and harbor-pull copies.")

# The ArtifactGenerators as in shared/resourcesets/generators: apps/<app>/app, and a
# component's controllers and configs, each packed for a generated Kustomization.
GENERATORS = """
apiVersion: source.extensions.fluxcd.io/v1beta1
kind: ArtifactGenerator
metadata:
  name: apps
spec:
  pathPattern: "@repo/apps/{app}/app"
  artifacts:
    - name: "app-{app}"
      copy:
        - from: "@repo/apps/{app}/app/**"
          to: "@artifact/"
---
apiVersion: source.extensions.fluxcd.io/v1beta1
kind: ArtifactGenerator
metadata:
  name: components
spec:
  pathPattern: "@repo/apps/{component}/controllers"
  artifacts:
    - name: "component-{component}"
      copy:
        - from: "@repo/apps/{component}/controllers/**"
          to: "@artifact/controllers/"
        - from: "@repo/apps/{component}/configs/**"
          to: "@artifact/configs/"
"""


class ValidateDeletions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")
        self.git("config", "commit.gpgsign", "false")
        self.write("shared/resourcesets/generators/generators.yaml", GENERATORS)

    def git(self, *args):
        return subprocess.run(["git", "-C", self.root, *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    def write(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(text).lstrip())

    def remove(self, path):
        self.git("rm", "-r", "-q", path)

    def commit(self, message="change"):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def run_script(self, base):
        result = subprocess.run([sys.executable, SCRIPT, "--root", self.root, "--base", base],
                                capture_output=True, text=True)
        return result.returncode, result.stdout.splitlines()

    def test_unchanged_objects_pass(self):
        self.write("apps/demo/app/helmrelease.yaml", HELMRELEASE)
        base = self.commit("base")
        self.write("apps/demo/app/readme.txt", "notes\n")
        self.commit()

        code, lines = self.run_script(base)

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_removed_helmrelease_fails(self):
        self.write("apps/demo/app/helmrelease.yaml", HELMRELEASE)
        self.write("apps/demo/app/other.yaml", "apiVersion: v1\nkind: ConfigMap\n")
        base = self.commit("base")
        self.remove("apps/demo/app/helmrelease.yaml")
        self.commit()

        code, lines = self.run_script(base)

        self.assertEqual(lines, [
            "Deletes HelmRelease/demo/demo from the cluster (was apps/demo/app/helmrelease.yaml).",
            "  To allow it, add this trailer to a commit: Allow-Delete: HelmRelease/demo/demo",
        ])
        self.assertEqual(code, 1)

    def test_trailer_in_any_commit_allows_the_deletion(self):
        self.write("apps/demo/app/helmrelease.yaml", HELMRELEASE)
        base = self.commit("base")
        self.remove("apps/demo/app/helmrelease.yaml")
        self.commit("chore: drop demo\n\nAllow-Delete: HelmRelease/demo/demo")
        self.write("apps/demo/app/readme.txt", "notes\n")
        self.commit("docs: later commit without the trailer")

        code, lines = self.run_script(base)

        self.assertEqual(lines, ["Allowed by trailer: Allow-Delete: HelmRelease/demo/demo", PASS])
        self.assertEqual(code, 0)

    def test_trailer_for_another_object_does_not_allow(self):
        self.write("apps/demo/app/helmrelease.yaml", HELMRELEASE)
        base = self.commit("base")
        self.remove("apps/demo/app/helmrelease.yaml")
        self.commit("chore: drop demo\n\nAllow-Delete: HelmRelease/demo/other")

        code, _ = self.run_script(base)

        self.assertEqual(code, 1)

    def test_moving_an_object_to_another_file_passes(self):
        self.write("apps/demo/app/helmrelease.yaml", HELMRELEASE)
        base = self.commit("base")
        self.git("mv", "apps/demo/app/helmrelease.yaml", "apps/demo/app/release.yaml")
        self.commit()

        code, lines = self.run_script(base)

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_renaming_an_object_fails(self):
        self.write("apps/demo/app/helmrelease.yaml", HELMRELEASE)
        base = self.commit("base")
        self.write("apps/demo/app/helmrelease.yaml", HELMRELEASE.replace("name: demo", "name: renamed"))
        self.commit()

        code, lines = self.run_script(base)

        self.assertEqual(lines[0], "Deletes HelmRelease/demo/demo from the cluster "
                                   "(was apps/demo/app/helmrelease.yaml).")
        self.assertEqual(code, 1)

    def test_every_guarded_kind_is_flagged(self):
        manifests = {
            "Kustomization/flux-system/demo": "apiVersion: kustomize.toolkit.fluxcd.io/v1\n"
                                              "kind: Kustomization",
            "ResourceSet/flux-system/demo": "apiVersion: fluxcd.controlplane.io/v1\nkind: ResourceSet",
            "PersistentVolumeClaim/demo/demo": "apiVersion: v1\nkind: PersistentVolumeClaim",
            "Cluster/demo/demo": "apiVersion: postgresql.cnpg.io/v1\nkind: Cluster",
            "StatefulSet/demo/demo": "apiVersion: apps/v1\nkind: StatefulSet",
        }
        for i, (key, head) in enumerate(manifests.items()):
            namespace = key.split("/")[1]
            self.write(f"clusters/demo/{i}.yaml",
                       f"{head}\nmetadata:\n  name: demo\n  namespace: {namespace}\n")
        base = self.commit("base")
        self.remove("clusters/demo")
        self.commit()

        code, lines = self.run_script(base)

        flagged = {line.split()[1] for line in lines if line.startswith("Deletes ")}
        self.assertEqual(flagged, set(manifests))
        self.assertEqual(code, 1)

    def test_unguarded_kinds_pass(self):
        # kustomization.yaml is kind Kustomization too, in Kustomize's own group; a CAPI
        # Cluster is not a CNPG Cluster.
        self.write("apps/demo/app/kustomization.yaml",
                   "apiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\n")
        self.write("clusters/demo/cluster.yaml",
                   "apiVersion: cluster.x-k8s.io/v1beta1\nkind: Cluster\nmetadata:\n  name: demo\n")
        self.write("apps/demo/app/configmap.yaml",
                   "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: demo\n")
        self.write("apps/demo/app/readme.txt", "keeps the app folder\n")
        base = self.commit("base")
        self.remove("apps/demo/app/kustomization.yaml")
        self.remove("apps/demo/app/configmap.yaml")
        self.remove("clusters/demo")
        self.commit()

        code, lines = self.run_script(base)

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_missing_base_fails_with_a_hint(self):
        # A shallow CI clone lacks the base commit.
        self.write("apps/demo/app/helmrelease.yaml", HELMRELEASE)
        self.commit("base")
        missing = "0123456789abcdef0123456789abcdef01234567"

        code, lines = self.run_script(missing)

        self.assertEqual(lines, [f"Base revision {missing} is not in this clone; "
                                 "fetch the full history (GIT_DEPTH: 0, fetch-depth: 0)."])
        self.assertEqual(code, 1)

    def test_unreadable_repository_shows_the_git_error(self):
        # In a CI container git can refuse the checkout (dubious ownership); that is
        # not a missing base, so the script passes git's own message on.
        self.write("apps/demo/app/helmrelease.yaml", HELMRELEASE)
        base = self.commit("base")
        os.rename(os.path.join(self.root, ".git"), os.path.join(self.root, "not-git"))

        code, lines = self.run_script(base)

        self.assertEqual(code, 1)
        self.assertTrue(lines[0].startswith(f"git cannot read {self.root}: "), lines)
        self.assertNotIn("is not in this clone", "\n".join(lines))

    def test_removed_app_folder_fails(self):
        # The ResourceSets generate a Kustomization per apps/<app>/{app,controllers,configs}
        # folder, so removing the folder prunes everything the Kustomization applied.
        self.write("apps/demo/app/configmap.yaml", "apiVersion: v1\nkind: ConfigMap\n")
        self.write("apps/demo/controllers/configmap.yaml", "apiVersion: v1\nkind: ConfigMap\n")
        self.write("apps/kept/app/configmap.yaml", "apiVersion: v1\nkind: ConfigMap\n")
        base = self.commit("base")
        self.remove("apps/demo")
        self.commit()

        code, lines = self.run_script(base)

        self.assertEqual(lines, [
            "Removes apps/demo: Flux deletes the Kustomizations generated for "
            "apps/demo/app, apps/demo/controllers" + FOLDER_TAIL,
            "  To allow it, add this trailer to a commit: Allow-Delete: apps/demo",
        ])
        self.assertEqual(code, 1)

    def test_removed_generated_subfolder_fails(self):
        self.write("apps/demo/app/configmap.yaml", "apiVersion: v1\nkind: ConfigMap\n")
        self.write("apps/demo/configs/configmap.yaml", "apiVersion: v1\nkind: ConfigMap\n")
        base = self.commit("base")
        self.remove("apps/demo/configs")
        self.commit()

        code, lines = self.run_script(base)

        self.assertEqual(lines[0], "Removes apps/demo: Flux deletes the Kustomizations generated "
                                   "for apps/demo/configs" + FOLDER_TAIL)
        self.assertEqual(code, 1)

    def test_generated_folders_come_from_the_generators(self):
        # A folder no generator packs has no Kustomization; one a generator packs has.
        self.write("shared/resourcesets/generators/generators.yaml",
                   GENERATORS.replace("{app}/app", "{app}/deploy"))
        self.write("apps/demo/app/configmap.yaml", "apiVersion: v1\nkind: ConfigMap\n")
        self.write("apps/demo/deploy/configmap.yaml", "apiVersion: v1\nkind: ConfigMap\n")
        base = self.commit("base")
        self.remove("apps/demo")
        self.commit()

        code, lines = self.run_script(base)

        self.assertEqual([line for line in lines if line.startswith("Removes ")], [
            "Removes apps/demo: Flux deletes the Kustomizations generated for "
            "apps/demo/deploy" + FOLDER_TAIL,
        ])
        self.assertEqual(code, 1)

    def test_trailer_allows_a_removed_app_folder(self):
        self.write("apps/demo/app/configmap.yaml", "apiVersion: v1\nkind: ConfigMap\n")
        base = self.commit("base")
        self.remove("apps/demo")
        self.commit("chore: retire demo\n\nAllow-Delete: apps/demo")

        code, lines = self.run_script(base)

        self.assertEqual(lines, ["Allowed by trailer: Allow-Delete: apps/demo", PASS])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
