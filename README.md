# 🌍 Geoportal AI

**Projekt zaliczeniowy — AI Python Engineer (AIPER1)**

Geoportal AI to planowana aplikacja webowa GIS, która połączy **GeoDjango**, **PostgreSQL/PostGIS**, interaktywną mapę, czat z modelem językowym oraz prosty serwer **Model Context Protocol (MCP)** udostępniający kontrolowane narzędzia analiz przestrzennych.

> **Status:** planowanie i projektowanie MVP. Repozytorium zawiera na razie wyłącznie dokumentację w README.

## Cel projektu

Użytkownik może zaznaczyć obszar na mapie (narysować poligon), zadać pytanie językiem naturalnym, a asystent AI wywoła właściwe narzędzie GIS, pobierze zwięzłe podsumowanie wyniku z PostGIS i odpowie w czacie. Wybrane obiekty mogą zostać wyróżnione na mapie.

**Przykład:** „Ile budynków znajduje się na zaznaczonym obszarze? Podziel je na kategorie i pokaż wynik na mapie.”

## Proponowany stos technologiczny

| Warstwa | Technologia |
| --- | --- |
| Backend i API | Python, Django, GeoDjango, Django REST Framework |
| Baza przestrzenna | PostgreSQL + PostGIS |
| Mapa i UI | Django Templates, JavaScript, Leaflet, Leaflet.draw |
| AI | LLM obsługujący wywoływanie narzędzi |
| Narzędzia AI | MCP (np. FastMCP), operacje GIS realizowane przez backend |
| Źródła danych | OpenStreetMap (OSM), potencjalnie BDOT10k |
| Testowanie | pytest, pytest-django |
| Uruchomienie | Docker Compose |

## Zakres MVP

1. Rejestracja, logowanie i konta użytkowników.
2. Interaktywna mapa z podstawowymi warstwami GIS.
3. Rysowanie poligonu i zapis geometrii zaznaczonego obszaru.
4. Dane budynków z wybranego obszaru OSM zaimportowane do PostGIS.
5. Selekcja przestrzenna na podstawie poligonu (np. `ST_Intersects`).
6. Wyniki jako liczba obiektów, zestawienie kategorii i GeoJSON do mapy.
7. Czat z AI wywołującym narzędzia przez MCP.
8. Historia analiz i wyników dostępna wyłącznie ich właścicielowi.
9. Testy uprawnień, API i kluczowych zapytań przestrzennych.

## Proponowane narzędzia MCP

| Narzędzie | Funkcja |
| --- | --- |
| `search_features` | Szuka obiektów w wybranej warstwie z użyciem dozwolonych filtrów |
| `select_by_polygon` | Selekcja obiektów przecinających poligon użytkownika |
| `count_features` | Zliczenie obiektów w selekcji |
| `summarize_selection` | Podsumowanie liczności, kategorii i innych dostępnych atrybutów |
| `calculate_area` | Wyliczenie powierzchni geometrii z poprawną obsługą układu współrzędnych |

**Ważne:** narzędzia powinny zwracać AI przede wszystkim zwięzłe, ustrukturyzowane statystyki i identyfikator wyniku, a nie nieograniczone zbiory geometrii. Frontend może pobrać GeoJSON osobnym, autoryzowanym endpointem.

## Przepływ przykładowej analizy

1. Zalogowany użytkownik rysuje poligon na mapie.
2. Frontend przesyła GeoJSON do backendu.
3. Backend waliduje geometrię, jej rozmiar i uprawnienia, a następnie zapisuje obszar przypisany do użytkownika.
4. Użytkownik pyta: „Jakie budynki znajdują się na tym obszarze?”.
5. Model wybiera narzędzie MCP, np. `select_by_polygon`.
6. Serwer wykonuje **ograniczone uprawnieniami** zapytanie PostGIS.
7. Narzędzie zwraca statystyki i identyfikator zapisanej selekcji.
8. AI podsumowuje wyniki w czacie, a frontend wyświetla obiekty na mapie.

## Bezpieczeństwo i izolacja danych

- Każdy obszar, historia rozmowy, operacja i wynik analizy mają właściciela.
- Uwierzytelnienie i autoryzacja są egzekwowane **po stronie backendu** przy każdym odczycie i zapisie.
- Serwer MCP nie ufa identyfikatorom użytkownika przekazanym przez model. Tożsamość wynika z zaufanego kontekstu żądania.
- Narzędzia nie umożliwiają LLM wykonywania dowolnego SQL. Operują na ściśle określonych parametrach i dozwolonych warstwach.
- Dane źródłowe OSM/BDOT10k mogą być wspólne i tylko do odczytu; **prywatne** pozostają obszary użytkowników, ich operacje, wyniki i rozmowy.
- Należy wprowadzić limity wielkości poligonu, liczby wyników, czasu wykonania i liczby wywołań narzędzi.

## Dane i układy współrzędnych

Pierwszy etap zakłada import ograniczonego terytorialnie wycinka **OSM**, np. budynków z wybranej gminy lub miasta. **BDOT10k** można dodać w kolejnym etapie po sprawdzeniu formatu, zakresu i warunków wykorzystania danych.

Geometrie przesyłane przez interfejs mapowy (typowo GeoJSON w WGS84, EPSG:4326) trzeba poprawnie transformować do układu odpowiedniego dla operacji metrycznych i obliczeń powierzchni.

## Możliwe rozszerzenia po MVP

- Kolejne warstwy: drogi, punkty POI, tereny zielone.
- Bufory, przecięcia warstw, odległości i agregacje przestrzenne.
- Import i porównywanie danych BDOT10k z OSM.
- Kolejki zadań Redis/RQ dla kosztownych analiz.
- Eksport GeoJSON/CSV.
- Monitoring narzędzi AI, limity kosztów i ewaluacja poprawności odpowiedzi.

## Kryterium sukcesu MVP

**Zalogowany użytkownik rysuje poligon, pyta asystenta o liczbę budynków, otrzymuje poprawną odpowiedź opartą na wyniku zapytania przestrzennego i widzi selekcję na mapie. Inny użytkownik nie może odczytać tej analizy ani jej wyników.**

---

Kurs: **AI Python Engineer (AIPER1)** — infoShare Academy.
