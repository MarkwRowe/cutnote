"""Windows private edition. Launch from the companion desktop host only."""
import base64, datetime, hashlib, ipaddress, json, os, secrets, ssl, sys, tempfile, threading
from pathlib import Path
from cryptography import x509
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric import ec


from werkzeug.serving import make_server
import studio

def serve():
    import logging
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-datetime.timedelta(minutes=2)).not_valid_after(now+datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),False)
            .sign(key,hashes.SHA256()))
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_3
    password=secrets.token_bytes(32).hex().encode()
    with tempfile.TemporaryDirectory(dir=studio.DATA) as td:
        pem=Path(td)/"identity.pem"
        pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM)+key.private_bytes(
            serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.BestAvailableEncryption(password)))
        ctx.load_cert_chain(str(pem),password=password)
    studio.snapshot()
    server=make_server("127.0.0.1",0,studio.app,threaded=True,ssl_context=ctx)
    studio.HOST=f"127.0.0.1:{server.server_port}"
    studio.URL="https://"+studio.HOST
    if not (sys.stdin.isatty() is False and sys.stdout.isatty() is False):
        server.server_close()
        raise SystemExit("Use the desktop launcher.")
    print(json.dumps(dict(url=studio.URL,token=studio.TOKEN,pin=cert.fingerprint(hashes.SHA256()).hex())),flush=True)
    def monitor():
        sys.stdin.buffer.read(1)
        server.shutdown()
    threading.Thread(target=monitor,daemon=True).start()
    try: server.serve_forever()
    finally: server.server_close()

if __name__=="__main__": serve()
