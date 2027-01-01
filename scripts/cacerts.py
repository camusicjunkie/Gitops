"""The trusted-ca ConfigMaps: where they are, their two sections, and how to read their certificates.

update-dodca rewrites one section and validate-certificates checks both, so they share the
section markers, what counts as a valid CA certificate, and the expiry window. Certificates are parsed with Python's
ssl module, because the CI image has neither an openssl binary nor the cryptography package.
"""
import collections
import ssl
import time

# One file per network, named after the <network> part of its cluster names, holding
# ConfigMap trusted-ca-<network>.
TRUSTED_CA = "shared/resourcesets/trustedca"
KEY = "ca.crt"
# The comment line that opens each section of ca.crt, in this order.
DOD_MARKER = "# == DoD CAs =="
INTERNAL_MARKER = "# == Internal CA =="

# validate-certificates fails on a certificate with fewer days left, and update-dodca leaves it
# out, so a fresh DoD section always passes. Short on purpose: a DoD release can hold a CA that
# expires within weeks, and until then the certificates it issued are in use.
EXPIRY_DAYS = 14

Certificate = collections.namedtuple("Certificate", "name expires days_left der")


def split_sections(text):
    """Return text in three parts: up to and including the DoD marker line, the DoD section,
    and the rest from the internal CA's marker line on. Indentation is ignored, so text is the
    YAML file or the value of ca.crt. Raise ValueError when a marker is missing, repeated or
    out of order."""
    lines = text.splitlines(keepends=True)
    found = [(number, line.strip()) for number, line in enumerate(lines)
             if line.strip() in (DOD_MARKER, INTERNAL_MARKER)]
    if [marker for _, marker in found] != [DOD_MARKER, INTERNAL_MARKER]:
        raise ValueError(f'needs the lines "{DOD_MARKER}" and "{INTERNAL_MARKER}", '
                         "once each and in that order")
    dod, internal = found[0][0], found[1][0]
    return "".join(lines[:dod + 1]), "".join(lines[dod + 1:internal]), "".join(lines[internal:])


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
