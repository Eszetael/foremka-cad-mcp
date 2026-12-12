"""Polish-first workflow prompts and argument completions.

Prompt bodies live in ``prompts_pl/*.md`` (package data).  Every prompt ends with
the "Pułapki Foremki" block, which encodes the mistakes users actually hit in
Foremka 0.4.35.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from importlib import resources as package_resources
from typing import Any

from mcp import types
from mcp.shared.exceptions import McpError

from .catalog import REFERENCE_LANGUAGES
from .checks import PRINTERS
from .redact import redact
from .upstream import UpstreamError, result_json

logger = logging.getLogger(__name__)

PITFALLS = """
## Pułapki Foremki

- **Y jest osią wysokości.** CadQuery ma Z do góry; Foremka mapuje CadQuery Z → Y, więc
  `box(60, 40, 8)` mierzy `[60, 8, 40]`. Wymiary sprawdzaj przez `measure`, nie z obrazka.
- **Skrypty są dopisywane.** Ten sam kod uruchomiony dwa razy zrobi drugą bryłę. Przebudowę
  istniejącej części uruchamiaj z `replaces=true`.
- **Nazwy brył są polskie** (`Bryła1`, `Prostopadłościan1`). Nie zakładaj angielskich nazw.
- **Zmienne nie przetrwają** między wywołaniami `run_script`; sięgaj do geometrii po nazwie.
- **Zapisuj tylko za zgodą użytkownika.** Projekt nie zapisuje się sam; użyj `save_project`.
- **Najpierw `reference`.** Przeczytaj odpowiedni język/workspace, zanim napiszesz skrypt.
""".strip()


@dataclass(frozen=True)
class PromptSpec:
    name: str
    description: str
    arguments: tuple[tuple[str, str, bool], ...]  # (name, description, required)
    body: str


PROMPTS: tuple[PromptSpec, ...] = (
    PromptSpec(
        name="czesc_do_druku_3d",
        description="Polish end-to-end flow: design a printable part and verify it fits the printer.",
        arguments=(
            ("opis", "Co ma powstać (wymiary, funkcja, materiał).", True),
            ("drukarka", "Preset drukarki, np. prusa_mk4.", False),
            ("material", "Materiał z listy Foremki.", False),
        ),
        body="czesc_do_druku_3d",
    ),
    PromptSpec(
        name="czesc_parametryczna",
        description="Polish flow: a parametric Foremka-language part driven by param().",
        arguments=(
            ("opis", "Co ma powstać.", True),
            ("parametry", "Wartości parametrów, np. szerokosc=60, wysokosc=8.", False),
        ),
        body="czesc_parametryczna",
    ),
    PromptSpec(
        name="przeglad_wizualny",
        description="Polish flow: visual review loop with views and measure.",
        arguments=(("cel", "Na co szczególnie patrzeć.", False),),
        body="przeglad_wizualny",
    ),
    PromptSpec(
        name="rodzina_wariantow",
        description="Polish flow: generate a parameter matrix with foremka_export_variants.",
        arguments=(("parametry_macierz", "Macierz, np. szerokosc=40,60,80.", True),),
        body="rodzina_wariantow",
    ),
    PromptSpec(
        name="import_step_i_analiza",
        description="Polish flow: import a STEP/IGES model and analyse it.",
        arguments=(("sciezka", "Absolutna ścieżka do pliku .step/.stp/.iges/.igs.", True),),
        body="import_step_i_analiza",
    ),
    PromptSpec(
        name="rysunek_techniczny",
        description="Polish flow: technical drawing with the drawing workspace.",
        arguments=(("widoki", "Jakie widoki są potrzebne.", False),),
        body="rysunek_techniczny",
    ),
    PromptSpec(
        name="meble_i_kuchnia",
        description="Polish flow: furniture/kitchen work through the furniture workspace.",
        arguments=(("pomieszczenie", "Pomieszczenie i ograniczenia.", True),),
        body="meble_i_kuchnia",
    ),
    PromptSpec(
        name="blacha",
        description="Polish flow: sheet-metal part with flange/unfold/flat_pattern.",
        arguments=(("opis", "Element z blachy i jego wymiary.", True),),
        body="blacha",
    ),
)

_BY_NAME = {spec.name: spec for spec in PROMPTS}


def list_prompts() -> list[types.Prompt]:
    return [
        types.Prompt(
            name=spec.name,
            description=spec.description,
            arguments=[
                types.PromptArgument(name=name, description=description, required=required)
                for name, description, required in spec.arguments
            ],
        )
        for spec in PROMPTS
    ]


def prompt_text(name: str) -> str:
    return (
        package_resources.files("foremka_cad_mcp")
        .joinpath("prompts_pl", f"{name}.md")
        .read_text(encoding="utf-8")
    )


def render_prompt(spec: PromptSpec, arguments: dict[str, str]) -> str:
    body = prompt_text(spec.body)
    for key, value in arguments.items():
        body = body.replace("{{" + key + "}}", value)
    unresolved = body.count("{{")
    if unresolved:
        body = body.replace("{{", "").replace("}}", "")
    optional = [name for name, _, required in spec.arguments if not required]
    for name in optional:
        body = body.replace("- " + name + ": \n", "")
    return body.rstrip() + "\n\n" + PITFALLS + "\n"


async def get_prompt(name: str, arguments: dict[str, str] | None, ctx: Any) -> types.GetPromptResult:
    spec = _BY_NAME.get(name)
    if spec is None:
        raise McpError(types.ErrorData(code=types.INVALID_PARAMS, message=f"unknown prompt {name!r}"))
    supplied = {key: str(value) for key, value in (arguments or {}).items()}
    for argument_name, _, required in spec.arguments:
        if required and not supplied.get(argument_name, "").strip():
            raise McpError(
                types.ErrorData(
                    code=types.INVALID_PARAMS,
                    message=f"prompt {name!r} requires argument {argument_name!r}",
                )
            )
    known = {argument_name for argument_name, _, _ in spec.arguments}
    unknown = sorted(set(supplied) - known)
    if unknown:
        raise McpError(
            types.ErrorData(
                code=types.INVALID_PARAMS,
                message=f"prompt {name!r} got unknown argument(s): {', '.join(unknown)}",
            )
        )
    text = render_prompt(spec, supplied)
    return types.GetPromptResult(
        description=spec.description,
        messages=[
            types.PromptMessage(
                role="user", content=types.TextContent(type="text", text=text)
            )
        ],
    )


async def complete(
    ref: types.PromptReference | types.ResourceTemplateReference,
    argument: types.CompletionArgument,
    ctx: Any,
) -> types.Completion | None:
    values: list[str] = []
    if isinstance(ref, types.ResourceTemplateReference):
        if "reference" in ref.uri and argument.name == "language":
            values = list(REFERENCE_LANGUAGES)
    elif isinstance(ref, types.PromptReference):
        if argument.name == "drukarka":
            values = sorted(PRINTERS)
        elif argument.name == "material":
            values = await _materials(ctx)
    prefix = argument.value.strip().lower()
    if prefix:
        values = [value for value in values if value.lower().startswith(prefix)]
    return types.Completion(values=values[:100], total=len(values))


async def _materials(ctx: Any) -> list[str]:
    if ctx is None:
        return []
    try:
        payload = result_json(await ctx.upstream.call_tool("status", {}))
    except UpstreamError:
        return []
    except Exception:  # pragma: no cover - defensive
        logger.debug("could not read materials for completion", exc_info=True)
        return []
    materials = payload.get("materials")
    if not isinstance(materials, list):
        return []
    return [redact(str(item)) for item in materials if isinstance(item, str)]
