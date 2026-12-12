# Import STEP i analiza

Plik: {{sciezka}}

1. Sprawdź, czy plik istnieje i ma rozszerzenie `.step`, `.stp`, `.iges` albo `.igs`.
2. Wywołaj `foremka_open_file` z `path="{{sciezka}}"`. Domyślnie oś `up_axis="keep"`;
   jeśli model leży na boku, poproś użytkownika o wybór osi (`+Z`, `-Z`, `+Y`, `-Y`, `+X`, `-X`).
3. `status` → sprawdź liczbę i nazwy brył. `measure` → wymiary, objętość, pole powierzchni.
4. `inspect_body` dla każdej bryły, jeśli użytkownik chce znać ściany/krawędzie.
5. Jeśli bryły mogą się przenikać, wywołaj `measure` z `interference` (lista nazw) i opisz
   wynik: objętość części wspólnej albo najmniejszy luz.
6. `foremka_check_design` z `no_interference=true` i ewentualnie limitami wymiarów.
7. Zapytaj, czy zaimportowany model ma zostać w bieżącym projekcie, czy zapisany osobno.
