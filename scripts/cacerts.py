"""The CA certificate files of the trusted-ca Bundle: where they are, and how to read them.

update-dodca writes one of them and validate-certificates checks both, so they share what
counts as a valid CA certificate and the expiry window. Certificates are parsed with Python's
ssl module, because the CI image has neither an openssl binary nor the cryptography package.
"""
import collections
import ssl
import time

DOD_CA = "apps/trust-manager/configs/dodca.yaml"
INTERNAL_CA = "apps/trust-manager/configs/internalca.yaml"
KEY = "ca.crt"

# validate-certificates fails on a certificate with fewer days left, and update-dodca leaves it
# out, so a fresh dodca.yaml always passes. Short on purpose: a DoD release can hold a CA that
# expires within weeks, and until then the certificates it issued are in use.
EXPIRY_DAYS = 14

Certificate = collections.namedtuple("Certificate", "name expires days_left der")


def read_certificate(der):
    """Return the Certificate in der. Raise ValueError when it is not one valid CA certificate."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        context.load_verify_locations(cadata=der)
    except ssl.SSLError:
        raise ValueError("not a valid certificate") from None
    # The store holds every certificate, get_ca_certs() only those that are CAs.
    if context.cert_store_stats()["x509"] != 1:
        raise ValueError("not a single certificate")
    if not context.get_ca_certs():
        raise ValueError("not a CA certificate")
    fields = context.get_ca_certs()[0]
    subject = [pair for rdn in fields["subject"] for pair in rdn]
    name = dict(subject).get("commonName") or ", ".join(value for _, value in subject)
    expires = ssl.cert_time_to_seconds(fields["notAfter"])
    return Certificate(name, time.strftime("%Y-%m-%d", time.gmtime(expires)),
                       (expires - time.time()) / 86400, der)
