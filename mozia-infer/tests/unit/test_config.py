import os
import tempfile
import unittest
from pathlib import Path

from mozia_infer.config import (
    ConfigError,
    load_config,
    render_config,
    write_example_config,
)


class ConfigTests(unittest.TestCase):
    def test_example_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            write_example_config(path)
            config = load_config(path)
            self.assertEqual(config.project, "mozia-infer")
            self.assertEqual(
                render_config(config, "20261222-010203")["output"]["directory"],
                "./results/20261222-010203",
            )

    def test_unknown_key_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text(
                "target:\n  base_url: http://localhost:8000\n  typo: true\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ConfigError, "unknown key"):
                load_config(path)

    def test_environment_variable(self):
        os.environ["MOZIA_URL_TEST"] = "https://example.test"
        try:
            config = load_config(
                overrides={"target": {"base_url": "$" + "{MOZIA_URL_TEST}"}}
            )
            self.assertEqual(config.target.base_url, "https://example.test")
        finally:
            os.environ.pop("MOZIA_URL_TEST", None)


if __name__ == "__main__":
    unittest.main()
