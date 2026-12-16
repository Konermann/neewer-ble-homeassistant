"""Validate the installed layout, release metadata and user-facing translations."""

import json
import re
import unittest
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "neewer_ble"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def placeholders(data):
    if isinstance(data, str):
        return sorted(re.findall(r"{[^{}]+}", data))
    return {key: placeholders(value) for key, value in data.items()}


class PackageTest(unittest.TestCase):
    def test_language_coverage(self):
        source = read_json(COMPONENT / "strings.json")
        self.assertEqual(source, read_json(COMPONENT / "translations/en.json"))
        self.assertEqual(
            placeholders(source),
            placeholders(read_json(COMPONENT / "translations/de.json")),
        )

    @unittest.skipUnless(find_spec("homeassistant"), "Install requirements-test.txt")
    def test_marketplace_install_metadata(self):
        from homeassistant.components.marketplace.repositories.integration import (
            _check_loadable_manifest,
            _validated_domain,
        )
        from homeassistant.components.marketplace.utils.validate import (
            INTEGRATION_MANIFEST_VALUES,
            REPOSITORY_MANIFEST_VALUES,
            valid_ref,
        )

        repo = read_json(ROOT / "hacs.json")
        manifest = read_json(COMPONENT / "manifest.json")
        self.assertEqual(repo["name"], manifest["name"])
        for schema, data in (
            (REPOSITORY_MANIFEST_VALUES, repo),
            (INTEGRATION_MANIFEST_VALUES, manifest),
        ):
            for key, validate in schema.items():
                if key in data:
                    self.assertEqual(validate(data[key]), data[key])
        self.assertTrue((COMPONENT / "__init__.py").is_file())
        self.assertTrue((COMPONENT / "brand/icon.png").is_file())
        self.assertEqual(_validated_domain(manifest["domain"]), COMPONENT.name)
        self.assertEqual(valid_ref(manifest["version"]), manifest["version"])
        _check_loadable_manifest(COMPONENT, COMPONENT.name)
