# Foremka CAD + MCP — szybki przewodnik (PL)

Ten serwer to niezależny projekt. Nie jest produktem ani oficjalnym dodatkiem autora
Foremki. Łączy się z **wbudowanym lokalnym serwerem MCP Foremki** tylko przez oficjalny
kontrakt HTTP i dodaje rzeczy, których on nie ma: checkpointy, diff `.fmk`, paczki
wydawnicze, warianty, kontrole projektowe i pełny protokół MCP (zasoby, prompty).

## Pierwsze kroki

1. `status` — sprawdź, czy edytor jest połączony i jaki projekt jest otwarty.
2. `reference` — przeczytaj dokumentację języka (`cadquery` albo `foremka`).
3. Pracuj przez `run_script`, a wymiary sprawdzaj `measure`. Obrazki (`views`) służą do
   oceny wyglądu, nie do mierzenia.
4. Przed ryzykowną operacją zrób `foremka_checkpoint`.
5. Gotową część zapisz przez `save_project` albo wyślij paczką `foremka_release_pack`.

## Zasady bezpieczeństwa

- Serwer **nigdy** nie zmienia plików instalacji Foremki ani `~/.config/Foremka` poza
  odczytem `mcp-local.json`.
- Checkpoint to zwykła kopia `.fmk`; nie zmienia dokumentu ani celu zapisu.
- `foremka_restore` pyta o zgodę, jeśli projekt ma niezapisane zmiany, i zawsze otwiera
  **kopię** w podkatalogu `restored/`.
- `foremka_shutdown` zamyka tylko Foremkę uruchomioną przez ten serwer.
- Token `fml_…` nigdy nie trafia do logów, wyników ani commitów.

## Skróty

- `foremka_diff_fmk` — porównanie dwóch `.fmk` na poziomie operacji, brył i parametrów.
- `foremka-cad-mcp fmk textconv` — czytelny diff `.fmk` w gicie (`.gitattributes`).
- `foremka_release_pack` — STEP/3MF/STL/FMK + `views.png` + `raport.md` + `manifest.json`.
- `foremka_export_variants` — rodzina wariantów z przywróceniem parametrów w `finally`.
- `foremka_check_design` — deterministyczne kontrole pod druk 3D.

## Gdzie szukać pomocy

- `README.md` — instalacja, konfiguracja, lista narzędzi.
