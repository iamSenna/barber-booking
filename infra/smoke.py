"""Prova de leitura da primeira subida. O modo externo sempre valida o TLS."""

import argparse
import http.client
import json
import sys


def smoke(domain, internal=False):
    def get(host, path, status=200, html=False):
        conn = (
            http.client.HTTPConnection("caddy", timeout=10)
            if internal
            else http.client.HTTPSConnection(host, timeout=10)
        )
        try:
            conn.request("GET", path, headers={"Host": host})
            response = conn.getresponse()
            if response.status != status:
                raise ValueError
            body = response.read(1024 * 1024)
            if html:
                return b'id="root"' in body and b"/assets/" in body
            return json.loads(body)
        finally:
            conn.close()

    shop = "ryu." + domain
    if get(domain, "/api/v1/tenant", 404)["code"] != "platform_host":
        raise ValueError
    if get("ausente." + domain, "/api/v1/tenant", 404)["code"] != "tenant_not_found":
        raise ValueError
    for host in (domain, shop):
        health = get(host, "/api/v1/health")
        if health != {"status": "ok", "checks": {"database": "ok", "cache": "ok"}}:
            raise ValueError
    tenant = get(shop, "/api/v1/tenant")
    if tenant["slug"] != "ryu" or tenant["customer_verification"] is not True:
        raise ValueError
    services = get(shop, "/api/v1/catalog/services")
    service = next(item["id"] for item in services if item["name"] == "Corte")
    if not get(shop, f"/api/v1/slots/days?service={int(service)}")["days"]:
        raise ValueError
    if not all(get(shop, path, html=True) for path in ("/", "/painel", "/meus-horarios")):
        raise ValueError


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("domain")
    parser.add_argument("--internal", action="store_true", help="Somente no Compose de CI.")
    args = parser.parse_args()
    try:
        smoke(args.domain, args.internal)
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, StopIteration):
        sys.exit("Falha na prova HTTP. Confira domínio, TLS, roteamento, saúde e cadastro de ryu.")
    print("Prova HTTP interna concluída." if args.internal else "Prova HTTPS concluída.")
