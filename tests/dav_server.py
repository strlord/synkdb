"""A small WebDAV server for the tests. It keeps files in memory."""
import base64
import hashlib
import http.server
import threading
import urllib.parse
from xml.sax.saxutils import escape

USER, PASSWORD, FOLDER = "me@example.org", "app password", "/dav/archives/vaults/"


class Server:
    def __init__(self):
        self.files = {}             # name -> bytes
        self.fault = None           # called with (method, name, body) before each request
        self.httpd = None
        self.start(0)

    def start(self, port):
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def reply(self, status, body=b""):
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def handle_method(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                token = base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
                if self.headers.get("Authorization") != f"Basic {token}":
                    return self.reply(401)
                path = urllib.parse.unquote(self.path)
                if not path.startswith(FOLDER):
                    return self.reply(404)
                name = path[len(FOLDER):]
                if owner.fault and owner.fault(self.command, name, body) == "drop":
                    self.close_connection = True
                    return None
                if self.command == "PROPFIND":
                    return self.reply(207, owner.listing())
                if self.command == "PUT":
                    status = 204 if name in owner.files else 201
                    owner.files[name] = body
                    return self.reply(status)
                if name not in owner.files:
                    return self.reply(404)
                return self.reply(200, owner.files[name])

            do_GET = do_PUT = do_PROPFIND = handle_method

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/dav"
        threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def listing(self):
        def item(name, props):
            href = escape(urllib.parse.quote(FOLDER + name))
            return (f"<D:response><D:href>{href}</D:href><D:propstat><D:prop>{props}</D:prop>"
                    "<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>")

        items = [item("", "<D:resourcetype><D:collection/></D:resourcetype>")]
        for name, data in self.files.items():
            etag = hashlib.sha256(data).hexdigest()
            items.append(item(name, f'<D:resourcetype/><D:getetag>"{etag}"</D:getetag>'
                                    f"<D:getcontentlength>{len(data)}</D:getcontentlength>"))
        return ('<?xml version="1.0"?><D:multistatus xmlns:D="DAV:">'
                + "".join(items) + "</D:multistatus>").encode()
