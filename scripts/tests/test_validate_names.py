"""Fixture tests for scripts/validate-names, run through its command line with --root."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "validate-names")

CONFIGMAP = """
apiVersion: v1
kind: ConfigMap
metadata:
  name: demo
"""

PASS = "Every file and folder name follows the naming rules."


class ValidateNames(unittest.TestCase):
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
        self.write("apps/demo/configmap.yaml", CONFIGMAP)
        # Root files, dot folders and the skip folders follow their own names.
        self.write("README.md", "# Demo\n")
        self.write(".gitlab-ci.yml", "stages: [validate]\n")
        self.write(".github/workflows/Validate.yml", "on: push\n")
        self.write("docs/ADR.md", "# ADR\n")

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_uppercase_name_fails(self):
        self.write("apps/Demo/configmap.yaml", CONFIGMAP)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Not lowercase: apps/Demo"])
        self.assertEqual(code, 1)

    def test_yml_extension_fails(self):
        self.write("apps/demo/configmap.yml", CONFIGMAP)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Not .yaml: apps/demo/configmap.yml"])
        self.assertEqual(code, 1)

    def test_two_manifests_in_one_file_fail(self):
        self.write("apps/demo/configmap.yaml", CONFIGMAP + "---\n" + CONFIGMAP)

        code, lines = self.run_script()

        self.assertEqual(lines, ["More than one YAML document: apps/demo/configmap.yaml"])
        self.assertEqual(code, 1)

    def test_empty_trailing_document_passes(self):
        # Regression for 4bd8381: a trailing "---" counted as a second document.
        self.write("apps/demo/configmap.yaml", CONFIGMAP + "---\n")
        self.write("apps/demo/service.yaml", CONFIGMAP + "---\n# kept for the next manifest\n")

        code, lines = self.run_script()

        self.assertEqual(lines, [PASS])
        self.assertEqual(code, 0)

    def test_vendored_glob_does_not_match_another_folder(self):
        # Regression for 94d72da: "apps/sso/controllers/crds/*.yml" matched across folders.
        self.write("apps/sso/controllers/crds/keycloak.yml", CONFIGMAP)
        self.write("apps/sso/controllers/crds/extra/keycloak.yml", CONFIGMAP)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Not .yaml: apps/sso/controllers/crds/extra/keycloak.yml"])
        self.assertEqual(code, 1)

    def test_unparseable_yaml_reported_on_one_line(self):
        # Regression for 18ef88a: unparseable YAML raised a traceback.
        self.write("apps/demo/broken.yaml", "metadata:\n  name: [demo\n")

        code, lines = self.run_script()

        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], r"^Cannot parse YAML: apps/demo/broken\.yaml: .+ \(line \d+, column \d+\)$")
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
