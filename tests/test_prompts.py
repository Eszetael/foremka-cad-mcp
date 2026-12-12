from __future__ import annotations

from contextlib import asynccontextmanager

import pytest
from mcp import types
from mcp.shared.exceptions import McpError
from mcp.shared.memory import create_connected_server_and_client_session

from fake_foremka import FakeForemka
from foremka_cad_mcp.checks import PRINTERS
from foremka_cad_mcp.prompts import PROMPTS
from foremka_cad_mcp.server import build_server


@asynccontextmanager
async def session(settings):
    server = build_server(settings)
    async with create_connected_server_and_client_session(server) as client:
        yield client


def required_arguments(name: str) -> dict[str, str]:
    spec = next(item for item in PROMPTS if item.name == name)
    return {argument: "wartość" for argument, _description, required in spec.arguments if required}


async def test_list_prompts(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as client:
        result = await client.list_prompts()
    names = [prompt.name for prompt in result.prompts]
    assert names == [
        "czesc_do_druku_3d",
        "czesc_parametryczna",
        "przeglad_wizualny",
        "rodzina_wariantow",
        "import_step_i_analiza",
        "rysunek_techniczny",
        "meble_i_kuchnia",
        "blacha",
    ]
    for prompt in result.prompts:
        assert prompt.description


async def test_every_prompt_renders_with_the_pitfalls_block(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as client:
        for spec in PROMPTS:
            arguments = required_arguments(spec.name)
            result = await client.get_prompt(spec.name, arguments)
            text = result.messages[0].content.text
            assert "Pułapki Foremki" in text, spec.name
            assert "Y jest osią wysokości" in text
            if arguments:
                assert "wartość" in text


async def test_missing_required_argument(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as client:
        with pytest.raises(McpError) as excinfo:
            await client.get_prompt("blacha", {})
    assert "requires argument" in str(excinfo.value)


async def test_unknown_argument(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as client:
        with pytest.raises(McpError) as excinfo:
            await client.get_prompt("czesc_do_druku_3d", {"opis": "x", "bogus": "y"})
    assert "unknown argument" in str(excinfo.value)


async def test_unknown_prompt(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as client:
        with pytest.raises(McpError):
            await client.get_prompt("nope", {})


async def test_material_completion(settings, fake_foremka: FakeForemka) -> None:
    fake_foremka.set_json(
        "status",
        {
            "connected": True,
            "project": "p",
            "bodies": [],
            "materials": ["PLA (natural)", "PETG", "ABS"],
        },
    )
    async with session(settings) as client:
        result = await client.complete(
            types.PromptReference(type="ref/prompt", name="czesc_do_druku_3d"),
            {"name": "material", "value": "pl"},
        )
    assert result.completion.values == ["PLA (natural)"]


async def test_printer_completion(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as client:
        result = await client.complete(
            types.PromptReference(type="ref/prompt", name="czesc_do_druku_3d"),
            {"name": "drukarka", "value": "bambu"},
        )
    assert set(result.completion.values) == {"bambu_x1c", "bambu_p1s", "bambu_a1", "bambu_a1_mini"}
    assert set(PRINTERS) >= set(result.completion.values)


async def test_reference_language_completion(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as client:
        result = await client.complete(
            types.ResourceTemplateReference(type="ref/resource", uri="foremka://reference/{language}"),
            {"name": "language", "value": "c"},
        )
        all_languages = await client.complete(
            types.ResourceTemplateReference(type="ref/resource", uri="foremka://reference/{language}"),
            {"name": "language", "value": ""},
        )
    assert result.completion.values == ["cadquery", "cam"]
    assert len(all_languages.completion.values) == 11
