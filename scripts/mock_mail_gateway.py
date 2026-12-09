#!/usr/bin/env python3
"""Локальный mock mail gateway для ручного тестирования Team Compass.

POST / с JSON {to, subject, text, html}
GET / показывает почтовый ящик
GET /message/<id> показывает письмо

Только стандартная библиотека Python.
"""

import argparse
import html
import json
import os
import threading
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse


class MailStore:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        if not os.path.exists(path):
            self._write([])

    def _read(self):
        try:
            with open(self.path, "r", encoding="utf-8") as file:
                value = json.load(file)
            return value if isinstance(value, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _write(self, messages):
        temporary = self.path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as file:
            json.dump(messages, file, ensure_ascii=False, indent=2)
        os.replace(temporary, self.path)

    def add(self, payload):
        message = {
            "id": uuid.uuid4().hex,
            "received_at": datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %z"),
            "to": payload["to"],
            "subject": payload["subject"],
            "text": payload["text"],
            "html": payload["html"],
        }
        with self.lock:
            messages = self._read()
            messages.insert(0, message)
            self._write(messages)
        return message

    def all(self):
        with self.lock:
            return self._read()

    def get(self, message_id):
        return next((m for m in self.all() if m.get("id") == message_id), None)

    def clear(self):
        with self.lock:
            self._write([])


class Handler(BaseHTTPRequestHandler):
    store = None
    token = ""

    def _json(self, status, value):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _page(self, title, body):
        content = f"<!doctype html><html lang='ru'><head><meta charset='utf-8'>"
        content += f"<title>{html.escape(title)}</title>"
        content += "<style>body{font:16px system-ui,sans-serif;max-width:1100px;margin:30px auto;padding:0 18px;color:#202124}a{color:#1558b0}.card{border:1px solid #ddd;border-radius:8px;padding:14px;margin:10px 0}pre{white-space:pre-wrap;background:#f5f5f5;padding:14px;border-radius:6px;overflow:auto}.muted{color:#666}iframe{width:100%;min-height:260px;border:1px solid #ddd}</style></head><body>"
        content += body + "</body></html>"
        data = content.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self):
        if not self.token:
            return True
        return self.headers.get("Authorization", "") == f"Bearer {self.token}"

    def do_POST(self):
        path = urlparse(self.path).path
        if not self._authorized():
            self._json(401, {"ok": False, "error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
            self._json(400, {"ok": False, "error": "invalid JSON"})
            return

        if path == "/":
            required = ("to", "subject", "text", "html")
            if not isinstance(payload, dict) or any(not isinstance(payload.get(k), str) or not payload[k] for k in required):
                self._json(400, {"ok": False, "error": "required fields: to, subject, text, html"})
                return
            message = self.store.add(payload)
            print(f"Получено письмо {message['id']}: {message['to']} — {message['subject']}", flush=True)
            self._json(202, {"ok": True, "id": message["id"]})
            return
        if path == "/clear":
            self.store.clear()
            self._json(200, {"ok": True})
            return
        self._json(404, {"ok": False, "error": "not found"})

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/health":
            self._json(200, {"ok": True})
            return
        if path == "/":
            messages = self.store.all()
            rows = "".join(
                f"<div class='card'><a href='/message/{html.escape(m['id'])}'><b>{html.escape(m['subject'])}</b></a>"
                f"<br><span class='muted'>Кому: {html.escape(m['to'])} · {html.escape(m['received_at'])}</span></div>"
                for m in messages
            )
            if not rows:
                rows = "<p class='muted'>Писем пока нет.</p>"
            body = f"<h1>Mock-почтовый ящик</h1><p>Писем: {len(messages)}</p>{rows}"
            self._page("Mock-почтовый ящик", body)
            return
        if path.startswith("/message/"):
            message = self.store.get(path.rsplit("/", 1)[-1])
            if not message:
                self._page("Письмо не найдено", "<h1>Письмо не найдено</h1><p><a href='/'>← В ящик</a></p>")
                return
            body = f"<p><a href='/'>← В ящик</a></p><h1>{html.escape(message['subject'])}</h1>"
            body += f"<p class='muted'>Кому: {html.escape(message['to'])}<br>Получено: {html.escape(message['received_at'])}</p>"
            body += f"<h2>Текст</h2><pre>{html.escape(message['text'])}</pre>"
            body += f"<h2>HTML</h2><iframe sandbox srcdoc=\"{html.escape(message['html'], quote=True)}\"></iframe>"
            self._page("Письмо: " + message["subject"], body)
            return
        self._page("Не найдено", "<h1>404</h1>")

    def log_message(self, format, *args):
        return


def main():
    parser = argparse.ArgumentParser(description="Локальный mock REST mail gateway")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--token", default=os.environ.get("MOCK_MAIL_GATEWAY_TOKEN", ""))
    parser.add_argument("--data", default="mock_mailbox.json")
    args = parser.parse_args()
    Handler.store = MailStore(args.data)
    Handler.token = args.token
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Mock mail gateway: http://{args.host}:{args.port}/", flush=True)
    print(f"Mailbox file: {os.path.abspath(args.data)}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановка mock mail gateway", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
