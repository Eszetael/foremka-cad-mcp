# foremka-cad-mcp

**Polski** · [English](README.en.md)

**Sterowanie Foremka CAD z każdego agenta AI** — przez protokół MCP (Model Context Protocol), z checkpointami, porównaniem plików `.fmk` w gicie, paczkami wydawniczymi i kontrolą projektu pod druk 3D.

![Przekładnia planetarna o zębach skośnych wygenerowana przez foremka-cad-mcp w Foremka CAD](docs/assets/przekladnia-render.jpg)

To niezależny serwer MCP działający po stdio: przekazuje bez zmian 24 narzędzia Foremki i dokłada własne 14 (cykl życia programu, pliki, checkpointy, lokalne porównywanie i odczyt siatek z `.fmk`, paczki wydawnicze, warianty parametrów, kontrole pod druk 3D). Nie zastępuje wbudowanego serwera MCP Foremki ani nie zmienia jej instalacji.

```bash
uvx --from git+https://github.com/Eszetael/foremka-cad-mcp foremka-cad-mcp
```

Szczegóły: [Jak to działa](#jak-to-działa) · [Szybki start](#szybki-start).

## Przykłady wygenerowane na żywo przez MCP

Wszystkie poniższe modele, wizualizacje 3D i arkusze rysunkowe zostały zbudowane i zweryfikowane w całości przez agenta AI korzystającego z `foremka-cad-mcp` (wraz z pomiarami `measure`/`inspect_body`, kontrolą kolizji i eksportem):

| Trudna geometria 3D (skręcone wyciągnięcie po przekrojach + żebra + gwint M42) | Wspornik łożyskowy WL-608 (z rysunku technicznego, 0,00 mm) | Arkusz rysunku technicznego ISO 7200 (A4, PL) |
|---|---|---|
| ![Dyfuzor turbinowy — 6 rzutów](docs/assets/dyfuzor-views.png) | ![Wspornik łożyskowy WL-608 — 6 rzutów](docs/assets/wspornik-views.png) | ![Wspornik łożyskowy WL-608 — rysunek techniczny A4](docs/assets/wspornik-rysunek.jpg) |

| Zamknięta pętla MES/FEM dla druku 3D FDM (`fdm-pla`) | Blacha gięta (`unfold → cięcie przez gięcie → refold + rozwinięcie`) | Ażur generatywny `voronoi_2d` + napis 3D `emboss` na walcu |
|---|---|---|
| ![Anizotropowe MES/FEM dla FDM PLA — mapa naprężeń von Misesa](docs/assets/fem-stress.jpg) | ![Blacha gięta z wycięciem przez linię gięcia i rozwinięciem 2D](docs/assets/sheet-metal.jpg) | ![Płyta Voronoi i zawinięty napis 3D na powierzchni walcowej](docs/assets/voronoi-emboss.jpg) |

| Robotyka: dwutarczowa przekładnia cykloidalna 11:1 (22 bryły) | Konstrukcja spawana 3D (SHS 40×40×3 + węzłówki + spoiny) | CNC CAM: podcięcia `dogbone` + ścieżki 3D + G-code Fanuc |
|---|---|---|
| ![Dwutarczowa przekładnia cykloidalna 11:1](docs/assets/cykloidalna-render.jpg) | ![Rama spawana 3D ze spoinami pachwinowymi i listą cięć](docs/assets/rama-spawana.jpg) | ![Ścieżki narzędzia CNC 2,5D w półfabrykacie aluminiowym](docs/assets/cam-cnc.jpg) |

| Elektronika 3D: dwustronne PCB z listy połączeń SPICE (17 brył 3D, 0 błędów ERC/DRC) | Kuchnia parametryczna L + wyspa (rozkrój 90%, kosztorys PLN) |
|---|---|
| ![Dwustronna płytka PCB w widoku 3D: laminat FR4, miedź, otwory, kondensator, LED i rezystory](docs/assets/eda-pcb-3d.jpg) | ![Zabudowa kuchenna L z wyspą, słupkami AGD i blatami dębowymi](docs/assets/kuchnia-meble-3d.jpg) |

| UAV szybowiec 1,6 m — aerodynamika VLM (`L/D 19,91`) | Wirnik pompy odśrodkowej + hydraulika (`η 56,2%`) | Progresywne pękanie FDM PLA (`86,28 N`) |
|---|---|---|
| ![Szybowiec UAV 1,6 m — 3D rozkład siły nośnej i ślad wirowy](docs/assets/uav-aero-vlm.jpg) | ![Wirnik pompy odśrodkowej — 6 łopatek B-spline i hydraulika](docs/assets/wirnik-rotor.jpg) | ![Progresywne pękanie karbowanego wspornika FDM PLA — powierzchnia przełomu](docs/assets/pekanie-fracture.jpg) |

| Rozstrzelony mechanizm różnicowy (8 brył) | Architektura BIM — dom dwukondygnacyjny (PN-ISO 9836) | Rzut parteru 1:50 + dokumentacja A1 |
|---|---|---|
| ![Mechanizm różnicowy stożkowy w widoku rozstrzelonym](docs/assets/dyferencjal-render.jpg) | ![Dom dwukondygnacyjny 3D — działka, taras, balkon, dach 32°](docs/assets/budynek-bim-3d.jpg) | ![Rzut parteru 1:50 z zestawieniem powierzchni PN-ISO 9836](docs/assets/budynek-rzut.jpg) |

| Śmigło 10×4,5 NACA 4412 — BEMT (`T 11,15 N`) | Kamerton S235 — modal FEM (`440,4 Hz`) | Yagi 5-el. 145 MHz — NEC-2 (`SWR 1,000`) |
|---|---|---|
| ![Śmigło 10×4,5 NACA 4412 — 2 łopaty, BEMT w zawisie i w locie](docs/assets/propeller-bemt.jpg) | ![Kamerton stalowy S235 — mod A4 440,4 Hz i walidacja solvera](docs/assets/modal-fem-3d.jpg) | ![Antena Yagi 5-elementowa 145 MHz nad gruntem — NEC-2](docs/assets/yagi-rf-3d.jpg) |

<details>
<summary>Szczegóły i liczby z 19 przykładów</summary>

- **Przekładnia planetarna (wyżej):** 6 zazębionych brył o zębach skośnych 15° (`planetary_gear` + `color` + `move`), weryfikacja luzu międzyzębnego `measure(interference=…)` = `0,0666 mm` bez kolizji.
- **Dyfuzor turbinowy (80 operacji):** 3-przekrojowy skręcony `loft` (kwadrat → ośmiokąt → koło, `twist: 20°`), 4 żebra w szyku biegunowym, 4 otwory pogłębiane M6, 6 otworów kołnierzowych i modelowany gwint zewnętrzny **M42 × 4,5**; ekstrakcja `foremka_fmk_extract_mesh` bez uruchamiania Foremki → binarny STL (10 120 trójkątów).
- **Wspornik łożyskowy WL-608 (15 parametrów `param()`):** gniazdo łożyska 608 (`Ø22,00 × 7,00 mm`), otwór przelotowy `Ø12,00`, kanał smarowy `Ø4,00`, `4× Ø6,60` w rozstawie `76×28 mm`, `foremka_check_design` (`passed: true`), `foremka_export_variants` (`L=100/120` z przywróceniem parametrów) oraz automatyczny arkusz A4 ISO 7200 (`drawing`).
- **Zamknięta pętla optymalizacji FDM MES/FEM (`simulation`):** anizotropowy `fdm-pla` (25% `gyroid`, 3 obrysy, warstwy 0,2 mm, obciążenie `150 N`): iteracja 1 (`arm_t=4 mm`, `rib_t=3 mm`) → `Safety Factor = 0,546` (siła niszcząca `81,9 N`, pęka); po `foremka_checkpoint` i `set_parameter` (`8 mm / 8 mm`) → `Safety Factor = 1,76`, siła niszcząca **`264,6 N`**, naprężenia `28,34 MPa`, ugięcie `1,43 mm` w 0,6 s na przeliczenie!
- **Blacha gięta ze współczynnikiem K=0,44:** dwa zagięcia 90° (`flange`) → `unfold` → wycięcie otworu prosto przez linię gięcia → `refold` + płaskie rozwinięcie `flat_pattern` (`202,19 × 2 × 70 mm`) z liniami gięcia pod laser.
- **Ażur `voronoi_2d` + zawinięty `emboss` na walcu:** 24-komórkowa płyta generatywna o stałej szerokości żeberek 2,8 mm i wypukły napis 3D owinięty na zakrzywionej tulei.
- **Przekładnia cykloidalna 11:1 (`cycloidal_drive`):** kompletne złożenie 22 brył (2 tarcze cykloidalne, mimośród, 12 rolek obudowy, 6 trzpieni wyjściowych i korpus).
- **Konstrukcja spawana 3D (`structure_member` + `gusset` + `end_cap` + `weld`):** rama z profili `SHS 40x40x3` ciętych pod kątem 45°, 4 węzłówki `BL 6×90×90`, 4 stopy montażowe `BL 8×90×90`, automatyczne spoiny pachwinowe `a=4 mm` i lista cięć `cut_list()` z masami.
- **Pełna ścieżka CAD → CNC CAM (`dogbone` + `cam`):** aluminiowy korpus z automatycznymi podcięciami naroży `dogbone` pod frez Ø6 3-ostrzowy → planowanie `face` + kieszeń `pocket2d` → symulacja skrawania (`collisions: none`, `gougeMm: 0`, czas `120 s`) → postprocesor **Fanuc ISO (382 linie gotowego G-code `O1001`)**.
- **PCB 3D z listy połączeń SPICE (`electronics`):** schemat z listy połączeń SPICE → ERC 0 błędów → symulacja `ngspice` (`op` + `tran`) → automatyczne trasowanie dwuwarstwowego PCB (17 ścieżek, 0 niepoprowadzonych) → DRC 0 błędów → `board_to_cad` 17 brył 3D: laminat FR4, miedź, otwory, kondensator, LED, rezystory.
- **Aerodynamika VLM (`simulation` `aero`, `NeuralFoil`):** Szybowiec UAV 1,6 m (`CadQuery`: wyciągnięcie po przekrojach i profile splajnowe), wyważony akumulatorem LiPo 4S 260 g na stabilny zapas stateczności **+11,6% MAC** (`SC` przed `PN`), doskonałość **`L/D = 19,91`** przy `α = 4,5° / 15 m/s` (`CL = 0,607`, siła nośna `20,51 N`, `V_stall = 7,04 m/s`), z 3D rozkładem siły nośnej i śladem wirowym.
- **Wirnik pompy odśrodkowej + hydraulika (`rotor`):** 6 gładkich zakrzywionych łopatek B-spline + stożkowa piasta z rowkiem wpustowym (`D2 = 109 mm`) + automatyczny solver hydrauliczny Wiesnera/Gülicha przy 2900 RPM w wodzie (`Q = 2,11 m³/h`, wysokość podnoszenia `H = 13,36 m`, `Δp = 130,8 kPa`, sprawność `η = 56,2%`, `NPSHr = 1,08 m`).
- **Progresywna symulacja pękania (`simulation` `fracture`):** Karbowany wspornik `fdm-pla` obciążany krokowo przez **25 kroków** aż do fizycznego rozerwania na dwie części (`separated: true`, szczytowa siła pęknięcia `86,28 N`) z widoczną 3D powierzchnią przełomu.
- **Rozstrzelony mechanizm różnicowy (`differential`):** 8 brył w zazębieniu stożkowym (koło talerzowe 40z, wałek atakujący 12z, dwa koła koronowe 16z, dwa satelity 10z, dwuczęściowy kosz odsunięty w widoku rozstrzelonym).
- **Architektura BIM (`building`, PN-ISO 9836):** Dwukondygnacyjny dom z działką, podjazdem, tarasem, szklaną balustradą balkonu, dachem dwuspadowym 32°, 6 arkuszami dokumentacji budowlanej A1 (rzut parteru 1:50) i zestawieniem powierzchni netto/użytkowej wg PN-ISO 9836.
- **Kuchnia parametryczna z wyspą (`furniture`):** Zabudowa L + wyspa, słupki AGD, zlew pod oknem, płyta indukcyjna, blaty dębowe, rozkrój gilotynowy (**90% wykorzystania płyty 18 mm**, 6 arkuszy), pełna lista okuć i kosztorys w PLN (`13 014,90 zł netto / 16 008,33 zł brutto`).
- **Śmigło 10×4,5 NACA 4412 (BEMT, `simulation` `rotor` osiowy):** 2 łopaty, `D = 252 mm`, karbon; przy 8500 rpm w zawisie (`static`): ciąg `T = 11,15 N`, moment `Q = 0,160 N·m`, moc `P = 142 W`, `CT = 0,112`, `CP = 0,040`, `FM = 0,75`; przy 12 m/s: `T = 5,89 N`, `η = 61,3%`; najlepsza sprawność `64,7%` przy 13,8 m/s (kontrola ręczna: `T = CT·ρ·n²·D⁴`, `P = CP·ρ·n³·D⁵`).
- **Kamerton stalowy S235 — modal FEM (`simulation`):** widełki `6×8 mm`, mod przeciwfazowy w płaszczyźnie `f = 440,4 Hz` (A4, +1,5 centa) po strojeniu długości widełek `106,7 → 95,2 mm`; solver zweryfikowany na wsporniku utwierdzonym względem Eulera-Bernoulliego: `440,85 Hz` wobec `440,3 Hz` (+0,12%).
- **Antena Yagi 5-elementowa 145 MHz — NEC-2 + `antenna_optimize`:** `10 m` nad rzeczywistym gruntem, impedancja `46,6 + j0,2 Ω` (SWR 1,07) → `50,0 + j0,01 Ω` (SWR `1,000`) w 46 przeliczeniach; zysk `15,4 dBi` nad gruntem, `F/B = 19,8 dB`, `SWR ≤ 1,31` w paśmie 143–147 MHz (`1,26` / `1,30` na krańcach).

</details>

## Co to daje?

1. **Wszystkie 24 narzędzia Foremki** (`run_script`, `measure`, `views`, `save_project`, `history`, `cam`, `ui`, …) przez stdio MCP, z autostartem, rotacją tokenu i zmianą portu.
2. **Rzeczy spoza edytora:** checkpointy `.fmk`, porównywanie plików i wyciąganie siatek bez uruchamiania Foremki, paczka STEP/3MF/STL + raport, rodzina wariantów z gwarantowanym przywróceniem parametrów, kontrole pod druk 3D.
3. **Pełny protokół MCP:** 6 zasobów + szablon, 8 polskich promptów, completions, elicitation, structured output, logi i obsługa długich wywołań (`stillRunning`).

## Jak to działa

```mermaid
flowchart LR
    A[Agent AI / klient MCP] -- stdio JSON-RPC --> B[foremka-cad-mcp]
    B -- HTTP POST /api/mcp --> C[zaplecze Foremki :47616]
    B -- autostart --> D[foremka-desktop]
    B -- lokalnie --> E[.fmk: odczyt / porównanie / siatka]
    B -- 0600 --> F[pamięć podręczna katalogu narzędzi]
    C -- most SSE --> G[okno edytora]
```

Serwer nie zmienia instalacji Foremki. Z katalogu danych użytkownika (`~/.config/Foremka`) czyta wyłącznie `mcp-local.json` (port i token); jedyny zapis to `window-state.json`, odtwarzany z kopii zrobionej tuż przed wymuszonym twardym zamknięciem (`foremka_shutdown(force=true)`), żeby zachować geometrię okna. Nie zawiera tekstów producenta: katalog 24 narzędzi jest pobierany z działającej Foremki i zapisywany w pamięci podręcznej użytkownika (tryb `0600`).

## Wbudowany serwer Foremki a ta nakładka

| Cecha | Wbudowany HTTP MCP Foremki | foremka-cad-mcp |
|---|---|---|
| Narzędzia modelowania | 24 | 24 (przekazane bez zmian) |
| Uruchamianie i zatrzymywanie programu, otwieranie plików | — | ✅ |
| Checkpointy i przywracanie | — | ✅ |
| Porównanie `.fmk` i `git diff` | — | ✅ (bez uruchamiania Foremki) |
| STL z pamięci podręcznej `.fmk` bez interfejsu graficznego | — | ✅ (eksperymentalne) |
| Paczka wydawnicza + raport | — | ✅ |
| Warianty parametrów z przywróceniem | — | ✅ |
| Kontrola pod druk 3D | — | ✅ |
| Zasoby, prompty, completions | — | ✅ |
| Elicitation (pytanie do człowieka) | — | ✅ |
| Autostart, rotacja tokenu, zmiana portu | — | ✅ |

## Szybki start

```bash
uvx --from git+https://github.com/Eszetael/foremka-cad-mcp foremka-cad-mcp
```

Z repozytorium:

```bash
git clone https://github.com/Eszetael/foremka-cad-mcp.git <ścieżka/do/foremka-cad-mcp>
cd <ścieżka/do/foremka-cad-mcp>
uv sync
uv run foremka-cad-mcp
```

Bez argumentów binarka jest serwerem stdio. Podkomendy `fmk` działają bez uruchamiania Foremki (patrz „Git dla CAD”).

## Konfiguracja klientów

**Claude Desktop** (`claude_desktop_config.json`):

```json
{"mcpServers": {"foremka-cad": {
  "command": "uvx",
  "args": ["--from", "git+https://github.com/Eszetael/foremka-cad-mcp", "foremka-cad-mcp"]
}}}
```

**Claude Code:**

```bash
claude mcp add foremka-cad -- uvx --from git+https://github.com/Eszetael/foremka-cad-mcp foremka-cad-mcp
```

**Cursor** (`~/.cursor/mcp.json`):

```json
{"mcpServers": {"foremka-cad": {"command": "uvx", "args": ["--from", "git+https://github.com/Eszetael/foremka-cad-mcp", "foremka-cad-mcp"]}}}
```

**OpenCode** (`opencode.json`):

```json
{"mcp": {"foremka-cad": {"type": "local", "command": ["uvx", "--from", "git+https://github.com/Eszetael/foremka-cad-mcp", "foremka-cad-mcp"], "enabled": true}}}
```

**Orca** (z katalogu repozytorium):

```bash
orca bot tools add "uv --directory $PWD run --frozen foremka-cad-mcp" --name foremka-cad
```

## Narzędzia lokalne (14)

| Narzędzie | Do czego |
|---|---|
| `foremka_connection` | Diagnoza połączenia, wersji, projektu i katalogu narzędzi (bez tokenu). |
| `foremka_launch` | Uruchomienie programu i oczekiwanie na edytor; opcjonalnie otwarcie pliku; domyślnie zamyka ekran startowy i dodaje przełączniki zapobiegające dławieniu pracy w tle. |
| `foremka_shutdown` | Zamknięcie tylko Foremki uruchomionej przez ten serwer; `force` najpierw odrzuca zmiany przez `Plik > Nowy`, potem czyści SIGTERM (stan okna zachowany). |
| `foremka_camera` | Dopasowanie modelu (z marginesem), widoki standardowe i powiększenie; powiększenie/margines wymagają opcjonalnego portu DevTools. |
| `foremka_open_file` | Otwarcie `.fmk` albo import STEP/IGES przez panel „Wstaw model”. |
| `foremka_inspect_fmk` | Odczyt `.fmk` bez uruchamiania Foremki: operacje, bryły, parametry, dane binarne, SHA-256. |
| `foremka_checkpoint` | Kopia `.fmk` z etykietą, SHA-256 i przycinaniem starej historii. |
| `foremka_checkpoints` | Lista checkpointów (bez uruchamiania Foremki). |
| `foremka_restore` | Przywrócenie checkpointu z kopią w `restored/` i checkpointem bezpieczeństwa. |
| `foremka_diff_fmk` | Porównanie dwóch `.fmk`: operacje, bryły, parametry, materiały, dane binarne. |
| `foremka_fmk_extract_mesh` | STL/GLB z pamięci podręcznej glTF w `.fmk` (eksperymentalne, bez uruchamiania Foremki). |
| `foremka_release_pack` | STEP/3MF/STL/FMK + `views.png` + `raport.md` + `manifest.json`. |
| `foremka_export_variants` | Rodzina wariantów; parametry zawsze przywracane w `finally`. |
| `foremka_check_design` | Deterministyczne kontrole: bryły, wymiary, pole robocze, masa, przenikanie, filament. |

### Narzędzia Foremki (24, przekazane bez zmian)

`status`, `reference`, `run_script`, `read_model`, `views`, `viewport`, `measure`, `inspect_body`, `get_selection`, `set_parameter`, `delete_parameter`, `save_project`, `open_project`, `undo_last_script`, `stop_script`, `workspace`, `cam`, `electronics`, `simulation`, `drawing`, `furniture`, `building`, `history`, `ui`.

## Zasoby (6 + szablon)

| URI | Treść |
|---|---|
| `foremka://project/status` | Żywy status projektu (JSON). |
| `foremka://project/model` | Projekt jako skrypt języka Foremki. |
| `foremka://project/history` | Historia operacji (JSON). |
| `foremka://project/views.png` | Sześć widoków jako PNG (dane binarne). |
| `foremka://checkpoints` | Lokalna lista checkpointów (bez uruchamiania Foremki). |
| `foremka://guide/pl` | Ten przewodnik w wersji skróconej. |
| `foremka://reference/{language}` | Żywe `reference` dla 11 języków i obszarów roboczych. |

Zasoby nigdy nie uruchamiają Foremki; bez działającego programu zwracają błąd MCP.

## Prompty (8, po polsku)

`czesc_do_druku_3d`, `czesc_parametryczna`, `przeglad_wizualny`, `rodzina_wariantow`, `import_step_i_analiza`, `rysunek_techniczny`, `meble_i_kuchnia`, `blacha`.

Każdy zawiera blok **„Pułapki Foremki”**: Y jest osią wysokości (CadQuery Z → Y), skrypty są dopisywane (`replaces=true`), nazwy brył są polskie, wymiary czytaj z `measure`, zapisuj tylko za zgodą. Completions podpowiadają materiały z `status.materials`, gotowe ustawienia drukarek i języki `reference`.

## Git dla CAD

`.gitattributes` (jest w repo):

```gitattributes
*.fmk diff=foremka
```

Jednorazowa konfiguracja:

```bash
git config diff.foremka.textconv "foremka-cad-mcp fmk textconv"
```

Od teraz `git diff` na `.fmk` pokazuje czytelne linie (operacje, bryły, parametry). Podglądy:

```bash
foremka-cad-mcp fmk info <plik.fmk>
foremka-cad-mcp fmk diff <a.fmk> <b.fmk>
foremka-cad-mcp fmk mesh <plik.fmk> <out.stl>
```

## Bezpieczeństwo

- **Checkpointy** to zwykłe kopie `.fmk`; nie zmieniają dokumentu ani celu zapisu. Katalog `checkpoints/` ma tryb `0700`, pliki `0600`.
- **Przywracanie** zawsze kopiuje checkpoint do `restored/` i najpierw robi checkpoint bezpieczeństwa; przy niezapisanych zmianach pyta człowieka (elicitation), a bez wsparcia klienta wymaga `discard=true`.
- **Autostart** uruchamia tylko oficjalny program uruchamiający; `foremka_shutdown` zamyka wyłącznie proces uruchomiony przez ten serwer.
- **Token** `fml_…` nigdy nie trafia do logów, wyników ani commitów (redakcja także w zagnieżdżonych błędach i śladach stosu).
- Serwer nie zapisuje plików `.fmk` samodzielnie, nie używa CDP ani wewnętrznego REST API.

## Zmienne środowiskowe

| Zmienna | Domyślnie | Znaczenie |
|---|---|---|
| `FOREMKA_USER_DATA` | `$XDG_CONFIG_HOME/Foremka` / `~/.config/Foremka` | Katalog z `mcp-local.json`. |
| `FOREMKA_LAUNCHER` | automatycznie (program uruchamiający, AppImage, ścieżki systemowe) | Program do uruchomienia. |
| `FOREMKA_EXTRA_ARGS` | puste | Dodatkowe argumenty programu uruchamiającego. |
| `FOREMKA_BACKGROUND_FLAGS` | `1` | Dodaje `--disable-renderer-backgrounding`, `--disable-backgrounding-occluded-windows`, `--disable-background-timer-throttling`, żeby `viewport` nie był opóźniony w tle; `0` wyłącza. |
| `FOREMKA_CDP_PORT` | brak | Opcjonalny port DevTools (albo `0` = losowy) dla powiększenia kamery i marginesu `foremka_camera`; domyślnie wyłączony. |
| `FOREMKA_DISMISS_WELCOME` | `1` | Domyślne zamykanie ekranu „Witaj w Foremce” i wyboru układu po starcie (`0` wyłącza). |
| `FOREMKA_LAUNCH_LOG` | `$XDG_STATE_HOME/foremka-cad-mcp/foremka.log` | Plik, do którego trafia `stdout`/`stderr` Foremki uruchomionej przez serwer; jego ostatnie linie (po redakcji tokenu) wracają w wynikach błędów startu i otwierania pliku. |
| `FOREMKA_MCP_URL` / `FOREMKA_MCP_TOKEN` | brak | Nadpisanie endpointu/tokenu. |
| `FOREMKA_AUTOSTART` | `1` | Autostart przy pierwszym wywołaniu. |
| `FOREMKA_START_TIMEOUT_S` | `60` | Czas oczekiwania na edytor. |
| `FOREMKA_CALL_TIMEOUT_S` | `300` | Limit jednego wywołania Foremki. |
| `FOREMKA_AUTO_CHECKPOINT` | `1` | Checkpoint przed operacjami niszczącymi. |
| `FOREMKA_AUTO_CHECKPOINT_MIN_S` | `60` | Minimalny odstęp autocheckpointów. |
| `FOREMKA_CHECKPOINT_DIR` | `$XDG_STATE_HOME/foremka-cad-mcp/checkpoints` | Magazyn checkpointów. |
| `FOREMKA_CHECKPOINT_KEEP` | `30` | Ile checkpointów trzymać. |
| `FOREMKA_WAIT_LONG_CALLS_S` | `600` | Czekanie na wynik `stillRunning` (0 wyłącza). |
| `FOREMKA_CACHE_DIR` | `$XDG_CACHE_HOME/foremka-cad-mcp` | Pamięć podręczna katalogu narzędzi. |
| `FOREMKA_MCP_LOG_LEVEL` | `WARNING` | Poziom logów (stderr). |

## Platformy

- **Linux** — zweryfikowany (Wayland/X11, program uruchamiający i AppImage).
- **Windows** — eksperymentalny: `%APPDATA%\Foremka`, `%LOCALAPPDATA%\Programs\Foremka\Foremka.exe`, wersja przenośna (`portable.txt` → `data`, port 47626). Zgłaszaj problemy.
- **macOS** — eksperymentalny: `~/Library/Application Support/Foremka`, `/Applications/Foremka.app`.

CI uruchamia testy bez Foremki (z atrapą jej serwera) na wszystkich trzech systemach; testy na działającej Foremce uruchamia się lokalnie.

## FAQ

**Czy to oficjalny dodatek Foremki?** Nie. To niezależny projekt; Foremka CAD jest produktem jej autora. Łączymy się wyłącznie przez publiczny, lokalny kontrakt MCP.

**Do kogo należą nazwy „Foremka” i „Foremka CAD”?** Do autora programu. Ten projekt jest niezależny i niepowiązany z autorem Foremki; używamy tych nazw tylko po to, by powiedzieć, z jakim programem współpracujemy.

**Czy potrzebuję Foremki uruchomionej?** Tak — narzędzia modelują w prawdziwym edytorze. Serwer potrafi ją uruchomić (`foremka_launch`), ale nie ma trybu pracy bez okna.

**Czy mogę używać kilku klientów naraz?** Tak, ale współdzielą sesję edytora. Autocheckpointy chronią dokument; wyniki `stillRunning` są przechwytywane przez lokalną skrzynkę wyników w nakładce, żeby nie ginęły.

**Dlaczego porównanie `.fmk` nie pokazuje danych binarnych?** Domyślnie porównujemy operacje, bryły i parametry; `include_blobs=true` dodaje skróty danych binarnych.

**Czy STL z `.fmk` jest dokładny?** To pamięć podręczna siatki zapisana przez Foremkę (eksperymentalne). Gdy pamięci podręcznej brakuje, narzędzie zwraca `mesh_cache_missing` zamiast zgadywać.

**Dlaczego `foremka_open_file` czasem nie otwiera pliku w działającej Foremce?** Foremka 0.4.35 ma znany problem z przekazywaniem plików do już uruchomionej instancji (`second-instance`): plik trafia do kolejki, ale edytor może go nie otworzyć. Plik podany przy starcie programu otwiera się niezawodnie, dlatego `foremka_launch(file=…)` i autostart przekazują plik w argumentach startowych. Przy działającej Foremce `foremka_open_file`/`foremka_restore` nadal korzystają z przekazania do instancji — jeśli panel się nie pojawi, zamknij i uruchom program przez `foremka_launch(file=…)`.

## Rozwój

```bash
uv sync
uv run ruff check src tests scripts
uv run pytest -q                         # w pełni offline (atrapa upstreamu)
FOREMKA_LIVE=1 uv run pytest tests/live -v
uv run python scripts/smoke_stdio.py
uv build
```

Wydania to GitHub Releases z kołem i archiwum źródłowym (sdist; `dist/*.whl`, `dist/*.tar.gz`) dołączonymi do tagu; pakiet nie jest publikowany w PyPI.

`scripts/snapshot_upstream.py` odświeża wyłącznie lokalną pamięć podręczną (`0600`); `--out` zapisuje lokalny JSON na wyraźne życzenie i nie należy go commitować bez zgody autora Foremki.

## Licencja

MIT (plik `LICENSE`). Projekt niezależny; nazwa Foremka należy do jej autora. Jeśli jesteś autorem Foremki i chcesz zmienić sposób integracji — otwórz issue w repozytorium.
