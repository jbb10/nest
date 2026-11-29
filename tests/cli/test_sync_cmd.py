"""Composition of the sync service for the sync command.

Sync behavior through the parser is covered by tests/integration/test_sync_cli.py and
summary rendering by tests/ui/test_sync.py.
"""

from pathlib import Path

from nest.adapters.llm_provider import LLMConfig
from nest.cli.sync_cmd import create_sync_service


def test_sync_service_enables_image_description_only_with_an_llm_vision_model(
    tmp_path: Path,
) -> None:
    (tmp_path / ".nest").mkdir()
    config = LLMConfig(
        api_key="test-key",
        api_key_var="NEST_LLM_API_KEY",
        endpoint="http://127.0.0.1:9/v1",
        text_model="text-model",
        vision_model="vision-model",
    )

    assert create_sync_service(tmp_path, llm_config=config).vision_enabled
    assert not create_sync_service(tmp_path, no_llm=True, llm_config=config).vision_enabled
