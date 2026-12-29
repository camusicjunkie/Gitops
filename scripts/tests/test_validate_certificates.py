"""Fixture tests for scripts/validate-certificates, run through its command line with --root."""
import os
import subprocess
import sys
import tempfile
import unittest

from cacertfixtures import DOD_1, DOD_2, INTERNAL, LEAF, configmap, expiring

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "validate-certificates")
DOD_CA = "apps/trust-manager/configs/dodca.yaml"
INTERNAL_CA = "apps/trust-manager/configs/internalca.yaml"


class ValidateCertificates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.write(DOD_CA, configmap("dod-ca", DOD_1, DOD_2))
        self.write(INTERNAL_CA, configmap("internal-ca", INTERNAL))

    def write(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)

    def run_script(self):
        result = subprocess.run([sys.executable, SCRIPT, "--root", self.root],
                                capture_output=True, text=True)
        return result.returncode, result.stdout.splitlines()

    def assert_fails(self, *expected):
        code, lines = self.run_script()
        self.assertEqual(lines, list(expected))
        self.assertEqual(code, 1)

    def test_valid_sources_pass(self):
        code, lines = self.run_script()

        self.assertEqual(lines, ["The trusted-ca sources hold only valid CA certificates."])
        self.assertEqual(code, 0)

    def test_comments_between_certificates_pass(self):
        self.write(DOD_CA, configmap("dod-ca", "# Test DoD Root CA 1\n", DOD_1, "\n# 2\n", DOD_2))

        self.assertEqual(self.run_script()[0], 0)

    def test_both_internal_cas_during_a_rotation_pass(self):
        self.write(INTERNAL_CA, configmap("internal-ca", INTERNAL, expiring(INTERNAL, 400)))

        self.assertEqual(self.run_script()[0], 0)

    def test_missing_file_fails(self):
        for path in (DOD_CA, INTERNAL_CA):
            with self.subTest(path):
                self.setUp()
                os.remove(os.path.join(self.root, path))
                self.assert_fails(f"{path}: missing")

    def test_private_key_fails(self):
        key = "-----BEGIN EC PRIVATE KEY-----\nAAAA\n-----END EC PRIVATE KEY-----\n"
        self.write(INTERNAL_CA, configmap("internal-ca", INTERNAL, key))

        self.assert_fails(f"{INTERNAL_CA}: holds a private key")

    def test_private_key_outside_the_certificates_key_fails(self):
        self.write(INTERNAL_CA, "# -----BEGIN PRIVATE KEY-----\n" + configmap("internal-ca", INTERNAL))

        self.assert_fails(f"{INTERNAL_CA}: holds a private key")

    def test_certificate_that_is_not_a_ca_fails(self):
        self.write(DOD_CA, configmap("dod-ca", DOD_1, LEAF))

        self.assert_fails(f"{DOD_CA}: certificate 2: not a CA certificate")

    def test_broken_certificate_fails(self):
        lines = DOD_1.splitlines(keepends=True)
        self.write(DOD_CA, configmap("dod-ca", "".join(lines[:2] + lines[3:]), DOD_2))

        code, lines = self.run_script()

        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], rf"^{DOD_CA}: certificate 1: not (a valid certificate|valid base64)$")
        self.assertEqual(code, 1)

    def test_certificate_without_its_end_line_fails(self):
        self.write(DOD_CA, configmap("dod-ca", DOD_1, DOD_2.replace("-----END CERTIFICATE-----\n", "")))

        self.assert_fails(f"{DOD_CA}: holds something other than PEM certificates and # comments")

    def test_no_certificate_fails(self):
        self.write(DOD_CA, configmap("dod-ca", "# none\n"))

        self.assert_fails(f"{DOD_CA}: no certificate")

    def test_missing_data_key_fails(self):
        self.write(DOD_CA, configmap("dod-ca", DOD_1).replace("ca.crt:", "tls.crt:"))

        self.assert_fails(f"{DOD_CA}: no data key ca.crt")

    def test_expired_certificate_fails(self):
        self.write(DOD_CA, configmap("dod-ca", DOD_1, expiring(DOD_2, -2)))

        code, lines = self.run_script()

        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], rf"^{DOD_CA}: Test DoD Root CA 2: expired on [\d-]+$")
        self.assertEqual(code, 1)

    def test_certificate_near_expiry_fails(self):
        self.write(DOD_CA, configmap("dod-ca", DOD_1, expiring(DOD_2, 13)))

        code, lines = self.run_script()

        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], rf"^{DOD_CA}: Test DoD Root CA 2: expires on [\d-]+, in less than 14 days$")
        self.assertEqual(code, 1)

    def test_certificate_outside_the_expiry_window_passes(self):
        self.write(DOD_CA, configmap("dod-ca", DOD_1, expiring(DOD_2, 15)))

        self.assertEqual(self.run_script()[0], 0)

    def test_internal_ca_among_the_dod_certificates_fails(self):
        self.write(DOD_CA, configmap("dod-ca", DOD_1, INTERNAL))

        self.assert_fails(f"{DOD_CA}: Test Internal CA is the internal CA; it belongs only in {INTERNAL_CA}")

    def test_unparseable_yaml_fails(self):
        self.write(DOD_CA, "data:\n  ca.crt: [x\n")

        code, lines = self.run_script()

        self.assertRegex(lines[0], rf"^Cannot parse YAML: {DOD_CA}: ")
        self.assertEqual(lines[1:], [f"{DOD_CA}: not valid YAML"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
