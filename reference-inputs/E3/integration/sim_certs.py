"""Issue short-lived SIM-only certificates accepted by the CPython 3.14 strict client."""
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID

def issue(directory):
    now=datetime.now(timezone.utc)
    pem=serialization.Encoding.PEM
    ca_key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    ca_name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,"SIM-E3-ephemeral-CA")])
    def cert(name,key,ca=False):
        subject=ca_name if ca else x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,name)])
        builder=(x509.CertificateBuilder().subject_name(subject).issuer_name(ca_name)
                 .public_key(key.public_key()).serial_number(x509.random_serial_number())
                 .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(hours=2))
                 .add_extension(x509.BasicConstraints(ca=ca,path_length=0 if ca else None),critical=True)
                 .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),critical=False)
                 .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),critical=False)
                 .add_extension(x509.KeyUsage(digital_signature=not ca,content_commitment=False,key_encipherment=not ca,
                             data_encipherment=False,key_agreement=False,key_cert_sign=ca,crl_sign=ca,
                             encipher_only=False,decipher_only=False),critical=True))
        if not ca:
            purpose=ExtendedKeyUsageOID.SERVER_AUTH if name=="server" else ExtendedKeyUsageOID.CLIENT_AUTH
            builder=builder.add_extension(x509.ExtendedKeyUsage([purpose]),critical=False)
            if name=="server":
                builder=builder.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]),critical=False)
        return builder.sign(ca_key,hashes.SHA256())
    (directory/"ca.pem").write_bytes(cert("ca",ca_key,True).public_bytes(pem))
    for name in ("server","client"):
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        (directory/(name+".pem")).write_bytes(cert(name,key).public_bytes(pem))
        (directory/(name+".key")).write_bytes(key.private_bytes(pem,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
