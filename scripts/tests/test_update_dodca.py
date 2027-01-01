"""Fixture tests for scripts/update-dodca, run through its command line with --root."""
import base64
import os
import ssl
import subprocess
import sys
import tempfile
import unittest

import yaml

from cacertfixtures import DOD_1, DOD_2, INTERNAL, LEAF, expiring, trusted_ca

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(SCRIPTS, "update-dodca")
TRUSTED_CA = "shared/resourcesets/trustedca.yaml"
DOD_MARKER = "# == DoD CAs ==\n"
INTERNAL_MARKER = "# == Internal CA ==\n"


def element(tag, *contents):
    """Return one DER element."""
    content = b"".join(contents)
    size = len(content)
    if size < 128:
        return bytes([tag, size]) + content
    length = size.to_bytes((size.bit_length() + 7) // 8, "big")
    return bytes([tag, 0x80 | len(length)]) + length + content


def pkcs7(*pems):
    """Return a certificates-only PKCS#7 SignedData file, as openssl crl2pkcs7 -nocrl makes it."""
    signed_data = element(
        0x30,
        element(0x02, b"\x01"),
        element(0x31),
        element(0x30, element(0x06, bytes.fromhex("2a864886f70d010701"))),
        element(0xA0, *(ssl.PEM_cert_to_DER_cert(pem) for pem in pems)),
        element(0x31))
    return element(0x30, element(0x06, bytes.fromhex("2a864886f70d010702")),
                   element(0xA0, signed_data))


class UpdateDodCa(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        os.makedirs(os.path.join(self.root, os.path.dirname(TRUSTED_CA)))
        self.write(TRUSTED_CA, trusted_ca(DOD_1, INTERNAL).encode())

    def write(self, path, data):
        with open(os.path.join(self.root, path), "wb") as f:
            f.write(data)

    def read(self, path):
        with open(os.path.join(self.root, path), "rb") as f:
            return f.read()

    def run_script(self, *releases):
        """Run update-dodca on releases, each the bytes of a .p7b file: release.p7b, then
        release2.p7b and so on."""
        names = [f"release{number if number > 1 else ''}.p7b"
                 for number in range(1, len(releases) + 1)]
        for name, release in zip(names, releases):
            self.write(name, release)
        paths = [os.path.join(self.root, name) for name in names]
        result = subprocess.run([sys.executable, SCRIPT, *paths, "--root", self.root],
                                capture_output=True, text=True)
        self.assertEqual(result.stderr, "")
        return result.returncode, result.stdout.replace(self.root + os.sep, "").splitlines()

    def written(self):
        """Return the DoD section's certificates as PEM, without the comments."""
        text = yaml.safe_load(self.read(TRUSTED_CA))["data"]["ca.crt"]
        section = text.split(DOD_MARKER)[1].split(INTERNAL_MARKER)[0]
        return "".join(line for line in section.splitlines(keepends=True)
                       if not line.startswith("#"))

    def test_der_release_replaces_the_certificates(self):
        code, lines = self.run_script(pkcs7(DOD_2, DOD_1))

        self.assertEqual(lines, [f"Wrote the DoD section of {TRUSTED_CA}: 2 certificates."])
        self.assertEqual(code, 0)
        self.assertEqual(self.written(), DOD_2 + DOD_1)
        self.assertIn(b"    # Test DoD Root CA 2, expires 2126-", self.read(TRUSTED_CA))
        self.assertIn(b"    # Release file: release.p7b\n", self.read(TRUSTED_CA))

    def test_several_releases_share_the_section(self):
        code, lines = self.run_script(pkcs7(DOD_1), pkcs7(DOD_1, DOD_2))

        self.assertEqual(lines, [f"Wrote the DoD section of {TRUSTED_CA}: 2 certificates."])
        self.assertEqual(code, 0)
        self.assertEqual(self.written(), DOD_1 + DOD_2)
        text = self.read(TRUSTED_CA).decode()
        self.assertLess(text.index("# Release file: release.p7b"), text.index("# Test DoD Root CA 1"))
        self.assertLess(text.index("# Release file: release2.p7b"), text.index("# Test DoD Root CA 2"))

    def test_one_broken_release_writes_nothing(self):
        before = self.read(TRUSTED_CA)

        code, lines = self.run_script(pkcs7(DOD_2), b"not a release")

        self.assertEqual(lines, ["Not a PKCS#7 certificate file: release2.p7b"])
        self.assertEqual(code, 1)
        self.assertEqual(self.read(TRUSTED_CA), before)

    def test_pem_release(self):
        pem = (b"-----BEGIN PKCS7-----\n" + base64.encodebytes(pkcs7(DOD_2))
               + b"-----END PKCS7-----\n")

        code, _ = self.run_script(pem)

        self.assertEqual(code, 0)
        self.assertEqual(self.written(), DOD_2)

    def test_the_rest_of_the_file_is_not_touched(self):
        before = self.read(TRUSTED_CA).decode()

        self.run_script(pkcs7(DOD_2))

        after = self.read(TRUSTED_CA).decode()
        self.assertEqual(after.split(DOD_MARKER)[0], before.split(DOD_MARKER)[0])
        self.assertEqual(after.split(INTERNAL_MARKER)[1], before.split(INTERNAL_MARKER)[1])

    def test_running_twice_changes_nothing(self):
        self.run_script(pkcs7(DOD_2))
        once = self.read(TRUSTED_CA)

        self.run_script(pkcs7(DOD_2))

        self.assertEqual(self.read(TRUSTED_CA), once)

    def test_file_without_a_section_stops_the_run(self):
        self.write(TRUSTED_CA, trusted_ca(DOD_1, INTERNAL).replace(INTERNAL_MARKER, "#\n").encode())

        self.assert_writes_nothing(
            pkcs7(DOD_2), f'{TRUSTED_CA}: needs the lines "# == DoD CAs ==" and '
            '"# == Internal CA ==", once each and in that order')

    def test_missing_file_stops_the_run(self):
        os.remove(os.path.join(self.root, TRUSTED_CA))

        code, lines = self.run_script(pkcs7(DOD_2))

        self.assertEqual(lines, [f"Cannot read {TRUSTED_CA}: No such file or directory"])
        self.assertEqual(code, 1)

    def test_result_passes_validate_certificates(self):
        self.run_script(pkcs7(DOD_1, expiring(DOD_2, 13)))

        result = subprocess.run([sys.executable, os.path.join(SCRIPTS, "validate-certificates"),
                                 "--root", self.root], capture_output=True, text=True)

        self.assertEqual(result.returncode, 0, result.stdout)

    def test_expired_and_expiring_certificates_are_left_out(self):
        code, lines = self.run_script(pkcs7(expiring(DOD_1, -2), expiring(INTERNAL, 13), DOD_2))

        self.assertEqual(len(lines), 3, lines)
        self.assertRegex(lines[0], r"^Left out, expired or about to: Test DoD Root CA 1 \([\d-]+\)$")
        self.assertRegex(lines[1], r"^Left out, expired or about to: Test Internal CA \([\d-]+\)$")
        self.assertEqual(code, 0)
        self.assertEqual(self.written(), DOD_2)

    def test_repeated_certificate_is_written_once(self):
        self.run_script(pkcs7(DOD_2, DOD_2))

        self.assertEqual(self.written(), DOD_2)

    def assert_writes_nothing(self, release, *expected):
        before = self.read(TRUSTED_CA)
        code, lines = self.run_script(release)
        self.assertEqual(lines, list(expected))
        self.assertEqual(code, 1)
        self.assertEqual(self.read(TRUSTED_CA), before)

    def test_certificate_that_is_not_a_ca_stops_the_run(self):
        self.assert_writes_nothing(pkcs7(DOD_2, LEAF),
                                   "release.p7b: certificate 2: not a CA certificate")

    def test_file_that_is_not_pkcs7(self):
        for name, release in (("text", b"hello"), ("empty", b""), ("certificate", DOD_1.encode()),
                              ("der certificate", ssl.PEM_cert_to_DER_cert(DOD_1)),
                              ("cut short", pkcs7(DOD_1)[:-20])):
            with self.subTest(name):
                self.assert_writes_nothing(release, "Not a PKCS#7 certificate file: release.p7b")

    def test_release_without_certificates(self):
        self.assert_writes_nothing(pkcs7(), "No certificate to write in release.p7b")


if __name__ == "__main__":
    unittest.main()
