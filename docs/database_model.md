# Model bazy danych Geoportal AI (UML + PostGIS BDOT10k)

Model bazy danych dla **PostgreSQL + PostGIS (GeoDjango)** opracowany na podstawie:
- założeń MVP z [README.md](../README.md),
- rozporządzenia w sprawie bazy danych obiektów topograficznych [D20211412_schema.pdf](D20211412_schema.pdf) (BDOT10k) oraz danych źródłowych `data/BDOT/PL.PZGiK.330.BDOT10k.1465__OT_BUBD_A.gpkg` (warstwa `OT_BUBD_A`, Warszawa, `TERYT=1465`),
- punktów adresowych **PRG** (`data/PRG_PunktyAdresowe_1465.shp`) powiązanych przestrzennie z budynkami (`AddressPoint`).

---

## 1. Założenia architektoniczne modelu

1. **Podział własności danych (bezpieczeństwo):**
   - **Warstwa referencyjna BDOT10k (wspólna, tylko do odczytu):** obiekty zaimportowane z BDOT10k (`Building` / `OT_BUBD_A` w MVP; kolejne warstwy BDOT10k po MVP).
   - **Warstwa użytkownika (prywatna, izolowana przez `owner_id`):** narysowane obszary (`UserArea`), wyniki analiz (`AnalysisSelection`), rozmowy (`Conversation`), wiadomości (`ChatMessage`) i logi wywołań narzędzi (`ToolExecutionLog`).
2. **Układy współrzędnych (CRS):**
   - Dane źródłowe BDOT10k (`OT_BUBD_A`) zapisane są w układzie **PUWG 1992 (`EPSG:2180`)**. Podczas importu (`import_gpkg`) geometrie są transformowane do **WGS84 (`EPSG:4326`)** i konwertowane do typu `MultiPolygon` — zgodnie ze standardem GeoJSON/Leaflet.
   - Obliczenia metryczne (powierzchnia w $m^2$ / $ha$, bufory, odległości) wykonywane są z powrotem w układzie **PUWG 1992 (`EPSG:2180`)**.
3. **Zgodność ze schematem aplikacyjnym BDOT10k (Dz.U. 2021 poz. 1412, `OT_ObiektTopograficzny`):**
   - Abstrakcyjna klasa bazowa `OTObiektTopograficzny` odwzorowuje `«FeatureType» OT_ObiektTopograficzny` z rozporządzenia: `lokalny_id` (`lokalnyId`), `przestrzen_nazw` (`przestrzenNazw`), `wersja` (`wersja`), `poczatek_wersji_obiektu` (`poczatekWersjiObiektu`), `koniec_wersji_obiektu` (`koniecWersjiObiektu`), `oznaczenie_zmiany` (`oznaczenieZmiany`), `zrodlo_danych` (`zrodloDanychGeometrycznych`), `kategoria_istnienia` (`kategoriaIstnienia`), `uwagi` (`uwagi`), `informacja_dodatkowa` (`informacjaDodatkowa`), `kod_karto10k` (`kodKarto10k`), `kod_karto250k` (`kodKarto250k`), `skrot_kartograficzny` (`skrotKartograficzny`) oraz techniczne `teryt` i `imported_at`.
   - Dziedziczą po niej klasy przestrzenne BDOT10k (`AdminArea` / `OT_ADJA_A`, `Building` / `OT_BUBD_A`, `Place` / `OT_OIKM_P`, `OT_OIOR_P`, `OT_KUSK_A`, `OT_KUZA_A`), z których każda deklaruje własny typ geometrii (`geometria`: `GM_Surface`, `GM_Point` / `Geometry`).
   - Dla `Building` (`OT_BUBD_A`): `idegib` (`identyfikatorEGiB`), `kod_kst` (`kodKst`), `funkcja_ogolna` (`funkcjaOgolnaBudynku`), `building_type` (`przewazajacaFunkcjaBudynku`), `funkcja_szczegolowa` (`funkcjaSzczegolowaBudynku` / `FSBUD`), `name` (`nazwa`), `levels` (`liczbaKondygnacji`).
4. **Lekki kontrakt dla LLM vs pełna geometria dla Leafleta:**
   - Narzędzia MCP zapisują wynik selekcji w `AnalysisSelection` + tabeli pośredniej `SelectionBuilding` i zwracają modelowi wyłącznie `selection_id`, `summary_json` (statystyki) oraz lekkie próbki atrybutów (`matched_samples` bez współrzędnych).
   - Frontend Leaflet pobiera pełny GeoJSON wybranej selekcji z autoryzowanego endpointu DRF na podstawie `selection_id`.

---

## 2. Diagram klas UML (model domenowy GeoDjango)

```mermaid
classDiagram
    direction TB

    namespace Accounts {
        class User {
            +BigInt id (PK)
            +String username
            +String email
            +String password
            +Boolean is_active
            +DateTime date_joined
        }
    }

    namespace GIS_Reference_BDOT10k {
        class OTObiektTopograficzny {
            <<Abstract / OT_ObiektTopograficzny>>
            +String lokalny_id
            +String przestrzen_nazw
            +DateTime wersja
            +DateTime poczatek_wersji_obiektu
            +DateTime koniec_wersji_obiektu
            +String oznaczenie_zmiany
            +String zrodlo_danych
            +String kategoria_istnienia
            +Text uwagi
            +Text informacja_dodatkowa
            +String kod_karto10k
            +String kod_karto250k
            +String skrot_kartograficzny
            +String teryt
            +DateTime imported_at
        }

        class AdminArea {
            <<Post-MVP / OT_ADJA_A>>
            +BigInt id (PK)
            +String rodzaj
            +String name
            +SmallInt admin_level
            +MultiPolygon geom (SRID 4326)
        }

        class Building {
            <<OT_BUBD_A>>
            +BigInt id (PK)
            +String idegib
            +String kod_kst
            +String funkcja_ogolna
            +String building_type
            +String funkcja_szczegolowa
            +String name
            +SmallInt levels
            +JSONB tags
            +MultiPolygon geom (SRID 4326)
        }

        class Place {
            <<OT_OIKM_P / OT_OIOR_P / OT_KUSK_A / OT_KUZA_A>>
            +BigInt id (PK)
            +String source_layer
            +String category
            +String rodzaj
            +String name
            +Geometry geom (SRID 4326)
        }

        class AddressPoint {
            <<PRG>>
            +BigInt id (PK)
            +BigInt building_id (FK, nullable)
            +String id_iip
            +String ulica
            +String numer
            +String kod_pocztowy
            +String miejscowosc
            +String gmina
            +String teryt_gmi
            +String id_ulic
            +String id_simc
            +String data_nad
            +Point geom (SRID 4326)
            +DateTime imported_at
        }

        class Road {
            <<Post-MVP / OT_SKJZ_L>>
            +BigInt id (PK)
            +String klasa_drogi
            +String material_nawierzchni
            +String nazwa
            +MultiLineString geom (SRID 4326)
        }

        class LandUse {
            <<Post-MVP / OT_PTLZ_A>>
            +BigInt id (PK)
            +String kategoria
            +MultiPolygon geom (SRID 4326)
        }

        OTObiektTopograficzny <|-- AdminArea : inherits
        OTObiektTopograficzny <|-- Building : inherits
        OTObiektTopograficzny <|-- Place : inherits
        OTObiektTopograficzny <|-- Road : inherits
        OTObiektTopograficzny <|-- LandUse : inherits
    }

    namespace GIS_UserWorkspace {
        class UserArea {
            +BigInt id (PK)
            +BigInt owner_id (FK)
            +String name
            +Text description
            +Polygon geom (SRID 4326)
            +Float area_m2
            +DateTime created_at
            +DateTime updated_at
        }

        class AnalysisSelection {
            +BigInt id (PK)
            +BigInt owner_id (FK)
            +BigInt area_id (FK)
            +String layer_name
            +String operation
            +JSONB filters_json
            +Integer feature_count
            +JSONB summary_json
            +DateTime created_at
        }

        class SelectionBuilding {
            +BigInt id (PK)
            +BigInt selection_id (FK)
            +BigInt building_id (FK)
        }
    }

    namespace AI_Chat_Audit {
        class Conversation {
            +BigInt id (PK)
            +BigInt owner_id (FK)
            +BigInt area_id (FK, nullable)
            +String title
            +DateTime created_at
            +DateTime updated_at
        }

        class ChatMessage {
            +BigInt id (PK)
            +BigInt conversation_id (FK)
            +BigInt selection_id (FK, nullable)
            +String role
            +Text content
            +JSONB tool_calls_json
            +DateTime created_at
        }

        class ToolExecutionLog {
            +BigInt id (PK)
            +BigInt owner_id (FK)
            +BigInt conversation_id (FK, nullable)
            +String tool_name
            +JSONB arguments_json
            +String status
            +Integer duration_ms
            +Text error_message
            +DateTime created_at
        }
    }

    User "1" --> "0..*" UserArea : owns
    User "1" --> "0..*" AnalysisSelection : owns
    User "1" --> "0..*" Conversation : owns
    User "1" --> "0..*" ToolExecutionLog : triggers

    UserArea "1" --> "0..*" AnalysisSelection : spatial_scope
    UserArea "0..1" <-- "0..*" Conversation : active_context

    AnalysisSelection "1" --> "0..*" SelectionBuilding : contains
    Building "1" --> "0..*" SelectionBuilding : matched_in
    Building "0..1" <-- "0..*" AddressPoint : addressed_by

    Conversation "1" --> "0..*" ChatMessage : has
    AnalysisSelection "0..1" <-- "0..*" ChatMessage : references
    Conversation "0..1" <-- "0..*" ToolExecutionLog : audited_in
```

---

## 3. Diagram encji i relacji (schemat fizyczny PostgreSQL / PostGIS)

```mermaid
erDiagram
    AUTH_USER {
        bigint id PK
        varchar username UK
        varchar email
        varchar password
        boolean is_active
        timestamptz date_joined
    }

    GIS_BUILDING {
        bigint id PK
        varchar lokalny_id "OT_ObiektTopograficzny.lokalnyId [B-Tree]"
        varchar przestrzen_nazw "OT_ObiektTopograficzny.przestrzenNazw"
        timestamptz wersja "OT_ObiektTopograficzny.wersja"
        timestamptz poczatek_wersji_obiektu "OT_ObiektTopograficzny.poczatekWersjiObiektu"
        timestamptz koniec_wersji_obiektu "OT_ObiektTopograficzny.koniecWersjiObiektu"
        varchar oznaczenie_zmiany "OT_ObiektTopograficzny.oznaczenieZmiany"
        varchar zrodlo_danych "OT_ObiektTopograficzny.zrodloDanychGeometrycznych"
        varchar kategoria_istnienia "OT_ObiektTopograficzny.kategoriaIstnienia"
        text uwagi "OT_ObiektTopograficzny.uwagi"
        text informacja_dodatkowa "OT_ObiektTopograficzny.informacjaDodatkowa"
        varchar kod_karto10k "OT_ObiektTopograficzny.kodKarto10k"
        varchar kod_karto250k "OT_ObiektTopograficzny.kodKarto250k"
        varchar skrot_kartograficzny "OT_ObiektTopograficzny.skrotKartograficzny"
        varchar teryt "kod TERYT np. 1465"
        varchar idegib "IDEGIB identyfikator EGiB [B-Tree]"
        varchar kod_kst "KODKST np. 110, 103"
        varchar funkcja_ogolna "FUNKCJAOGOLNABUDYNKU [B-Tree]"
        varchar building_type "PRZEWAZAJACAFUNKCJABUDYNKU [B-Tree]"
        varchar funkcja_szczegolowa "FSBUD pelna lista funkcji"
        varchar name "NAZWA opcjonalna"
        smallint levels "LICZBAKONDYGNACJI"
        jsonb tags "dodatkowe metadane JSONB"
        geometry geom "MultiPolygon, SRID 4326 [GIST]"
        timestamptz imported_at
    }

    GIS_PLACE {
        bigint id PK
        varchar lokalny_id "OT_ObiektTopograficzny.lokalnyId [B-Tree]"
        varchar przestrzen_nazw "OT_ObiektTopograficzny.przestrzenNazw"
        timestamptz wersja "OT_ObiektTopograficzny.wersja"
        varchar source_layer "OT_OIKM_P | OT_OIOR_P | OT_KUSK_A | OT_KUZA_A"
        varchar category "komunikacja | obiekty_specjalne | rekreacja_i_zielen | dziedzictwo"
        varchar rodzaj "RODZAJ BDOT10k [B-Tree]"
        varchar name "NAZWA / INFORMACJADODATKOWA"
        text informacja_dodatkowa "OT_ObiektTopograficzny.informacjaDodatkowa"
        varchar kategoria_istnienia "OT_ObiektTopograficzny.kategoriaIstnienia"
        geometry geom "Geometry (Point/Polygon), SRID 4326 [GIST]"
        timestamptz imported_at
    }

    GIS_ADDRESS_POINT {
        bigint id PK
        bigint building_id FK "nullable, powiazanie z GIS_BUILDING"
        varchar id_iip "ID_IIP PRG [B-Tree]"
        varchar ulica "NAZWA_ULC [B-Tree]"
        varchar numer "NUMER_PORZ"
        varchar kod_pocztowy "KOD_POCZT"
        varchar miejscowosc "NAZWA_MSC"
        varchar gmina "NAZWA_GMI"
        varchar teryt_gmi "TERYT_GMI"
        varchar id_ulic "ID_ULIC [B-Tree]"
        varchar id_simc "ID_SIMC"
        varchar data_nad "DATA_NAD"
        geometry geom "Point, SRID 4326 [GIST]"
        timestamptz imported_at
    }

    GIS_ADMIN_AREA {
        bigint id PK
        varchar lokalny_id "LOKALNYID z OT_ADJA_A [B-Tree]"
        varchar teryt "kod TERYT jednostki [B-Tree]"
        varchar rodzaj "np. gmina, dzielnica, powiat"
        varchar name "NAZWA jednostki"
        smallint admin_level
        geometry geom "MultiPolygon, SRID 4326 [GIST]"
    }

    GIS_USER_AREA {
        bigint id PK
        bigint owner_id FK
        varchar name
        text description
        geometry geom "Polygon, SRID 4326 [GIST]"
        double_precision area_m2 "wyliczone w EPSG:2180"
        timestamptz created_at
        timestamptz updated_at
    }

    GIS_ANALYSIS_SELECTION {
        bigint id PK
        bigint owner_id FK
        bigint area_id FK
        varchar layer_name "buildings"
        varchar operation "select_by_polygon | search_features"
        jsonb filters_json "parametry zapytania"
        integer feature_count
        jsonb summary_json "statystyki per kategoria dla LLM"
        timestamptz created_at
    }

    GIS_SELECTION_BUILDING {
        bigint id PK
        bigint selection_id FK
        bigint building_id FK
    }

    CHAT_CONVERSATION {
        bigint id PK
        bigint owner_id FK
        bigint area_id FK "nullable"
        varchar title
        timestamptz created_at
        timestamptz updated_at
    }

    CHAT_MESSAGE {
        bigint id PK
        bigint conversation_id FK
        bigint selection_id FK "nullable"
        varchar role "user | assistant | tool"
        text content
        jsonb tool_calls_json
        timestamptz created_at
    }

    CHAT_TOOL_EXECUTION_LOG {
        bigint id PK
        bigint owner_id FK
        bigint conversation_id FK "nullable"
        varchar tool_name
        jsonb arguments_json
        varchar status "success | error | timeout"
        integer duration_ms
        text error_message
        timestamptz created_at
    }

    AUTH_USER ||--o{ GIS_USER_AREA : "owner_id"
    AUTH_USER ||--o{ GIS_ANALYSIS_SELECTION : "owner_id"
    AUTH_USER ||--o{ CHAT_CONVERSATION : "owner_id"
    AUTH_USER ||--o{ CHAT_TOOL_EXECUTION_LOG : "owner_id"

    GIS_USER_AREA ||--o{ GIS_ANALYSIS_SELECTION : "area_id"
    GIS_USER_AREA |o--o{ CHAT_CONVERSATION : "area_id"

    GIS_ANALYSIS_SELECTION ||--o{ GIS_SELECTION_BUILDING : "selection_id"
    GIS_BUILDING ||--o{ GIS_SELECTION_BUILDING : "building_id"
    GIS_BUILDING |o--o{ GIS_ADDRESS_POINT : "building_id"

    CHAT_CONVERSATION ||--o{ CHAT_MESSAGE : "conversation_id"
    GIS_ANALYSIS_SELECTION |o--o{ CHAT_MESSAGE : "selection_id"
    CHAT_CONVERSATION |o--o{ CHAT_TOOL_EXECUTION_LOG : "conversation_id"
```

### Rzeczywisty diagram schematu `public` (PostgreSQL / PostGIS)

Poniższy diagram wygenerowany bezpośrednio z bazy danych `geoportal` (schemat `public`) przedstawia wszystkie tabele domenowe (`gis_*`, `chat_*`), tabele uwierzytelniania i administracji Django (`auth_*`, `django_*`) oraz systemowe widoki/tabele metadanych przestrzennych PostGIS (`geometry_columns`, `geography_columns`, `spatial_ref_sys`):

![Diagram ER schematu public bazy geoportal w PostgreSQL/PostGIS](db_schema_public.png)

---

## 4. Zakres wdrożenia: MVP vs Po MVP

| Encja / Tabela | Etap | Rola w systemie |
| --- | --- | --- |
| `auth_user` | **MVP** | Konta użytkowników, JWT (`simplejwt`) i sesje webowe. |
| `gis_building` | **MVP** | Główna warstwa przestrzenna BDOT10k (`OT_BUBD_A`, 167 098 budynków Warszawy z `data/BDOT/PL.PZGiK.330.BDOT10k.1465__OT_BUBD_A.gpkg` — w tym `funkcja_szczegolowa` z `FSBUD`). |
| `gis_place` | **MVP** | Wybrane miejsca i POI BDOT10k (`OT_OIKM_P` komunikacja/metro, `OT_OIOR_P` pomniki/fontanny, `OT_KUSK_A` parki/sport, `OT_KUZA_A` zespoły historyczne i muzea). |
| `gis_address_point` | **MVP** | Punkty adresowe PRG (`data/PRG_PunktyAdresowe_1465.shp`, 127 080 punktów dla Warszawy) powiązane przestrzennie z `gis_building`. |
| `gis_user_area` | **MVP** | Poligony rysowane przez użytkownika na mapie Leaflet (`EPSG:4326`, metryczna powierzchnia z `EPSG:2180`). |
| `gis_analysis_selection` + `gis_selection_building` | **MVP** | Zapis wyników selekcji przestrzennej (`ST_Intersects`), podsumowania dla MCP/LLM oraz powiązanych budynków dla GeoJSON API. |
| `chat_conversation` + `chat_message` | **MVP** | Historia czatu AI powiązana z właścicielem, opcjonalnie aktywnym obszarem i wynikiem selekcji. |
| `chat_tool_execution_log` | **MVP (lekka wersja)** | Audyt wywołań narzędzi MCP, czasu wykonania i błędów. |
| `gis_admin_area` | **Po MVP** | Jednostki podziału terytorialnego BDOT10k (`OT_ADJA_A`, kody `TERYT`) do filtrowania dzielnic i gmin. |
| Kolejne klasy BDOT10k (`OT_SKJZ_L`, `OT_PTLZ_A` itp.) | **Po MVP** | Drogi, pokrycie terenu i obiekty użyteczności publicznej do zapytań wielowarstwowych i buforów. |

---

## 5. Indeksy i ograniczenia kluczowe dla wydajności

1. **Indeksy przestrzenne (`GIST`)** na kolumnach `geom` w `gis_building`, `gis_user_area` (oraz `gis_admin_area`) — zapewniają zapytania `ST_Intersects` w kilkanaście–kilkadziesiąt ms przy 167 tys. budynków.
2. **Indeksy `B-Tree`** na:
   - `gis_building(building_type)`, `gis_building(funkcja_ogolna)`, `gis_building(idegib)`, `gis_building(lokalny_id)`,
   - `gis_admin_area(admin_level, name)`, `gis_admin_area(teryt)`,
   - `gis_user_area(owner_id, created_at)`,
   - `gis_analysis_selection(owner_id, created_at)`,
   - `chat_message(conversation_id, created_at)`.
3. **Unikalność w tabeli łączącej:** `UNIQUE (selection_id, building_id)` w `gis_selection_building`, aby ten sam budynek nie został zapisany podwójnie w jednej selekcji.
4. **Bezpieczeństwo i limity aplikacyjne:**
   - W `gis_user_area` walidacja poprawności geometrii (`ST_IsValid`), typu (`Polygon`) oraz maksymalnej dopuszczalnej powierzchni obszaru (`100 km²` w MVP).
   - Każde zapytanie o `UserArea`, `AnalysisSelection`, `Conversation` i `ChatMessage` zawsze filtruje po `owner=request.user` (lub zaufanym `user_id` z kontekstu serwera).
