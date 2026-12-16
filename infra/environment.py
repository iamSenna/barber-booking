"""Preparação do ambiente único. A verificação usa o JSON efetivo do Compose em memória."""

import argparse
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TAG = r"(?:sha-[0-9a-f]{7}|v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9.]+)?)"
DOMAIN = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"


class Invalid(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def domain_ok(value):
    return (
        len(value) <= 249
        and re.fullmatch(DOMAIN, value)
        and value not in {"exemplo-hml.com.br", "example.com", "example.org", "example.net"}
        and not value.endswith((".localhost", ".invalid", ".local", ".test"))
    )


def initialize(path, env, domain):
    require(domain_ok(domain), "Informe o domínio base em minúsculas, sem protocolo.")
    text = (ROOT / "hml.env.example").read_text().replace("exemplo-hml.com.br", domain)
    text = text.replace("COMPOSE_PROJECT_NAME=barber-hml", f"COMPOSE_PROJECT_NAME=barber-{env}")
    for name in ("DJANGO_SECRET_KEY", "POSTGRES_PASSWORD", "RABBITMQ_PASSWORD"):
        text = text.replace(f"{name}=troque-me", f"{name}={secrets.token_hex(32)}")
    # O_EXCL impede substituir uma configuração ou seguir um link simbólico.
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
        out.write(text)


def read_command(args, reason):
    try:
        result = subprocess.run(args, capture_output=True, timeout=45, check=True)
        return result.stdout.decode()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        # Erros do Compose podem conter linhas inteiras do arquivo de segredos.
        raise Invalid(reason) from None


def compose(path):
    mode = path.lstat()
    require(
        stat.S_ISREG(mode.st_mode) and mode.st_uid == os.getuid() and not mode.st_mode & 0o077,
        "Use arquivo próprio e privado (chmod 600).",
    )
    template = (ROOT / "compose.yaml").read_text()
    keys = set(re.findall(r"\$\{([A-Z0-9_]+)", template)) - {"TAG"}
    conflicts = sorted(keys.intersection(os.environ))
    require(not conflicts, "Variáveis do shell sobrepõem o arquivo: " + ", ".join(conflicts))
    result = read_command(
        [
            "docker",
            "compose",
            "-f",
            str(ROOT / "compose.yaml"),
            "--env-file",
            str(path),
            "config",
            "--format",
            "json",
        ],
        "Compose não resolveu o arquivo. Confira as variáveis obrigatórias.",
    )
    return json.loads(result)


def validate(config, env, *, first=False):
    project = f"barber-{env}"
    require(config["name"] == project, "COMPOSE_PROJECT_NAME incompatível com o ambiente.")
    services = config["services"]
    images = [services[k]["image"] for k in ("api", "caddy", "backup")]
    tag = images[0].rsplit(":", 1)[-1]
    require(
        re.fullmatch(TAG, tag)
        and tag != "sha-0000000"
        and all(image.endswith(":" + tag) for image in images),
        "Confira a TAG das imagens.",
    )
    for service in services.values():
        require(
            not service.get("ports")
            and not service.get("network_mode")
            and service.get("healthcheck", {}).get("test"),
            "Confira isolamento e sondas.",
        )
    api = services["api"]["environment"]
    domain = api["TENANT_BASE_DOMAINS"]
    require(
        domain_ok(domain)
        and set(api["DJANGO_ALLOWED_HOSTS"].split(",")) == {"." + domain, "localhost"}
        and set(api["DJANGO_CSRF_TRUSTED_ORIGINS"].split(","))
        == {"https://" + domain, "https://*." + domain},
        "Confira domínio, hosts e CSRF.",
    )
    require(
        api["DJANGO_API_DOCS_ENABLED"] == "0" and int(api["NUM_PROXIES"]) > 0,
        "Confira documentação pública e NUM_PROXIES.",
    )
    require(
        0 < int(services["pgbouncer"]["environment"]["QUERY_WAIT_TIMEOUT"]) < 5,
        "O prazo do pool precisa caber na sonda.",
    )
    backup = services["backup"]["environment"]
    require(
        re.fullmatch(
            r"https://[0-9a-f]{32}(?:\.(?:eu|fedramp))?\.r2\.cloudflarestorage\.com",
            backup["RCLONE_CONFIG_R2_ENDPOINT"],
        ),
        "Confira R2_ENDPOINT.",
    )
    remote = backup["BACKUP_REMOTE"]
    require(
        re.fullmatch(r"r2:[a-z0-9][a-z0-9-]{1,61}[a-z0-9]/" + project, remote)
        and not remote.startswith("r2:meu-bucket-de-backup/"),
        "Confira bucket e prefixo.",
    )
    require(
        re.fullmatch(r"age1[ac-hj-np-z02-9]{58}", backup["BACKUP_AGE_RECIPIENT"]),
        "Use somente a chave pública age em BACKUP_AGE_RECIPIENT.",
    )
    require(
        re.fullmatch(r"(?:[0-9]|1[0-9]|2[0-3])", backup["BACKUP_HOUR_UTC"])
        and re.fullmatch("[1-9][0-9]*", backup["BACKUP_RETENTION_DAYS"]),
        "Confira hora UTC e retenção positiva.",
    )
    values = [
        api["DJANGO_SECRET_KEY"],
        api["POSTGRES_PASSWORD"],
        api["RABBITMQ_PASSWORD"],
        services["cloudflared"]["environment"]["TUNNEL_TOKEN"],
        backup["RCLONE_CONFIG_R2_ACCESS_KEY_ID"],
        backup["RCLONE_CONFIG_R2_SECRET_ACCESS_KEY"],
    ]
    require(
        len(values[0]) >= 50
        and len(set(values)) == len(values)
        and all(len(s.strip()) >= 16 and "troque-me" not in s for s in values),
        "Confira segredos obrigatórios, distintos e sem placeholders.",
    )
    pilot = [api[k] for k in ("PILOT_PHONE", "PILOT_START", "PILOT_END")]
    channels = json.loads(api["MESSAGING_CHANNELS_SECRET"])
    require(isinstance(channels, list), "Use uma lista JSON para os vínculos.")
    require(not first or not (any(pilot) or channels), "Primeira subida exige canal desligado.")
    require(env != "hml" or not channels or any(pilot), "Use o canal na hml só dentro do piloto.")
    agent = services["worker-agent"]["environment"]
    if not any(pilot) and not channels:
        require(
            not any(
                [
                    api["AGENT_TENANTS"],
                    api["MESSAGING_URL"],
                    agent["AGENT_ENDPOINT"],
                    agent["AGENT_API_KEY"],
                ]
            )
            and api["REMINDERS_ENABLED"] == "0",
            "Primeira subida exige canal, agente externo e lembretes desligados.",
        )
    elif any(pilot):
        phone, start, end = pilot
        require(
            re.fullmatch(r"\+[1-9][0-9]{7,14}", phone)
            and re.fullmatch("[0-9]{10}", start)
            and re.fullmatch("[0-9]{10}", end)
            and 0 < int(end) - int(start) <= 86400
            and int(end) > time.time()
            and api["AGENT_TENANTS"] == "ryu"
            and api["REMINDERS_ENABLED"] == "0"
            and agent["AGENT_MODEL"] == "local-pt"
            and not agent["AGENT_API_KEY"]
            and not agent["AGENT_ENDPOINT"]
            and len(channels) == 1
            and set(channels[0])
            == {"tenant", "project", "generation", "connection_id", "token", "webhook_secret"}
            and channels[0]["tenant"] == "ryu"
            and api["MESSAGING_URL"].startswith("https://")
            and re.fullmatch(r"[A-Za-z0-9_-]{43}=", api["CUSTOMER_CODE_KEY"]),
            "Confira vínculo, chave e janela da prova de ryu.",
        )
    return images


def check_host():
    platform = read_command(
        ["docker", "info", "--format", "{{.OSType}}/{{.Architecture}}"],
        "Motor de containers inacessível.",
    ).strip()
    require(
        platform in ("linux/x86_64", "linux/amd64"),
        "As imagens atuais da CI exigem um motor Linux amd64.",
    )


def check_images(images, *, first=False):
    labels = read_command(
        [
            "docker",
            "image",
            "inspect",
            "--format",
            '{{index .Config.Labels "org.opencontainers.image.revision"}}',
            *images,
        ],
        "Confira as três imagens locais.",
    ).splitlines()
    tag = images[0].rsplit(":", 1)[-1]
    require(
        len(labels) == 3
        and len(set(labels)) == 1
        and re.fullmatch("[a-f0-9]{40}", labels[0])
        and (not tag.startswith("sha-") or tag == "sha-" + labels[0][:7]),
        "Revisões das imagens ausentes ou divergentes.",
    )
    # Mesmo usuário da API, sem rede, volumes, configuração de produção ou pull implícito.
    probe = "import os,sys;sys.exit(os.getuid()!=1000)"
    if first:
        probe = (
            "import os,pathlib,sys;sys.exit(not (os.getuid()==1000 and "
            "pathlib.Path('tenants/management/commands/seed_ryu.py').is_file()))"
        )
    read_command(
        [
            "docker",
            "run",
            "--pull=never",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--entrypoint",
            "python",
            images[0],
            "-c",
            probe,
        ],
        "Falha com UID 1000 ou imagem sem seed_ryu. Confira subuid, subgid e versão.",
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["init", "check", "host", "images"])
    parser.add_argument("env", choices=["hml", "prod"])
    parser.add_argument("--first", action="store_true")
    parser.add_argument("--domain", default="")
    options = parser.parse_args()
    path = ROOT / (options.env + ".env")
    try:
        if options.action == "init":
            initialize(path, options.env, options.domain)
            print("Rascunho privado criado. Preencha TAG, túnel, R2 e destinatário age.")
            return
        config = compose(path)
        images = validate(config, options.env, first=options.first)
        if options.action in ("host", "images"):
            check_host()
        if options.action == "images":
            check_images(images, first=options.first)
            # Testa também o usuário da imagem de backup e o checksum da chave pública.
            recipient = config["services"]["backup"]["environment"]["BACKUP_AGE_RECIPIENT"]
            read_command(
                [
                    "docker",
                    "run",
                    "--pull=never",
                    "--rm",
                    "--network",
                    "none",
                    "--read-only",
                    "--entrypoint",
                    "sh",
                    images[2],
                    "-ec",
                    'age -r "$1" </dev/null >/dev/null',
                    "check",
                    recipient,
                ],
                "Confira o usuário de backup e o destinatário age.",
            )
        print("Verificação concluída (" + options.action + ").")
    except FileExistsError:
        sys.exit("Arquivo existente preservado.")
    except (OSError, KeyError, TypeError, ValueError, IndexError):
        sys.exit("Confira o arquivo de ambiente, o JSON do canal e as opções do Compose.")
    except Invalid as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
