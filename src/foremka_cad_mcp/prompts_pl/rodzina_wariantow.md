# Rodzina wariantów

Macierz parametrów: {{parametry_macierz}}

1. Wywołaj `status`; upewnij się, że projekt ma parametry (panel parametrów Foremki).
   Modele CadQuery z samymi liczbami nie nadają się do wariantów — wtedy zaproponuj
   przepisanie na język Foremki z `param()`.
2. Wywołaj `foremka_export_variants` z `matrix`, np. `{"szerokosc": [40, 60, 80]}`,
   `out_dir` w katalogu użytkownika i formatami `["step", "3mf"]`.
3. Narzędzie najpierw tworzy checkpoint, potem dla każdego wariantu ustawia parametry,
   sprawdza historię, mierzy i eksportuje pliki. Na końcu **zawsze** przywraca pierwotne
   wartości parametrów — sprawdź w wyniku pole `restored`.
4. Pokaż tabelę: wariant, parametry, wymiary, objętość, pliki. Wskaż warianty nieudane.
5. Wyjaśnij, gdzie leży `manifest.json` i `bom.csv`.
