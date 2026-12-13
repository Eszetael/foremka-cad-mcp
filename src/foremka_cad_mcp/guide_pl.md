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

## Sterowanie programem

- `foremka_connection` — diagnostyka bez uruchamiania: czy Foremka jest zainstalowana i
  działa, gdzie leży `mcp-local.json`, na jakim porcie, jaki projekt jest otwarty i czy ma
  niezapisane zmiany.
- `foremka_launch` — uruchamia Foremkę i czeka na połączenie edytora. Domyślnie zamyka
  ekran „Witaj w Foremce” (`dismiss_welcome=false` wyłącza) i dodaje przełączniki
  anty-throttling Chromium, żeby `viewport` nie był opóźniony w tle
  (`FOREMKA_BACKGROUND_FLAGS=0` wyłącza).
- `foremka_open_file` — otwiera `.fmk` albo importuje STEP/IGES do działającego edytora;
  zastępuje bieżący dokument, a niezapisane zmiany porzuca tylko z `discard=true`.
- `foremka_camera` — dopasowanie modelu i standardowe widoki poleceniami Foremki; zoom
  i margines dopasowania wymagają opcjonalnego portu DevTools `FOREMKA_CDP_PORT`.

## Zasady bezpieczeństwa

- Serwer nie zmienia instalacji Foremki. Z `~/.config/Foremka` czyta wyłącznie
  `mcp-local.json`; jedyny zapis to odtworzenie `window-state.json` z kopii zrobionej
  przed wymuszonym zamknięciem.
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
