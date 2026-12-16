"""Transporte de demonstração. Só loopback e dados sintéticos, sem acesso a provedor."""

import hashlib
import hmac
import http.client
import json
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from messaging.channels import Credentials, credentials


def incoming(c: Credentials, port: int, text: str = "Quais são os horários de amanhã?") -> int:
    stamp = str(int(time.time()))
    body = json.dumps(
        dict(
            project=c.project,
            version=1,
            generation=c.generation,
            connection_id=c.connection_id,
            event_id=str(uuid4()),
            timestamp=int(stamp),
            kind="message",
            sender="+5511999999999",
            external_id=str(uuid4()),
            text=text,
        )
    ).encode()
    signature = hmac.digest(c.webhook_secret.encode(), stamp.encode() + b"." + body, "sha256").hex()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(
            "POST",
            "/api/v1/messaging/events",
            body,
            {"Content-Type": "application/json", "X-Timestamp": stamp, "X-Signature": signature},
        )
        return conn.getresponse().status
    finally:
        conn.close()


def simulator(
    port: int, channels: list[Credentials], state: str, *, show_code: bool = False
) -> HTTPServer:
    records: dict[tuple[str, str], tuple[str, dict[str, str]]] = {}

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def reply(self, code: int, data: dict[str, str] | None = None) -> None:
            body = json.dumps(data or {}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def auth(self) -> Credentials | None:
            token = self.headers.get("Authorization", "")
            for c in channels:
                if token.isascii() and hmac.compare_digest(token, "Bearer " + c.token):
                    return c
            self.reply(401)
            return None

        def do_POST(self) -> None:
            c = self.auth()
            if not c:
                return
            try:
                length = int(self.headers["Content-Length"])
                if self.path != "/v1/messages" or not 0 < length <= 65536:
                    raise ValueError
                data = json.loads(self.rfile.read(length))
                key = str(UUID(str(data["key"])))
                if (
                    data["connection_id"] != c.connection_id
                    or data["generation"] != c.generation
                    or data["project"] != c.project
                    or data["purpose"]
                    not in ("booking_link", "login_code", "reminder", "agent_reply")
                    or not data["recipient"].startswith("+")
                    or not data["text"]
                ):
                    raise ValueError
                digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
                previous = records.get((c.connection_id, key))
                if previous:
                    if previous[0] == digest:
                        self.reply(202, previous[1])
                    else:
                        self.reply(409)
                    return
                if data["expires_at"] <= time.time():
                    raise ValueError
            except (TypeError, KeyError, AttributeError, ValueError, RecursionError):
                self.reply(400)
                return
            response = dict(key=key, message_id=str(uuid4()), state=state)
            records[c.connection_id, key] = (digest, response)
            if (
                show_code
                and state in ("accepted", "delivered")
                and data["purpose"] == "login_code"
                and sys.stdout.isatty()
                and settings.DEBUG
            ):
                match = re.search(r"\b[0-9]{6}\b", data["text"])
                if match:
                    sys.stdout.write(f"Código simulado para {c.tenant}: {match[0]}\n")
                    sys.stdout.flush()
            self.reply(202, response)

        def do_GET(self) -> None:
            c = self.auth()
            if not c:
                return
            for (cid, key), (_, result) in records.items():
                if cid == c.connection_id and self.path in (
                    f"/v1/messages/by-key/{key}",
                    f"/v1/messages/{result['message_id']}",
                ):
                    self.reply(200, result)
                    return
            self.reply(404)

    return HTTPServer(("127.0.0.1", port), Handler)


class Command(BaseCommand):
    help = "Simula o transporte local ou publica um evento sintético na API local."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--state", choices=["accepted", "delivered", "failed", "unknown"], default="delivered"
        )
        parser.add_argument(
            "--show-code",
            action="store_true",
            help="Mostra códigos sintéticos no terminal interativo.",
        )
        parser.add_argument("--incoming", metavar="SLUG")
        parser.add_argument("--text", default="Quais são os horários de amanhã?")
        parser.add_argument("--api-port", type=int, default=8000)

    def handle(self, *args: Any, **options: Any) -> None:
        channels = list(credentials().values())
        url = urlsplit(settings.MESSAGING_URL)
        if (
            not settings.DEBUG
            or url.hostname != "127.0.0.1"
            or url.scheme != "http"
            or not url.port
            or not channels
        ):
            raise CommandError("Use o ambiente local com um canal e porta configurados.")
        if options["incoming"]:
            for c in channels:
                if (
                    c.tenant == options["incoming"]
                    and incoming(c, options["api_port"], options["text"]) == 200
                ):
                    self.stdout.write("Evento recebido.")
                    return
            raise CommandError("Falha ao registrar o evento.")
        if options["show_code"] and not sys.stdout.isatty():
            raise CommandError("Use --show-code somente em um terminal interativo.")
        with simulator(
            url.port, channels, options["state"], show_code=options["show_code"]
        ) as server:
            self.stdout.write("Simulador local ativo. Nenhuma mensagem sai deste processo.")
            server.serve_forever()
