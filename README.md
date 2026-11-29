# 🌍 Geoportal AI

**Projekt zaliczeniowy — AI Python Engineer (AIPER1)**

Geoportal AI to aplikacja webowa GIS łącząca **GeoDjango**, **PostgreSQL/PostGIS**, interaktywną mapę **Leaflet + HTMX**, agenta **Pydantic AI**, serwer **Model Context Protocol (MCP / FastMCP)** oraz lokalny model językowy (**Ollama** z *tool calling*).

> **Status:** zaimplementowane MVP z działającym stosem Docker Compose (`db`, `web`, `mcp`), pełnym importem danych BDOT10k + PRG dla Warszawy, czatem AI sterującym analizami PostGIS oraz pipeline'em CI w GitHub Actions.

---

## Cel i przepływ działania

Użytkownik rysuje poligon na mapie, zadaje pytanie w języku naturalnym (np. *„Czy w tym obszarze znajduje się Stadion Narodowy?”*, *„Jakie są typy budynków?”*, *„Czy są tu sklepy w parterach?”*), a orkiestrator czatu przekazuje definicje narzędzi MCP do modelu LLM. Model wywołuje odpowiednie narzędzie GIS z zaufanym kontekstem użytkownika (`owner_id`), otrzymuje zwięzłe statystyki i próbki atrybutów (bez surowych geometrii), po czym odpowiada w czacie. Zaznaczone obiekty można od razu podświetlić na mapie przyciskiem **Pokaż selekcję na mapie** (`GeoJSON`).

### Diagram działania aplikacji

#### Architektura i przepływ danych

```mermaid
flowchart LR
    U["Użytkownik (Przeglądarka)"]
    UI["Leaflet + HTMX UI"]
    WMTS["Geoportal WMTS / OSM"]
    WEB["Django + DRF (backend/chat, gis, accounts)"]
    LLM["Ollama (qwen3:1.7b, num_ctx=8192)"]
    MCP["Serwer FastMCP (port 8001 / inprocess)"]
    DB[("PostgreSQL + PostGIS (BDOT10k, PRG, UserArea)")]

    U -->|Rysuje poligon i zadaje pytanie| UI
    UI -->|Kafelki mapowe| WMTS
    UI -->|POST /api/gis/areas/ i HTMX /chat/partials/send/| WEB
    WEB -->|Prompt + historia + definicje narzędzi| LLM
    LLM -->|tool_calls np. search_features| WEB
    WEB -->|X-MCP-Internal-Token + X-User-Id| MCP
    MCP -->|Serwisy GIS ST_Intersects| DB
    DB -->|Statystyki i próbki bez geometrii| MCP
    MCP -->|JSON SelectionSummary / MatchedFeatureSample| WEB
    WEB -->|Wynik narzędzia| LLM
    LLM -->|Odpowiedź po polsku| WEB
    WEB -->|Fragment HTML czatu + selection_id| UI
    UI -->|GET /api/gis/selections/id/geojson/| WEB
    WEB -->|GeoJSON obiektów| UI
```

#### Sekwencja analizy przestrzennej krok po kroku

```mermaid
sequenceDiagram
    actor User as Użytkownik
    participant Map as Leaflet + HTMX
    participant App as Django (chat / gis / DRF)
    participant AI as Ollama (qwen3:1.7b)
    participant MCP as FastMCP Server
    participant DB as PostgreSQL + PostGIS

    User->>Map: Rysuje poligon na ortofotomapie
    Map->>App: POST /api/gis/areas/ (GeoJSON EPSG:4326)
    App->>DB: Walidacja geometrii, powierzchnia EPSG:2180, zapis UserArea
    App-->>Map: area_id i aktualizacja listy obszarów

    User->>Map: Wysyła pytanie o wybrany obszar
    Map->>App: POST /chat/partials/send/ (message, area_id)
    App->>MCP: list_tools()
    App->>AI: Prompt systemowy + historia + lista 5 narzędzi MCP
    AI-->>App: tool_call (np. search_features / select_by_polygon)
    App->>MCP: call_tool(..., X-User-Id, X-MCP-Internal-Token)
    MCP->>DB: ST_Intersects po Building / Place / AddressPoint + zapis AnalysisSelection
    DB-->>MCP: Total count, kategorie, próbki atrybutów + selection_id
    MCP-->>App: Ustrukturyzowany JSON (bez współrzędnych)
    App->>AI: Wynik narzędzia MCP
    AI-->>App: Zwięzła odpowiedź po polsku
    App->>DB: Zapis ChatMessage (selection_id) i ToolExecutionLog
    App-->>Map: Fragment HTML z przyciskiem Pokaż selekcję na mapie

    User->>Map: Klika Pokaż selekcję na mapie
    Map->>App: GET /api/gis/selections/{selection_id}/geojson/
    App->>DB: Pobranie geometrii dla właściciela selekcji
    App-->>Map: FeatureCollection GeoJSON (budynki / miejsca + popupy BDOT10k)
```

---

## Stos technologiczny i architektura

| Warstwa | Technologia i rola w repozytorium |
| --- | --- |
| Backend i API | Python 3.12, Django 5, GeoDjango, Django REST Framework + `simplejwt` + `drf-spectacular` (OpenAPI 3 / Swagger / ReDoc) ([backend/](backend/)) |
| Baza przestrzenna | PostgreSQL 16 + PostGIS 3.4 (`postgis/postgis:16-3.4` w [compose.yaml](compose.yaml)) |
| Interfejs webowy | Django Templates + HTMX ([backend/templates/](backend/templates/)) |
| Interaktywna mapa | Leaflet + Leaflet.draw ([backend/static/js/map.js](backend/static/js/map.js)), domyślny podkład **Ortofotomapa WMTS (Geoportal/GUGiK)** + OpenStreetMap/CARTO |
| AI / orkiestracja | **Pydantic AI** ([backend/chat/agent.py](backend/chat/agent.py)) z `OllamaProvider` + **Ollama** (`qwen3:1.7b`, `num_ctx=8192`, `temperature=0`, `tool_calls`, `thinking`) |
| Narzędzia GIS dla AI | **FastMCP** (`streamable-http` na porcie `8001` + automatyczny fallback `inprocess`) ([mcp_server/](mcp_server/)) |
| Źródła danych | BDOT10k dla Warszawy (`data/BDOT/`) + punkty adresowe PRG (`data/PRG_PunktyAdresowe_1465.shp`) |
| Jakość i testy | **uv** (`pyproject.toml`, `uv.lock`), **Ruff** (lint + format), **pytest** / pytest-django |
| CI/CD | **GitHub Actions** ([.github/workflows/ci.yml](.github/workflows/ci.yml)) |

### Struktura projektu

- `backend/accounts/` — rejestracja, logowanie z 10-minutową sesją (`SESSION_COOKIE_AGE=600`), usuwanie konta wraz ze wszystkimi danymi (`CASCADE` i czyszczenie w DB) oraz JWT (`/api/accounts/`).
- `backend/gis/` — modele przestrzenne dziedziczące po `OTObiektTopograficzny`, serwisy PostGIS ([services.py](backend/gis/services.py)), polecenia importu (`import_gpkg`, `import_prg`, `import_places`), proxy kafelków OSM i API DRF.
- `backend/chat/` — konwersacje powiązane z obszarem użytkownika, agent **Pydantic AI** ([agent.py](backend/chat/agent.py)) z typowanymi narzędziami `@gis_agent.tool`, limitami `UsageLimits`, selektywnym wymuszaniem narzędzi dla zapytań GIS przy swobodnej rozmowie na pytania ogólne, zoptymalizowanym promptem systemowym, audytem `ToolExecutionLog` oraz widokami HTMX (z bezpiecznym renderowaniem pogrubienia, kursywy i kodu w dymkach czatu).
- `mcp_server/` — serwer FastMCP (`geoportal-gis`), walidacja nagłówków `X-MCP-Internal-Token` i `X-User-Id`, schematy Pydantic oraz definicje 5 narzędzi i zasobu `gis://layers`.
- `docs/database_model.md` — dokumentacja modelu danych (diagram klas UML z `OT_ObiektTopograficzny`, diagram ER PostGIS oraz zrzut rzeczywistego schematu `public` w [docs/db_schema_public.png](docs/db_schema_public.png)).
- `http/api.http` — kolekcja 22 gotowych wywołań REST API dla rozszerzenia REST Client (VS Code / Cursor).
- `tests/` — testy jednostkowe i integracyjne (accounts, API GIS, MCP, OpenAPI/Swagger, orkiestrator czatu, helpery importu).

---

## Dane, model BDOT10k i układy współrzędnych

Model danych realizuje **schemat aplikacyjny BDOT10k** (Dz.U. 2021 poz. 1412, [D20211412_schema.pdf](data/BDOT/D20211412_schema.pdf)): abstrakcyjna klasa bazowa `OTObiektTopograficzny` dostarcza wspólne atrybuty (`lokalny_id`, `przestrzen_nazw`, `wersja`, `poczatek_wersji_obiektu`, `koniec_wersji_obiektu`, `oznaczenie_zmiany`, `zrodlo_danych`, `kategoria_istnienia`, `uwagi`, `informacja_dodatkowa`, `kod_karto10k`, `kod_karto250k`, `skrot_kartograficzny`), po której dziedziczą klasy przestrzenne `Building`, `Place` oraz `AdminArea`. Pełny diagram klas UML i schemat fizyczny znajdują się w [docs/database_model.md](docs/database_model.md).

### Uproszczony diagram bazy danych

```mermaid
erDiagram
    AUTH_USER ||--o{ GIS_USER_AREA : "owner"
    AUTH_USER ||--o{ GIS_ANALYSIS_SELECTION : "owner"
    AUTH_USER ||--o{ CHAT_CONVERSATION : "owner"
    AUTH_USER ||--o{ CHAT_TOOL_EXECUTION_LOG : "owner"

    GIS_USER_AREA ||--o{ GIS_ANALYSIS_SELECTION : "area"
    GIS_USER_AREA |o--o{ CHAT_CONVERSATION : "area"

    GIS_ANALYSIS_SELECTION }o--o{ GIS_BUILDING : "SelectionBuilding"
    GIS_ANALYSIS_SELECTION }o--o{ GIS_PLACE : "SelectionPlace"
    GIS_BUILDING |o--o{ GIS_ADDRESS_POINT : "building"

    CHAT_CONVERSATION ||--o{ CHAT_MESSAGE : "conversation"
    GIS_ANALYSIS_SELECTION |o--o{ CHAT_MESSAGE : "selection"
    CHAT_CONVERSATION |o--o{ CHAT_TOOL_EXECUTION_LOG : "conversation"

    AUTH_USER {
        bigint id PK
        string username
    }
    GIS_USER_AREA {
        bigint id PK
        string name
        polygon geom
        float area_m2
    }
    GIS_BUILDING {
        bigint id PK
        string building_type
        string funkcja_szczegolowa
        text informacja_dodatkowa
        multipolygon geom
    }
    GIS_PLACE {
        bigint id PK
        string source_layer
        string category
        string rodzaj
        geometry geom
    }
    GIS_ADDRESS_POINT {
        bigint id PK
        string ulica
        string numer
        point geom
    }
    GIS_ANALYSIS_SELECTION {
        bigint id PK
        string layer_name
        int feature_count
        jsonb summary_json
    }
    CHAT_CONVERSATION {
        bigint id PK
        string title
    }
    CHAT_MESSAGE {
        bigint id PK
        string role
        text content
    }
    CHAT_TOOL_EXECUTION_LOG {
        bigint id PK
        string tool_name
        string status
    }
```

### Zaimportowane zbiory referencyjne (Warszawa, `TERYT=1465`)

| Warstwa / Zbiór | Plik źródłowy | Liczba obiektów / rola |
| --- | --- | --- |
| Budynki (`Building`) | `data/BDOT/PL.PZGiK.330.BDOT10k.1465__OT_BUBD_A.gpkg` (`OT_BUBD_A`) | **167 098** obrysów budynków z funkcją ogólną, przeważającą, wielofunkcyjnym `FSBUD` (`funkcja_szczegolowa`), `kod_kst`, `informacja_dodatkowa` (np. *PGE Narodowy*), kondygnacjami i stanem |
| Miejsca i POI (`Place`) | `OT_OIKM_P`, `OT_OIOR_P`, `OT_KUSK_A`, `OT_KUZA_A` w `data/BDOT/` | **6 769** obiektów: komunikacja i metro (**4 719**), pomniki/fontanny/kapliczki (**1 793**), parki i kompleksy sportowe (**207**), zespoły zabytkowe i muzea (**50**) |
| Punkty adresowe (`AddressPoint`) | `data/PRG_PunktyAdresowe_1465.shp` | Punkty adresowe PRG powiązane przestrzennie z `Building` (`ulica`, `numer`, `kod_pocztowy`, `miejscowosc`) |

### Układy współrzędnych (CRS)

- **Dane źródłowe BDOT10k:** PUWG 1992 (`EPSG:2180`) -> transformacja przy imporcie do **WGS84 (`EPSG:4326`)**.
- **Podkład mapowy Leaflet:** domyślnie **Ortofotomapa WMTS (Geoportal.gov.pl)** w `EPSG:3857`, opcjonalnie OSM i CARTO w przełączniku warstw.
- **Obliczenia metryczne (`calculate_area`):** transformacja w PostGIS / GEOS z `EPSG:4326` do **`EPSG:2180`** (wynik w $m^2$ oraz $ha$).

---

## Narzędzia i zasoby MCP ([mcp_server/server.py](mcp_server/server.py))

| Nazwa | Typ | Opis |
| --- | --- | --- |
| `select_by_polygon` | Tool | Zlicza i grupuje obiekty (`buildings` lub `places`) przecinające obszar `area_id`; zapisuje selekcję (`selection_id`). |
| `search_features` | Tool | Wyszukuje obiekty w `buildings` lub `places` po nazwie/adresie/funkcji (z rankingiem istotności obiektów publicznych, aliasami i tolerancją literówek) i zwraca próbki atrybutów + adresy PRG. |
| `count_features` | Tool | Zlicza budynki w obszarze (`area_id`) lub zapisanej selekcji (`selection_id`) z opcjonalnym filtrem typu. |
| `summarize_selection` | Tool | Zwraca zapisane podsumowanie liczby obiektów i kategorii dla `selection_id`. |
| `calculate_area` | Tool | Oblicza powierzchnię zapisanego poligonu użytkownika w `EPSG:2180` ($m^2$ i $ha$). |
| `gis://layers` | Resource | Opisuje udostępnione warstwy (`buildings`, `places`), dozwolone filtry oraz metryczny CRS. |

---

## Bezpieczeństwo i izolacja danych

- **Izolacja po właścicielu:** `UserArea`, `AnalysisSelection`, `Conversation`, `ChatMessage` i `ToolExecutionLog` są ściśle przypisane do `owner`; klasy API wymuszają `IsAuthenticated` oraz `IsOwner`.
- **Zaufany kontekst MCP:** serwer MCP nigdy nie przyjmuje `user_id` od LLM — tożsamość użytkownika pochodzi z `ContextVar` (`inprocess`) lub z nagłówków HTTP `X-User-Id` uwierzytelnionych wspólnym tokenem `X-MCP-Internal-Token`.
- **Brak dostępu SQL dla modelu:** LLM może wywoływać wyłącznie zdefiniowane narzędzia FastMCP na dozwolonych warstwach (`buildings`, `places`).
- **Sesja i RODO/czyszczenie konta:** sesja webowa wygasa po 10 minutach braku aktywności (`SESSION_COOKIE_AGE=600`, `SESSION_SAVE_EVERY_REQUEST=True`), a usunięcie konta (`/accounts/delete/`) usuwa kaskadowo użytkownika oraz wszystkie jego obszary, selekcje, konwersacje, wiadomości i logi.

---

## Główne endpointy aplikacji

- **Web / HTMX:**
  - `/` — główny widok mapy Leaflet i czatu AI (`@login_required`)
  - `/accounts/login/`, `/accounts/logout/`, `/accounts/register/`, `/accounts/delete/`
  - `/gis/partials/areas/`, `/gis/tiles/<z>/<x>/<y>.png`
  - `/chat/partials/send/`, `/chat/partials/history/`
  - `/health/`, `/admin/`
- **REST API (DRF + JWT):**
  - `/api/accounts/token/`, `/api/accounts/token/refresh/`, `/api/accounts/me/`
  - `/api/gis/areas/`, `/api/gis/selections/`, `/api/gis/selections/<id>/geojson/`
  - `/api/chat/send/`, `/api/chat/conversations/`
  - `/api/docs/` (Swagger UI z autoryzacją JWT), `/api/redoc/` (ReDoc), `/api/schema/` (schemat OpenAPI 3; kolekcja zapytań także w [http/api.http](http/api.http))

---

## Uruchomienie projektu

### 1. Konfiguracja środowiska

Skopiuj przykładową konfigurację i dostosuj wartości (zwłaszcza `DJANGO_SECRET_KEY`, `MCP_INTERNAL_TOKEN` oraz adres Ollama):

```bash
cp .env.example .env
```

Kluczowe zmienne z [.env.example](.env.example):

```dotenv
SESSION_COOKIE_AGE=600
USE_POSTGIS=true
LLM_BACKEND=ollama
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=qwen3:1.7b
OLLAMA_NUM_CTX=8192
OLLAMA_TIMEOUT=180
MCP_MODE=auto
MCP_SERVER_URL=http://localhost:8001/mcp
```

Pobierz w Ollama model Qwen 3 1.7B obsługujący wywoływanie narzędzi (`tools`) oraz rozumowanie (`thinking`):

```bash
ollama pull qwen3:1.7b
```

### 2. Uruchomienie przez Docker Compose

```bash
docker compose up -d --build
```

Uruchamia kontenery:
- `db` (`postgis/postgis:16-3.4`, port `5432`),
- `mcp` (serwer FastMCP na porcie `8001`),
- `web` (migracje Django + serwer na porcie `8000` z `network_mode: host`, łączący się bezpośrednio z Ollama na `http://127.0.0.1:11434`).

### 3. Import danych BDOT10k i PRG

Po uruchomieniu bazy `db` załaduj warstwy przestrzenne (wymaga plików źródłowych w `data/`):

```bash
uv run python backend/manage.py migrate
uv run python backend/manage.py import_gpkg --truncate
uv run python backend/manage.py import_prg --truncate
uv run python backend/manage.py import_places --truncate
```

### 4. Uruchomienie lokalne poza kontenerem `web` (Ubuntu / WSL2)

Wymagane systemowe biblioteki GIS:

```bash
sudo apt update && sudo apt install -y gdal-bin libgdal-dev libgeos-dev libproj-dev libsqlite3-mod-spatialite
```

Instalacja zależności i start serwera deweloperskiego:

```bash
uv sync --locked --group dev
docker compose up -d db mcp
uv run python backend/manage.py runserver 0.0.0.0:8000
```

---

## Jakość kodu, testy i CI

Pipeline w [.github/workflows/ci.yml](.github/workflows/ci.yml) uruchamia dwa zadania dla gałęzi `main`:
1. **`lint-and-unit-tests`:** `ruff check .`, `ruff format --check .` oraz `USE_POSTGIS=false uv run pytest -m "not integration"`.
2. **`integration-tests`:** usługa `postgis/postgis:16-3.4`, migracje Django oraz pełny zestaw testów `uv run pytest` (w tym testy zapytań PostGIS, API DRF, izolacji użytkowników, orkiestracji czatu i serwera MCP).

Lokalna weryfikacja przed commitem:

```bash
uv run ruff check .
uv run ruff format --check .
USE_POSTGIS=false uv run pytest -m "not integration"   # szybkie testy jednostkowe bez DB
uv run pytest                                          # pełny zestaw z PostGIS
```

---

Kurs: **AI Python Engineer (AIPER1)** — infoShare Academy.
