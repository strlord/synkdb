"""A small stand-in for the Backblaze B2 API. It keeps every uploaded version in memory."""
import base64
import hashlib
import http.server
import json
import threading
import urllib.parse

KEY_ID, KEY, BUCKET = "005key", "b2 secret", "bucket1"


class Server:
    def __init__(self):
        self.uploads = []           # (name, bytes), oldest first
        self.buckets = [{"id": BUCKET, "name": "vault-backups"}]
        self.capabilities = ["writeFiles"]
        self.prefix = None
        self.fail_upload = None     # (status, code) to answer uploads with
        self.requests = 0
        self.start(0)

    def start(self, port):
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def reply(self, status, info):
                body = json.dumps(info).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                owner.requests += 1
                path, _, query = self.path.partition("?")
                auth = self.headers.get("Authorization")
                if path == "/b2api/v4/b2_authorize_account":
                    if auth != "Basic " + base64.b64encode(f"{KEY_ID}:{KEY}".encode()).decode():
                        return self.reply(401, {"code": "bad_auth_token"})
                    return self.reply(200, {"authorizationToken": "session", "apiInfo": {
                        "storageApi": {"apiUrl": owner.url, "allowed": {
                            "buckets": owner.buckets, "capabilities": owner.capabilities,
                            "namePrefix": owner.prefix}}}})
                if path == "/b2api/v4/b2_get_upload_url" and auth == "session":
                    if query != f"bucketId={BUCKET}":
                        return self.reply(400, {"code": "bad_bucket_id"})
                    return self.reply(200, {"uploadUrl": owner.url + "/upload/1",
                                            "authorizationToken": "upload"})
                return self.reply(401, {"code": "unauthorized"})

            def do_POST(self):
                owner.requests += 1
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path != "/upload/1" or self.headers.get("Authorization") != "upload":
                    return self.reply(401, {"code": "unauthorized"})
                if owner.fail_upload:
                    status, code = owner.fail_upload
                    return self.reply(status, {"code": code})
                digest = hashlib.sha1(body).hexdigest()
                if self.headers.get("X-Bz-Content-Sha1") != digest:
                    return self.reply(400, {"code": "bad_request"})
                name = urllib.parse.unquote(self.headers["X-Bz-File-Name"])
                owner.uploads.append((name, body))
                return self.reply(200, {"contentSha1": digest})

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
