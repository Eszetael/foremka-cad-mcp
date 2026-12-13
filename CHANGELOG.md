# Zmiany

Wszystkie istotne zmiany w `foremka-cad-mcp` są zapisywane w tym pliku. Plik jest po polsku,
podobnie jak notatki wydania w GitHub Releases, które pochodzą z sekcji danego wydania.

## Nieopublikowane

Porządki w dokumentacji i pakowaniu; bez zmian w działaniu.

### Dodane

- `FOREMKA_LAUNCH_LOG` w tabeli zmiennych środowiskowych w README, z rzeczywistą wartością
  domyślną (`$XDG_STATE_HOME/foremka-cad-mcp/foremka.log`, czyli `foremka.log` obok magazynu
  checkpointów) i znaczeniem: trafia do niego `stdout`/`stderr` Foremki, a jego ostatnie linie
  (po redakcji tokenu) wracają w wynikach błędów startu i otwierania pliku.
- Klasyfikator `Programming Language :: Python :: 3.13`, bo CI testuje Pythona 3.13, oraz
  `authors = [{ name = "Eszetael" }]` (tylko nick z GitHuba, bez adresu e-mail).
- Zasób `foremka://guide/pl` wymienia `foremka_connection` (diagnostyka), `foremka_launch`
  (start Foremki, zamykanie ekranu powitalnego, przełączniki przeciw throttlingowi),
  `foremka_open_file` oraz `foremka_camera` (widoki standardowe i dopasowanie modelu; zoom
  i margines dopasowania wymagają opcjonalnego `FOREMKA_CDP_PORT`).

### Zmienione

- `LICENSE`: właścicielem praw autorskich jest nazwa projektu (`foremka-cad-mcp`), a nie „Foremka CAD”.
- Workflow wydania publikuje wyłącznie w GitHub Releases: zadanie `publish` do PyPI zniknęło,
  zadanie budowania nadal działa na tagach `v*`, a zadanie wydania dołącza paczki wheel
  i sdist do wydania w GitHubie dla danego tagu (tworzy je z notatkami z odpowiedniej sekcji
  CHANGELOG albo dokłada pliki przez `gh release upload --clobber` do istniejącego wydania).
  `workflow_dispatch` z wejściem `tag` potrafi dołączyć pliki do istniejącego wydania.
- Dokumentacja: przełącznik języka w README, blok wstępu z jednolinijkowcem `uvx` i linkami
  do sekcji, scalony układ galerii, notka o znakach towarowych i poprawione zdanie o katalogu
  danych (czytany jest wyłącznie `mcp-local.json`; jedyny zapis to odtwarzany
  `window-state.json`). Dodano tematy repozytorium w GitHubie.
- CHANGELOG jest od teraz po polsku: całość przetłumaczona, a obejścia zachowań Foremki 0.4.35
  wydzielone z „Poprawione” do osobnej sekcji „Obejścia dla Foremki 0.4.35”, żeby nie mylić
  ich z naprawami w naszym kodzie. Notatki wydania w GitHub Releases biorą się z tego pliku,
  więc także są po polsku.

### Poprawione

- CHANGELOG: wpis 0.2.0 miał datę 2026-12-01, ale wydanie ukazało się 2026-12-12.

## 0.2.1 - 2026-12-12

Poprawki znalezione podczas testów na żywo z Foremka CAD 0.4.35.

### Dodane

- `foremka_camera`: dopasowanie modelu do widoku (z opcjonalnym marginesem), skok do widoku
  standardowego i reset widoku przez własne polecenia `ui` Foremki, z ostrzeżeniem, gdy kamera
  się nie zmieniła. Zoom o zadany współczynnik i margines dopasowania opisuje sekcja
  „Obejścia dla Foremki 0.4.35”; do zwykłej pracy nie trzeba portu debugowania.
- `docs/KNOWN_ISSUES.md` opisujący zachowania Foremki 0.4.35 i obejścia po stronie serwera.
- Klasyfikatory Windows i macOS w `pyproject.toml` (CI już pokrywa oba systemy).

### Obejścia dla Foremki 0.4.35

To zachowania samej Foremki, nadal obecne w programie, które serwer obchodzi; szczegóły
w `docs/KNOWN_ISSUES.md`.

- `foremka_shutdown(force=true)` porzuca niezapisany projekt przez własne polecenie
  `Plik > Nowy` Foremki, zanim wyśle SIGTERM, więc proces kończy się czysto w około 0,1 s
  i zachowuje geometrię okna. Jeśli nadal potrzebne jest twarde zabicie, serwer robi kopię
  `window-state.json` i ją odtwarza; wynik mówi, która ścieżka została użyta.
- `foremka_launch` domyślnie dodaje `--disable-renderer-backgrounding`,
  `--disable-backgrounding-occluded-windows` i `--disable-background-timer-throttling`,
  scalane z `FOREMKA_EXTRA_ARGS`. `FOREMKA_BACKGROUND_FLAGS=0` wyłącza te przełączniki.
- Wyniki `viewport` są sprawdzane pod kątem nieświeżej klatki: identyczne bajty obrazu przy
  zmienionych metadanych kamery dodają `staleFrame` i `staleFrameWarning`.
- `foremka_launch` zamyka ekran „Witaj w Foremce” i pierwszy wybór układu, gdy edytor jest
  gotowy. Domyślnie włączone; `dismiss_welcome=false` albo `FOREMKA_DISMISS_WELCOME=0`
  wyłącza.
- Zoom kamery i margines dopasowania: Foremka 0.4.35 nie ma API zoomu, a `view.fit` kadruje
  luźno; polecenia `ui run view.*` są ignorowane w przestrzeni roboczej symulacji. Dlatego
  `foremka_camera` porównuje metadane kamery przed poleceniem i po nim i ostrzega, gdy nic
  się nie zmieniło, a zoom o współczynnik realizuje zdarzeniem kółka myszy przez opcjonalny
  port DevTools (`FOREMKA_CDP_PORT`, domyślnie wyłączony); bez niego zwraca
  `cdp_not_enabled` z wyjaśnieniem.
- Wyniki `simulation`, które kończą się błędem elementu o ujemnej objętości, dostają
  `meshPercentHint` z radą o grubszej lub drobniejszej siatce i wskazaniem
  `docs/KNOWN_ISSUES.md`.
- Skrypty tylko zmieniające nazwę lub materiał nie są już przypisywane serwerowi:
  ostrzeżenie `sameBoundingBox` pochodzi z Foremki i jest udokumentowane jako jej zachowanie.

### Poprawione

- Wymuszone zamknięcie zabija teraz każdy proces pozostawiony w sesji startowej, a nie tylko
  grupę procesów, więc nie zostają procesy pomocnicze Foremki.

### Zmienione

- Wersja podniesiona do 0.2.1.

## 0.2.0 - 2026-12-12

Pierwsze publiczne wydanie.

- Proxy stdio MCP dla wbudowanego serwera lokalnego Foremki (24 narzędzia upstream).
- Narzędzia cyklu życia: diagnostyka połączenia, start, zamknięcie i otwieranie plików.
- Checkpointy, offline'owy diff `.fmk` i ekstrakcja mesh.
- Paczki wydawnicze, rodziny wariantów i deterministyczne kontrole pod druk 3D.
- 6 zasobów plus szablon, 8 polskich promptów, completions, elicitation, structured output
  i obsługa długich wywołań (`stillRunning`).
- Linux zweryfikowany; ścieżki Windows i macOS zaimplementowane i pokryte przez CI.
