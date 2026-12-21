"""Read-only test server for one reviewed local ZIP. No extraction."""
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import mimetypes
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit, unquote
from zipfile import ZipFile

data=Path(os.environ['HARNESS_ARTIFACT']).read_bytes()
digest=hashlib.sha256(data).hexdigest()
if digest!=os.environ['HARNESS_DIGEST']:
    raise ValueError('制品摘要不匹配')
archive=ZipFile(BytesIO(data))
class Static(BaseHTTPRequestHandler):
    def do_GET(self):
        path=unquote(urlsplit(self.path).path).lstrip('/') or 'index.html'
        if path=='__qa_candidate':
            body=digest.encode()
            mime='text/plain'
        elif (path=='index.html' or path.startswith(('releases/','assets/'))) and (
                path in archive.namelist() and '..' not in path.split('/')):
            body=archive.read(path)
            mime=mimetypes.guess_type(path)[0] or 'application/octet-stream'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)

if __name__=='__main__':
    ThreadingHTTPServer(('127.0.0.1',4173),Static).serve_forever()
