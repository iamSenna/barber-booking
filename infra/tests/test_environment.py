"""Testes locais usam Compose config, sem daemon nem acesso a registries."""

import copy
import json
import os
import secrets
import subprocess
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from infra import environment as setup


class EnvironmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.path = Path(directory.name) / "hml.env"
        setup.initialize(cls.path, "hml", "barbearia.example")
        text = cls.path.read_text()
        for _ in range(3):
            text = text.replace("troque-me", secrets.token_hex(24), 1)
        cls.path.write_text(
            text.replace("sha-0000000", "sha-1234567")
            .replace("meu-bucket-de-backup", "teste-backup")
            .replace("<id-da-conta>", "1" * 32)
            .replace(
                next(
                    line for line in text.splitlines() if line.startswith("BACKUP_AGE_RECIPIENT=")
                ),
                "BACKUP_AGE_RECIPIENT=age1" + "a" * 58,
            )
        )
        cls.config = setup.compose(cls.path)

    def setUp(self):
        self.data = copy.deepcopy(self.config)
        self.services = self.data["services"]
        self.api = self.services["api"]["environment"]
        self.backup = self.services["backup"]["environment"]

    def test_init(self):
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        original = self.path.read_bytes()
        with self.assertRaises(FileExistsError):
            setup.initialize(self.path, "hml", "outra.example")
        self.assertEqual(original, self.path.read_bytes())

    def test_private_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.env"
            path.write_text("invalid")
            path.chmod(0o644)
            with self.assertRaises(setup.Invalid):
                setup.compose(path)
            link = Path(folder) / "link.env"
            link.symlink_to(self.path)
            with self.assertRaises(setup.Invalid):
                setup.compose(link)

    def test_inherited(self):
        with patch.dict(os.environ, {"POSTGRES_DB": "outro"}), self.assertRaises(setup.Invalid):
            setup.compose(self.path)

    def test_config(self):
        self.assertEqual(len(setup.validate(self.data, "hml")), 3)
        with self.assertRaises(setup.Invalid):
            setup.validate(self.data, "prod")

    def test_secrets_hidden(self):
        marker = secrets.token_hex(32)
        failure = subprocess.CalledProcessError(1, ["compose"], stderr=marker)
        with (
            patch("subprocess.run", side_effect=failure),
            self.assertRaises(setup.Invalid) as error,
        ):
            setup.compose(self.path)
        self.assertNotIn(marker, str(error.exception))

    def test_bad_settings(self):
        for env, key, value in (
            (self.api, "DJANGO_SECRET_KEY", "troque-me"),
            (self.api, "POSTGRES_PASSWORD", self.api["RABBITMQ_PASSWORD"]),
            (self.api, "DJANGO_ALLOWED_HOSTS", "*"),
            (self.api, "DJANGO_CSRF_TRUSTED_ORIGINS", "https://*"),
            (self.api, "PILOT_START", "1234567890"),
            (self.api, "AGENT_TENANTS", "ryu"),
            (self.api, "MESSAGING_CHANNELS_SECRET", '[{"tenant":"ryu"}]'),
            (self.backup, "BACKUP_REMOTE", "r2:teste-backup/barber-prod"),
            (self.backup, "BACKUP_HOUR_UTC", "24"),
            (self.backup, "BACKUP_RETENTION_DAYS", "0"),
            (self.backup, "BACKUP_AGE_RECIPIENT", "AGE-SECRET-KEY-1"),
            (self.backup, "RCLONE_CONFIG_R2_ENDPOINT", "http://localhost"),
            (self.services["api"], "ports", ["8000:8000"]),
            (self.services["worker"], "healthcheck", {}),
            (self.services["backup"], "image", "backup:main"),
        ):
            with (
                self.subTest(key=key),
                patch.dict(env, {key: value}),
                self.assertRaises(setup.Invalid),
            ):
                setup.validate(self.data, "hml")

    def test_pilot_window(self):
        now = int(time.time())
        self.api.update(
            PILOT_PHONE="+5511999990002",
            PILOT_START=str(now),
            PILOT_END=str(now + 3600),
            MESSAGING_CHANNELS_SECRET=json.dumps(
                [
                    {
                        "tenant": "ryu",
                        "project": "test",
                        "connection_id": str(uuid.uuid4()),
                        "generation": 1,
                        "token": secrets.token_hex(32),
                        "webhook_secret": secrets.token_hex(32),
                    }
                ]
            ),
            CUSTOMER_CODE_KEY=secrets.token_urlsafe(32) + "=",
            AGENT_TENANTS="ryu",
            MESSAGING_URL="https://transporte.example",
        )
        setup.validate(self.data, "hml")
        with self.assertRaises(setup.Invalid):
            setup.validate(self.data, "hml", first=True)
        self.api["PILOT_END"] = str(now + 86401)
        with self.assertRaises(setup.Invalid):
            setup.validate(self.data, "hml")

    def test_host(self):
        with (
            patch.object(setup, "read_command", return_value="linux/arm64"),
            self.assertRaises(setup.Invalid),
        ):
            setup.check_host()

    def test_image_revision(self):
        images = setup.validate(self.data, "hml")
        sha = "1234567" + "0" * 33
        for revisions in ([sha, sha], [sha, sha, "a" * 40], ["b" * 40] * 3):
            with (
                patch.object(setup, "read_command", return_value="\n".join(revisions)),
                self.assertRaises(setup.Invalid),
            ):
                setup.check_images(images)

    def test_probe(self):
        images = setup.validate(self.data, "hml")
        with patch.object(
            setup, "read_command", side_effect=[("1234567" + "0" * 33 + "\n") * 3, ""]
        ) as cmd:
            setup.check_images(images, first=True)
            args = cmd.call_args.args[0]
            self.assertIn("--pull=never", args)
            self.assertIn("none", args)
            self.assertIn("seed_ryu", args[-1])
