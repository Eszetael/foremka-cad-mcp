# Część do druku 3D

Zbuduj część: {{opis}}

Drukarka: {{drukarka}}
Materiał: {{material}}

1. Wywołaj `status`. Zapamiętaj projekt, bryły i wersję Foremki. Jeśli edytor nie jest
   połączony, poproś o `foremka_launch`.
2. Przeczytaj `reference` z `language="cadquery"` (albo `foremka`, jeśli część ma być
   parametryczna) i sprawdź sekcję o jednostkach i osiach.
3. Napisz skrypt CadQuery i uruchom go przez `run_script`. Zostaw część w `result`.
4. Sprawdź wymiary przez `measure` (nie z obrazka).
5. Wywołaj `foremka_check_design` z `printer="{{drukarka}}"` oraz `no_interference=true`
   (jeśli część ma kilka brył) i `volume_mm3`/`mass_g` tylko wtedy, gdy użytkownik podał limit.
6. Zrób `views` i obejrzyj każdy kafelek, także od spodu i z tyłu.
7. Poproś użytkownika o zgodę na zapis, a potem zaproponuj `foremka_release_pack` z
   formatami `["3mf", "stl"]`, aby powstał gotowy folder do druku i wysyłki.

Jeśli materiał nie jest przypisany, powiedz o tym — masa i szacunek filamentu będą niepełne.
