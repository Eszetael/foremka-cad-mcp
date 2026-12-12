# Rysunek techniczny

Widoki: {{widoki}}

1. `reference` z `language="drawing"` — najpierw poznaj akcje workspace'u rysunku.
2. `workspace` z `name="drawing"` (albo odpowiednik z listy `status`), potem `drawing`
   z `action="base_view"`/`"projected"` dla potrzebnych widoków.
3. Wymiary i opis zgodnie z życzeniem użytkownika; pamiętaj o polskich nazwach i jednostkach mm.
4. Eksport: `drawing` z `action="export"` i `format="dxf"` (albo `"part_dxf"`, `"pdf"`, `"dwg"`).
   Foremka zwraca DXF **w treści** i ucina go do 20 000 znaków — powiedz o tym użytkownikowi.
5. Jeśli potrzebny jest plik na dysku, zaproponuj zapis projektu `.fmk` i eksport przez
   `save_project` (STEP/3MF/STL), a rysunek pozostaw w Foremce.
6. Nie obiecuj eksportu DXF/PDF bezpośrednio do pliku — w 0.4.35 tego nie ma.
