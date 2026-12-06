"""The GitHub token must not follow the artifact-download redirect to blob storage.

Reproduces orchestrator run 47679622719: GitHub answers 302 to a pre-signed blob URL; the
blob host rejects any Authorization header with HTTP 401, and must never see the token.
"""

import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

from scripts.release import verify_beta_candidate

TOKEN = "test-token-not-a-secret"


def _archive() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("evidence.json", json.dumps({"schema_version": "1.0"}))
    return buffer.getvalue()


def _serve(handler: type[BaseHTTPRequestHandler]) -> HTTPServer:
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_artifact_download_does_not_forward_token_on_redirect() -> None:
    seen_by_blob: list[str | None] = []
    payload = _archive()

    class Blob(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            seen_by_blob.append(self.headers.get("Authorization"))
            if self.headers.get("Authorization"):
                self.send_response(401)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: object) -> None:
            pass

    blob = _serve(Blob)

    class GitHub(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            assert self.headers.get("Authorization") == f"Bearer {TOKEN}"
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{blob.server_port}/blob.zip?sig=x")
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    github = _serve(GitHub)
    try:
        url = f"http://127.0.0.1:{github.server_port}/repos/o/r/actions/artifacts/1/zip"
        evidence = verify_beta_candidate._download_evidence(url, TOKEN)
    finally:
        github.shutdown()
        blob.shutdown()
    assert evidence["schema_version"] == "1.0"
    assert seen_by_blob == [None]
