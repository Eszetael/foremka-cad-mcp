# Część parametryczna

Zbuduj parametryczną część: {{opis}}

Parametry: {{parametry}}

1. Wywołaj `status` i `reference` z `language="foremka"`. Parametry w Foremce tworzy
   funkcja `param()`; wymiary liczone z parametrów reagują na `set_parameter`.
2. Zapisz skrypt w języku Foremki, np. `w = param("szerokosc", 60)` i używaj `w` w
   operacjach. CadQuery nie ma trwałych parametrów — tam wymiary są zwykłymi liczbami.
3. Uruchom `run_script` z `replaces=true`, jeśli przebudowujesz poprzednią wersję.
4. Pokaż tabelę parametrów i sprawdź kilka wartości przez `set_parameter` + `measure`.
5. Wyjaśnij użytkownikowi, że parametry są widoczne w panelu parametrów Foremki i można
   je zmieniać bez edycji skryptu.
6. Zapisz projekt dopiero po zgodzie użytkownika (`save_project`).
