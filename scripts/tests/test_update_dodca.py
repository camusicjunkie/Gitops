"""Fixture tests for scripts/update-dodca, run through its command line with --root."""
import base64
import os
import ssl
import subprocess
import sys
import tempfile
import unittest

import yaml

from cacertfixtures import DOD_1, DOD_2, INTERNAL, LEAF, configmap, expiring

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(SCRIPTS, "update-dodca")
DOD_CA = "apps/trust-manager/configs/dodca.yaml"
INTERNAL_CA = "apps/trust-manager/configs/internalca.yaml"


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
        os.makedirs(os.path.join(self.root, os.path.dirname(DOD_CA)))
        self.write(DOD_CA, configmap("dod-ca", DOD_1).encode())
        self.write(INTERNAL_CA, configmap("internal-ca", INTERNAL).encode())

    def write(self, path, data):
        with open(os.path.join(self.root, path), "wb") as f:
            f.write(data)

    def read(self, path):
        with open(os.path.join(self.root, path), "rb") as f:
            return f.read()

    def run_script(self, release):
        """Run update-dodca on release, the bytes of a .p7b file."""
        path = os.path.join(self.root, "release.p7b")
        self.write("release.p7b", release)
        result = subprocess.run([sys.executable, SCRIPT, path, "--root", self.root],
                                capture_output=True, text=True)
        self.assertEqual(result.stderr, "")
        return result.returncode, result.stdout.replace(path, "release.p7b").splitlines()

    def written(self):
        """Return dodca.yaml's certificates as PEM, without the comments."""
        doc = yaml.safe_load(self.read(DOD_CA))
        self.assertEqual(doc["metadata"], {"name": "dod-ca", "namespace": "trust-manager"})
        return "".join(line for line in doc["data"]["ca.crt"].splitlines(keepends=True)
                       if not line.startswith("#"))

    def test_der_release_replaces_the_certificates(self):
        code, lines = self.run_script(pkcs7(DOD_2, DOD_1))

        self.assertEqual(lines, [f"Wrote {DOD_CA}: 2 certificates."])
        self.assertEqual(code, 0)
        self.assertEqual(self.written(), DOD_2 + DOD_1)
        self.assertIn(b"    # Test DoD Root CA 2, expires 2126-", self.read(DOD_CA))
        self.assertIn(b"# Release file: release.p7b\n", self.read(DOD_CA))

    def test_pem_release(self):
        pem = (b"-----BEGIN PKCS7-----\n" + base64.encodebytes(pkcs7(DOD_2))
               + b"-----END PKCS7-----\n")

        code, _ = self.run_script(pem)

        self.assertEqual(code, 0)
        self.assertEqual(self.written(), DOD_2)

    def test_internal_ca_is_not_touched(self):
        before = self.read(INTERNAL_CA)

        self.run_script(pkcs7(DOD_2))

        self.assertEqual(self.read(INTERNAL_CA), before)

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
        before = self.read(DOD_CA)
        code, lines = self.run_script(release)
        self.assertEqual(lines, list(expected))
        self.assertEqual(code, 1)
        self.assertEqual(self.read(DOD_CA), before)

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
