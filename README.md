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
| Backend i API | Python, Django, GeoDjango, Django REST Framework (główna warstwa API) |
| Baza przestrzenna | PostgreSQL + PostGIS |
| Interfejs webowy | Django Templates + HTMX (formularze, czat, panele i wyniki) |
| Interaktywna mapa | Leaflet + Leaflet.draw i niewielka ilość JavaScript do geometrii/GeoJSON |
| AI / inferencja | **Ollama** (domyślnie, lokalny LLM z tool calling); **vLLM** jako alternatywny backend |
| Narzędzia AI | MCP (np. FastMCP), operacje GIS realizowane przez backend |
| Źródła danych | OpenStreetMap (OSM), potencjalnie BDOT10k |
| Środowisko i zależności | **uv** (`pyproject.toml`, `uv.lock`) |
| Jakość kodu | **Ruff** (lint + format), opcjonalnie pre-commit |
| Testowanie | **pytest**, pytest-django, pytest-cov; testy jednostkowe i integracyjne |
| CI/CD | **GitHub Actions**: lint, format check, testy, migracje; później wdrożenie |
| Uruchomienie | Docker Compose |

## Podejście do frontendu: HTMX + Leaflet

Aplikacja będzie przede wszystkim **server-rendered**: Django renderuje całe strony i fragmenty HTML, a HTMX podmienia je bez pełnego przeładowania. Nie planujemy osobnego SPA ani ciężkiego frameworka JavaScript.

- **HTMX:** interakcje interfejsu, formularze, historia rozmowy i panel wyników; odpowiedzi jako fragmenty HTML renderowane przez widoki Django. Widoki HTML korzystają z tej samej warstwy usług co API, bez konieczności wewnętrznych żądań HTTP do DRF.
- **Leaflet + Leaflet.draw:** przesuwanie mapy, zarządzanie warstwami i rysowanie poligonu; niewielki kod JavaScript wysyła geometrię w GeoJSON i wyświetla wyniki selekcji.
- **Django + DRF:** DRF jest główną warstwą API do tworzenia i odczytu obiektów, analiz, wyników, historii i wiadomości czatu (JSON/GeoJSON); Django renderuje szablony i fragmenty HTML na potrzeby HTMX. Obie warstwy wywołują wspólne serwisy aplikacyjne, które realizują logikę biznesową i przestrzenną.
- **PostGIS:** fizycznie przechowuje obiekty i wykonuje zapytania przestrzenne; DRF nie jest magazynem danych, tylko interfejsem do operacji na nich.
- **Czat AI:** wiadomości i historia mają endpointy DRF; interfejs HTMX może korzystać z widoków Django renderujących fragmenty HTML, które współdzielą serwis czatu z API. Streaming odpowiedzi można później dodać przez SSE.
- **Inferencja:** lokalna Ollama jako domyślny serwer modelu. Adapter LLM izoluje backend aplikacji od API dostawcy; opcjonalnie będzie można podłączyć vLLM bez zmiany serwisów domenowych ani narzędzi MCP.

## Podział odpowiedzialności

- **DRF (API):** autoryzowane endpointy JSON/GeoJSON do zapisywania geometrii, uruchamiania analiz, pobierania wyników, historii i komunikacji czatu.
- **Django Templates + HTMX (UI):** renderowanie stron i fragmentów HTML, aktualizacja paneli i wiadomości bez pełnego przeładowania. Django korzysta z serwisów bez wykonywania HTTP do własnego DRF.
- **Leaflet (mapa):** rysowanie i edycja poligonów, wyświetlanie warstw i wyników GeoJSON; wywołuje dedykowane endpointy API.
- **Serwisy Django (logika):** wspólna warstwa operacji CRUD, analiz PostGIS, uprawnień i obsługi konwersacji; wykorzystywana przez API, widoki HTML i narzędzia MCP.
- **MCP (narzędzia AI):** ściśle ograniczone operacje GIS przez serwisy, z zaufanym kontekstem użytkownika i bez dowolnego dostępu do SQL.
- **Adapter LLM:** wywołuje lokalny model przez Ollama API, przekazuje mu definicje narzędzi, obsługuje wywołania i wyniki MCP; oddziela API modelu od protokołu MCP. vLLM jest opcjonalnym zamiennikiem silnika inferencji.
- **PostgreSQL/PostGIS (dane):** trwały zapis geometrii, operacji, wyników i wiadomości oraz wykonywanie selekcji przestrzennych.

## Lokalne modele językowe (Ollama / vLLM)

W MVP domyślnym środowiskiem inferencji jest **Ollama**. Model powinien obsługiwać wywoływanie narzędzi (tool calling) i zwracanie odpowiedzi po polsku. **Konkretny model zostanie wybrany po testach jakości**, szczególnie poprawnego doboru narzędzi GIS, argumentów, obsługi wyników i wydajności na docelowym sprzęcie.

Przykładowa konfiguracja (docelowo przez zmienne środowiskowe):

```dotenv
LLM_BACKEND=ollama
OLLAMA_BASE_URL=http://ollama:11434
OLLAMA_MODEL=<model-with-tool-calling>
```

W przypadku uruchomienia Ollama poza siecią Docker adres usługi trzeba odpowiednio zmienić. Model i Ollama nie są serwerem MCP: **aplikacja Django orkiestruje wywołanie modelu i narzędzi MCP**. Nie należy pozwalać modelowi na bezpośredni dostęp do bazy ani nieograniczoną pętlę wywołań narzędzi.

Dodatkowe założenia: limity liczby tool calls i czasu wykonywania, rejestrowanie operacji, timeouty, obsługa błędów i testy na stałych scenariuszach GIS. vLLM pozostaje alternatywą na przyszłość, a nie obowiązkową zależnością MVP.

## Zakres MVP

1. Rejestracja, logowanie i konta użytkowników.
2. Interaktywna mapa z podstawowymi warstwami GIS.
3. Rysowanie poligonu i zapis geometrii zaznaczonego obszaru.
4. Dane budynków z wybranego obszaru OSM zaimportowane do PostGIS.
5. Selekcja przestrzenna na podstawie poligonu (np. `ST_Intersects`).
6. Wyniki jako fragment HTML (HTMX): liczba obiektów i kategorie, oraz GeoJSON do mapy (Leaflet).
7. Czat AI z historią wiadomości przechowywaną w bazie i API DRF, wywołujący narzędzia przez MCP.
8. Historia analiz i wyników dostępna wyłącznie ich właścicielowi.
9. Testy jednostkowe w pytest oraz testy integracyjne uprawnień, API i kluczowych zapytań przestrzennych.
10. Automatyczna weryfikacja jakości i testów przez GitHub Actions.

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
2. Leaflet i niewielki skrypt JavaScript przesyłają GeoJSON do backendu.
3. Backend waliduje geometrię, jej rozmiar i uprawnienia, a następnie zapisuje obszar przypisany do użytkownika.
4. Użytkownik pyta: „Jakie budynki znajdują się na tym obszarze?”.
5. Model wybiera narzędzie MCP, np. `select_by_polygon`.
6. Serwer wykonuje **ograniczone uprawnieniami** zapytanie PostGIS.
7. Narzędzie zwraca statystyki i identyfikator zapisanej selekcji.
8. Warstwa serwisowa zapisuje odpowiedź AI i wynik; widok Django renderuje fragmenty HTML dla HTMX, a Leaflet pobiera GeoJSON z autoryzowanego API DRF i wyświetla obiekty na mapie.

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

## Środowisko, jakość i CI/CD — wymagania obowiązkowe

Projekt będzie zarządzany przez **uv** z deklaracją zależności w `pyproject.toml` i wersjonowanym `uv.lock`. Ruff odpowiada za linting i formatowanie, a pytest za testy automatyczne. Używamy identycznych poleceń lokalnie i w GitHub Actions.

Planowane polecenia deweloperskie po dodaniu konfiguracji:

```bash
uv sync --locked --group dev
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

### Strategia testów

- **Testy jednostkowe (obowiązkowe):** czyste funkcje GIS i walidacja danych wejściowych (np. poprawność GeoJSON, ograniczenia parametrów, wybór warstwy, format podsumowania selekcji); mockowanie klientów LLM/MCP bez realnych wywołań sieciowych.
- **Testy integracyjne z PostgreSQL/PostGIS:** rzeczywiste zapytania przestrzenne, geometrie, transakcje i zapis wyników. Nie zastępujemy ich SQLite, ponieważ nie odwzorowuje PostGIS.
- **Testy API z pytest-django/DRF:** serializery, autentykacja i izolacja danych (użytkownik B nie może pobrać ani zmienić obszaru, analizy, wyniku lub historii użytkownika A).
- **Testy narzędzi MCP:** poprawne kontrakty parametrów i odpowiedzi, limity oraz odmowa dostępu do zasobów innych użytkowników.
- **Testy czatu:** zapis i pobieranie wiadomości, poprawna orkiestracja narzędzi i obsługa awarii Ollama; model lokalny nie jest wymagany do standardowego przebiegu CI.

### Planowany pipeline GitHub Actions

1. **Trigger:** push i pull request na `main`.
2. **Setup:** Python, uv oraz odtwarzalne zależności z `uv.lock`.
3. **Ruff:** `ruff check` i `ruff format --check`.
4. **Testy jednostkowe:** szybkie, bez bazy i sieci.
5. **Testy integracyjne:** osobna usługa PostgreSQL z PostGIS i migracje Django.
6. **Raport:** wynik pytest i coverage; niespełnienie wymagań blokuje merge poprzez wymagane status checks w ustawieniach ochrony gałęzi.
7. **CD (etap późniejszy):** budowa obrazu Docker i wdrożenie do docelowego środowiska po określeniu serwera; nie wdrażamy automatycznie bez testów.

### Zasady współpracy

- Pracujemy na gałęziach funkcjonalnych, zmiany wprowadzamy przez pull request.
- Każda funkcjonalność istotna biznesowo powinna mieć odpowiednie testy.
- W CI nie używamy prawdziwych kluczy do modeli AI ani nie pobieramy dużych zbiorów OSM/BDOT10k.
- Testy korzystają z małych, deterministycznych zestawów geometrii.
- Stan wdrożenia, raporty błędów i wydajność analiz będą monitorowane w kolejnych etapach.

## Kryterium sukcesu MVP

**Zalogowany użytkownik rysuje poligon, pyta asystenta o liczbę budynków, otrzymuje poprawną odpowiedź opartą na wyniku zapytania przestrzennego i widzi selekcję na mapie. Inny użytkownik nie może odczytać tej analizy ani jej wyników.**

---

Kurs: **AI Python Engineer (AIPER1)** — infoShare Academy.
