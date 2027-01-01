"""Fixture tests for scripts/validate-certificates, run through its command line with --root."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

from cacertfixtures import DOD_1, DOD_2, INTERNAL, LEAF, expiring, trusted_ca

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "validate-certificates")
TRUSTED_CA = "shared/resourcesets/trustedca/connected.yaml"
DOD = f"{TRUSTED_CA}: DoD CAs"
INTERNAL_CA = f"{TRUSTED_CA}: Internal CA"


class ValidateCertificates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.write()

    def write(self, dod=DOD_1 + DOD_2, internal=INTERNAL):
        self.write_file(trusted_ca(dod, internal))

    def write_file(self, text):
        full = os.path.join(self.root, TRUSTED_CA)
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

    def test_valid_file_passes(self):
        code, lines = self.run_script()

        self.assertEqual(lines, ["Every trusted-ca ConfigMap holds only valid CA certificates."])
        self.assertEqual(code, 0)

    def test_comments_between_certificates_pass(self):
        self.write("# Test DoD Root CA 1\n" + DOD_1 + "\n# 2\n" + DOD_2)

        self.assertEqual(self.run_script()[0], 0)

    def test_both_internal_cas_during_a_rotation_pass(self):
        self.write(internal=INTERNAL + expiring(INTERNAL, 400))

        self.assertEqual(self.run_script()[0], 0)

    def test_missing_file_fails(self):
        os.remove(os.path.join(self.root, TRUSTED_CA))

        self.assert_fails("No network's CA file in shared/resourcesets/trustedca/")

    def test_every_network_is_checked(self):
        other = os.path.join(self.root, os.path.dirname(TRUSTED_CA), "disconnected.yaml")
        text = trusted_ca(DOD_1, LEAF).replace("trusted-ca-connected", "trusted-ca-disconnected")
        with open(other, "w", encoding="utf-8") as f:
            f.write(text)

        self.assert_fails("shared/resourcesets/trustedca/disconnected.yaml: Internal CA: "
                          "certificate 1: not a CA certificate")

    def test_name_that_does_not_match_the_file_fails(self):
        self.write_file(trusted_ca(DOD_1, INTERNAL).replace("trusted-ca-connected", "trusted-ca"))

        self.assert_fails(f"{TRUSTED_CA}: not named trusted-ca-connected")

    def test_missing_repeated_or_swapped_section_fails(self):
        whole = trusted_ca(DOD_1, INTERNAL)
        dod, internal = "    # == DoD CAs ==\n", "    # == Internal CA ==\n"
        for name, text in (("no DoD", whole.replace(dod, "")),
                           ("no internal", whole.replace(internal, "")),
                           ("repeated", whole.replace(internal, internal * 2)),
                           ("swapped", whole.replace(dod, "@").replace(internal, dod).replace("@", internal))):
            with self.subTest(name):
                self.write_file(text)
                self.assert_fails(f'{TRUSTED_CA}: ca.crt needs the lines "# == DoD CAs ==" and '
                                  '"# == Internal CA ==", once each and in that order')

    def test_empty_section_fails(self):
        self.write(internal="")

        self.assert_fails(f"{INTERNAL_CA}: no certificate")

    def test_certificate_before_the_sections_fails(self):
        self.write_file(trusted_ca(DOD_1, INTERNAL).replace(
            "  ca.crt: |\n", "  ca.crt: |\n" + textwrap.indent(DOD_2, "    ")))

        self.assert_fails(f'{TRUSTED_CA}: ca.crt holds text before "# == DoD CAs =="')

    def test_private_key_fails(self):
        self.write(internal=INTERNAL
                   + "-----BEGIN EC PRIVATE KEY-----\nAAAA\n-----END EC PRIVATE KEY-----\n")

        self.assert_fails(f"{TRUSTED_CA}: holds a private key")

    def test_private_key_outside_the_certificates_key_fails(self):
        self.write_file("# -----BEGIN PRIVATE KEY-----\n" + trusted_ca(DOD_1, INTERNAL))

        self.assert_fails(f"{TRUSTED_CA}: holds a private key")

    def test_certificate_that_is_not_a_ca_fails(self):
        self.write(DOD_1 + LEAF)

        self.assert_fails(f"{DOD}: certificate 2: not a CA certificate")

    def test_broken_certificate_fails(self):
        lines = DOD_1.splitlines(keepends=True)
        self.write("".join(lines[:2] + lines[3:]) + DOD_2)

        code, lines = self.run_script()

        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], rf"^{DOD}: certificate 1: not (a valid certificate|valid base64)$")
        self.assertEqual(code, 1)

    def test_certificate_without_its_end_line_fails(self):
        self.write(DOD_1 + DOD_2.replace("-----END CERTIFICATE-----\n", ""))

        self.assert_fails(f"{DOD}: holds something other than PEM certificates and # comments")

    def test_no_certificate_fails(self):
        self.write("# none\n")

        self.assert_fails(f"{DOD}: no certificate")

    def test_missing_data_key_fails(self):
        self.write_file(trusted_ca(DOD_1, INTERNAL).replace("ca.crt:", "tls.crt:"))

        self.assert_fails(f"{TRUSTED_CA}: no data key ca.crt")

    def test_expired_certificate_fails(self):
        self.write(DOD_1 + expiring(DOD_2, -2))

        code, lines = self.run_script()

        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], rf"^{DOD}: Test DoD Root CA 2: expired on [\d-]+$")
        self.assertEqual(code, 1)

    def test_certificate_near_expiry_fails(self):
        self.write(DOD_1 + expiring(DOD_2, 13))

        code, lines = self.run_script()

        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], rf"^{DOD}: Test DoD Root CA 2: expires on [\d-]+, in less than 14 days$")
        self.assertEqual(code, 1)

    def test_certificate_outside_the_expiry_window_passes(self):
        self.write(DOD_1 + expiring(DOD_2, 15))

        self.assertEqual(self.run_script()[0], 0)

    def test_internal_ca_among_the_dod_certificates_fails(self):
        self.write(DOD_1 + INTERNAL)

        self.assert_fails(f"{DOD}: Test Internal CA is the internal CA; "
                          "it belongs only in the Internal CA section")

    def test_unparseable_yaml_fails(self):
        self.write_file("data:\n  ca.crt: [x\n")

        code, lines = self.run_script()

        self.assertRegex(lines[0], rf"^Cannot parse YAML: {TRUSTED_CA}: ")
        self.assertEqual(lines[1:], [f"{TRUSTED_CA}: not valid YAML"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
