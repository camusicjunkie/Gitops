"""Fixture tests for scripts/validate-secrets, run through its command line with --root."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "validate-secrets")

SOPS_CONFIG = r"""
creation_rules:
  - path_regex: '(^|[\\/])(secret|secrets[\\/][^\\/]+)\.ya?ml$'
    encrypted_regex: ^(data|stringData)$
    age: age1test
"""

ENCRYPTED_SECRET = """
apiVersion: v1
kind: Secret
metadata:
  name: app
stringData:
  password: ENC[AES256_GCM,data:abc,type:str]
sops:
  version: 3.13.3
"""

PLAIN_SECRET = """
apiVersion: v1
kind: Secret
metadata:
  name: app
stringData:
  password: hunter2
"""


class ValidateSecrets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.write(".sops.yaml", SOPS_CONFIG)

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
        self.write("apps/demo/secret.yaml", ENCRYPTED_SECRET)
        self.write("apps/demo/configmap.yaml", "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: demo\n")

        code, lines = self.run_script()

        self.assertEqual(lines, ["Every Secret is SOPS-encrypted and matched by .sops.yaml."])
        self.assertEqual(code, 0)

    def test_unencrypted_secret_fails(self):
        self.write("apps/demo/secret.yaml", PLAIN_SECRET)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Not SOPS-encrypted: apps/demo/secret.yaml"])
        self.assertEqual(code, 1)

    def test_secret_at_unmatched_path_fails(self):
        self.write("apps/demo/credentials.yaml", ENCRYPTED_SECRET)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Not matched by a .sops.yaml path_regex: apps/demo/credentials.yaml"])
        self.assertEqual(code, 1)

    def test_second_secret_unencrypted_fails(self):
        # Regression for ee85049: only the first Secret in a file was checked.
        self.write("apps/demo/secrets/app.yaml", ENCRYPTED_SECRET + "---\n" + PLAIN_SECRET)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Not SOPS-encrypted: apps/demo/secrets/app.yaml"])
        self.assertEqual(code, 1)

    def test_unparseable_yaml_reported_on_one_line(self):
        # Regression for 18ef88a: unparseable YAML raised a traceback.
        self.write("apps/demo/broken.yaml", "metadata:\n  name: [demo\n")

        code, lines = self.run_script()

        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], r"^Cannot parse YAML: apps/demo/broken\.yaml: .+ \(line \d+, column \d+\)$")
        self.assertEqual(code, 1)

    def test_service_account_token_secret_is_exempt(self):
        # Under bootstrap/ on purpose: validate-secrets walks it, unlike the naming checks.
        self.write("bootstrap/supervisor/token.yaml", """
            apiVersion: v1
            kind: Secret
            metadata:
              name: supervisor
              annotations:
                kubernetes.io/service-account.name: supervisor
            type: kubernetes.io/service-account-token
            """)

        code, lines = self.run_script()

        self.assertEqual(lines, ["Every Secret is SOPS-encrypted and matched by .sops.yaml."])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
