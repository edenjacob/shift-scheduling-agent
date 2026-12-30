import unittest

from agent.config import load_config

ENV = {
    "LLM_BASE_URL": "https://example.test/v1",
    "LLM_API_KEY": "test-key",
    "LLM_MODELS": "model-a, model-b",
}


class ConfigTest(unittest.TestCase):
    def test_reads_settings_and_model_order(self) -> None:
        config = load_config(ENV)
        self.assertEqual(config.base_url, "https://example.test/v1")
        self.assertEqual(config.models, ("model-a", "model-b"))

    def test_names_every_missing_setting(self) -> None:
        with self.assertRaisesRegex(ValueError, "LLM_BASE_URL, LLM_API_KEY, LLM_MODELS"):
            load_config({})

    def test_rejects_model_list_with_only_commas(self) -> None:
        with self.assertRaisesRegex(ValueError, "LLM_MODELS"):
            load_config({**ENV, "LLM_MODELS": " , "})

    def test_key_is_not_in_repr(self) -> None:
        self.assertNotIn("test-key", repr(load_config(ENV)))
