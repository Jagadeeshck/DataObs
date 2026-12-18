"""The run CA and leaf certificates must verify under Python 3.13's default VERIFY_X509_STRICT."""

from __future__ import annotations

import re
import socket
import ssl
import subprocess
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts/platform_certification"
LEAF_SCRIPTS = ("start_elasticsearch.sh", "start_keycloak.sh", "restore_drill.sh")


def _printf_ext(text: str, target: str) -> str:
    match = re.search(r"printf '([^']+)'[^\n>]*>\"\$tls/" + re.escape(target) + '"', text)
    assert match, f"no printf for {target}"
    return match.group(1).replace("\\n", "\n")


def _openssl(*args: str) -> None:
    subprocess.run(["openssl", *args], check=True, capture_output=True)


def _issue_chain(tmp: Path, leaf_ext: str) -> None:
    es = (SCRIPTS / "start_elasticsearch.sh").read_text()
    (tmp / "ca.ext").write_text(_printf_ext(es, "ca.ext"))
    _openssl(
        "req",
        "-new",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        f"{tmp}/ca.key",
        "-out",
        f"{tmp}/ca.csr",
        "-subj",
        "/CN=t-ca",
    )
    _openssl(
        "x509", "-req", "-in", f"{tmp}/ca.csr", "-signkey", f"{tmp}/ca.key", "-out", f"{tmp}/ca.crt",
        "-days", "2", "-extfile", f"{tmp}/ca.ext",
    )  # fmt: skip
    (tmp / "leaf.ext").write_text(leaf_ext % "127.0.0.1")
    _openssl(
        "req",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        f"{tmp}/leaf.key",
        "-out",
        f"{tmp}/leaf.csr",
        "-subj",
        "/CN=t",
    )
    _openssl(
        "x509", "-req", "-in", f"{tmp}/leaf.csr", "-CA", f"{tmp}/ca.crt", "-CAkey", f"{tmp}/ca.key",
        "-CAcreateserial", "-out", f"{tmp}/leaf.crt", "-days", "2", "-extfile", f"{tmp}/leaf.ext",
    )  # fmt: skip


def _strict_handshake(tmp: Path) -> None:
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(tmp / "leaf.crt", tmp / "leaf.key")
    client_ctx = ssl.create_default_context(cafile=str(tmp / "ca.crt"))
    client_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    client_ctx.verify_flags |= ssl.VERIFY_X509_STRICT | ssl.VERIFY_X509_PARTIAL_CHAIN
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]

        def serve() -> None:
            conn, _ = listener.accept()
            try:
                with server_ctx.wrap_socket(conn, server_side=True):
                    pass
            except (ssl.SSLError, OSError):
                pass

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        with socket.create_connection(("127.0.0.1", port)) as raw:
            with client_ctx.wrap_socket(raw, server_hostname="127.0.0.1"):
                pass
        thread.join(5)


def test_ca_and_leaf_extensions_are_declared_for_strict_verification():
    es = (SCRIPTS / "start_elasticsearch.sh").read_text()
    ca = _printf_ext(es, "ca.ext")
    assert "basicConstraints=critical,CA:TRUE" in ca and "keyUsage=critical,keyCertSign,cRLSign" in ca
    assert "subjectKeyIdentifier=hash" in ca
    for script in LEAF_SCRIPTS:
        for line in re.findall(r"printf '(subjectAltName=[^']+)'", (SCRIPTS / script).read_text()):
            assert "keyUsage=critical,digitalSignature,keyEncipherment" in line, script
            assert "authorityKeyIdentifier=keyid,issuer" in line, script


def test_every_leaf_issued_by_the_run_ca_verifies_under_x509_strict(tmp_path):
    for script in LEAF_SCRIPTS:
        leaf_ext = re.search(r"printf '(subjectAltName=[^']+)'", (SCRIPTS / script).read_text()).group(1)
        work = tmp_path / script
        work.mkdir()
        _issue_chain(work, leaf_ext.replace("\\n", "\n"))
        _strict_handshake(work)


def test_harness_is_strict_a_ca_without_key_usage_is_rejected(tmp_path):
    leaf_ext = re.search(r"printf '(subjectAltName=[^']+)'", (SCRIPTS / "start_elasticsearch.sh").read_text()).group(1)
    _issue_chain(tmp_path, leaf_ext.replace("\\n", "\n"))
    # Re-issue the chain from a bare 'req -x509' CA (no keyUsage), as the script did before.
    _openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{tmp_path}/ca.key", "-out", f"{tmp_path}/ca.crt",
             "-days", "2", "-subj", "/CN=bare-ca")  # fmt: skip
    _openssl(
        "x509", "-req", "-in", f"{tmp_path}/leaf.csr", "-CA", f"{tmp_path}/ca.crt", "-CAkey", f"{tmp_path}/ca.key",
        "-CAcreateserial", "-out", f"{tmp_path}/leaf.crt", "-days", "2", "-extfile", f"{tmp_path}/leaf.ext",
    )  # fmt: skip
    with pytest.raises(ssl.SSLCertVerificationError, match="key usage"):
        _strict_handshake(tmp_path)
