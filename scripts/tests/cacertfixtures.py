"""Test CA certificates for the validate-certificates and update-dodca tests, and the files
built from them. The certificates' private keys were discarded.
"""
import re
import ssl
import textwrap
import time

DOD_1 = """\
-----BEGIN CERTIFICATE-----
MIIBgDCCASagAwIBAgIUOJflAs4f0v2MP6Bxe1lmCZO1HSEwCgYIKoZIzj0EAwIw
HTEbMBkGA1UEAwwSVGVzdCBEb0QgUm9vdCBDQSAxMCAXDTI2MTIyOTA2MDY0MFoY
DzIxMjYxMjA1MDYwNjQwWjAdMRswGQYDVQQDDBJUZXN0IERvRCBSb290IENBIDEw
WTATBgcqhkjOPQIBBggqhkjOPQMBBwNCAAQnWuCj/F6wWJVLI8+3bQI/64fbN8f8
0+FCu9J3opv4nt/i3czQW3HfXSDPgpasIdNfc0HenTOE+AhWU60u8T15o0IwQDAd
BgNVHQ4EFgQU0/AUhwGm5PEyxWSIirIWNct2fhkwDwYDVR0TAQH/BAUwAwEB/zAO
BgNVHQ8BAf8EBAMCAQYwCgYIKoZIzj0EAwIDSAAwRQIhAPtIKcDlnoeRs2IYMjcZ
UKwPlh/7GH7KidYZBQpeEqyAAiBXu39t8hLIdG0i6GSkrk9MidkZSjHqPZER+hxS
0V0C+w==
-----END CERTIFICATE-----
"""

DOD_2 = """\
-----BEGIN CERTIFICATE-----
MIIBgDCCASagAwIBAgIUWpIJ2SymModfeHZddOMMUYGRcGQwCgYIKoZIzj0EAwIw
HTEbMBkGA1UEAwwSVGVzdCBEb0QgUm9vdCBDQSAyMCAXDTI2MTIyOTA2MDY0MFoY
DzIxMjYxMjA1MDYwNjQwWjAdMRswGQYDVQQDDBJUZXN0IERvRCBSb290IENBIDIw
WTATBgcqhkjOPQIBBggqhkjOPQMBBwNCAAQpr3KuiJ2h6Dox6qfuhU6tkcAryMIo
LTo8/978d6wr9yohPtlo0ZTIO3g0m+rFXPXO2asit6p/HvaRtJLh7A+Zo0IwQDAd
BgNVHQ4EFgQU/2AkTnE8XhpEkLJI7cu6U+ofPMgwDwYDVR0TAQH/BAUwAwEB/zAO
BgNVHQ8BAf8EBAMCAQYwCgYIKoZIzj0EAwIDSAAwRQIhAJYfGNyPnITLhyzWZ3Wc
zU5v7elUfBV8OY0yLr7MfbkCAiBdJ8jvj+LvL+t3pAf6wsOtykRgkQxQMhgZ0NYv
KWTEFA==
-----END CERTIFICATE-----
"""

INTERNAL = """\
-----BEGIN CERTIFICATE-----
MIIBfDCCASKgAwIBAgIUQuRum9kYePpW5QcvjRClpBex7wAwCgYIKoZIzj0EAwIw
GzEZMBcGA1UEAwwQVGVzdCBJbnRlcm5hbCBDQTAgFw0yNjEyMjkwNjA2NDBaGA8y
MTI2MTIwNTA2MDY0MFowGzEZMBcGA1UEAwwQVGVzdCBJbnRlcm5hbCBDQTBZMBMG
ByqGSM49AgEGCCqGSM49AwEHA0IABMizrpUuo/6GTcSd7Zyq0HD4FutJbs08qyYE
+yqW14DLkagnW9bQlQEmNbIXZZReOrR1tWJ1/i0+9G77oIN00NijQjBAMB0GA1Ud
DgQWBBT6OnT4P/ui6JMnB4/Ow/GzNn7rZjAPBgNVHRMBAf8EBTADAQH/MA4GA1Ud
DwEB/wQEAwIBBjAKBggqhkjOPQQDAgNIADBFAiAD39TT4nXGyYvdYOUwK2YejO/r
xKml62sS1kAO8cgGCgIhAM26T4gK0GT6lgPfT08n/mzlLXx9nEWnBibV5zjCfSu/
-----END CERTIFICATE-----
"""

LEAF = """\
-----BEGIN CERTIFICATE-----
MIIBWzCCAQGgAwIBAgIUYqDamk68RPryn5dnKnOSLKVHOmEwCgYIKoZIzj0EAwIw
FDESMBAGA1UEAwwJVGVzdCBMZWFmMCAXDTI2MTIyOTA2MDY0MFoYDzIxMjYxMjA1
MDYwNjQwWjAUMRIwEAYDVQQDDAlUZXN0IExlYWYwWTATBgcqhkjOPQIBBggqhkjO
PQMBBwNCAATPMr/GWwzV70Ac5ctCboB8RPsJiAFpNUBY85WPjsQWBi4lcr/J1OxN
xmekSAUNDhQach3lyjiXvs3LKiQKZtWzoy8wLTAdBgNVHQ4EFgQUOlNEk0eCPX5s
Y4I6epBb1sd9DFEwDAYDVR0TAQH/BAIwADAKBggqhkjOPQQDAgNIADBFAiEAiEqI
w5b8Dh6wXfrurws1KpGoBd2V8SAXJPnGMSQX0QECIDY11aIAnRRbUoDV7go7+4gp
Aiv0W/vnHAAoUduHgyC9
-----END CERTIFICATE-----
"""


def expiring(pem, days):
    """Return pem with its expiry date moved to days from now. Its signature no longer matches,
    which nothing here checks."""
    der = ssl.PEM_cert_to_DER_cert(pem)
    expires = time.strftime("%Y%m%d%H%M%SZ", time.gmtime(time.time() + days * 86400))
    moved, count = re.subn(rb"2126\d{10}Z", expires.encode(), der)
    assert count == 1, "the fixture's expiry date was not found"
    return ssl.DER_cert_to_PEM_cert(moved)


def trusted_ca(dod, internal):
    """Return network connected's trusted-ca ConfigMap holding the text of its two sections."""
    return ("# Kept by update-dodca.\napiVersion: v1\nkind: ConfigMap\nmetadata:\n"
            "  name: trusted-ca-connected\n  namespace: flux-system\ndata:\n  ca.crt: |\n"
            + textwrap.indent(f"# == DoD CAs ==\n{dod}# == Internal CA ==\n{internal}", "    "))
