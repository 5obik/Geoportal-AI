from pydantic import BaseModel, Field


class SelectionSummary(BaseModel):
    """Ustrukturyzowane podsumowanie selekcji zwracane do LLM bez surowych geometrii.

    Structured summary returned to the LLM instead of raw geometries.
    """

    selection_id: int
    area_id: int | None = None
    layer_name: str = "buildings"
    total_count: int = Field(ge=0)
    categories: dict[str, int] = Field(default_factory=dict)
    truncated: bool = False


class AreaCalculationResult(BaseModel):
    """Wynik obliczenia powierzchni metrycznej w metrach kwadratowych i hektarach.

    Metric area calculation result in square meters and hectares.
    """

    area_id: int
    area_name: str = ""
    area_m2: float = Field(ge=0.0)
    area_ha: float = Field(ge=0.0)


class FeatureCountResult(BaseModel):
    """Wynik zliczania obiektów w obszarze użytkownika lub w istniejącej selekcji.

    Count result for features within an area or selection.
    """

    area_id: int | None = None
    selection_id: int | None = None
    building_type: str | None = None
    total_count: int = Field(ge=0)


class MatchedFeatureSample(BaseModel):
    """Lekka próbka metadanych budynku lub miejsca BDOT10k bez współrzędnych geometrii.

    Lightweight BDOT10k building or place metadata without coordinates.
    """

    id: int
    lokalny_id: str = ""
    idegib: str = ""
    name: str = ""
    informacja_dodatkowa: str = ""
    building_type: str = "unspecified"
    funkcja_ogolna: str = ""
    funkcja_szczegolowa: str = ""
    kod_kst: str = ""
    levels: int | None = None
    kategoria_istnienia: str = ""
    category: str = ""
    source_layer: str = ""
    addresses: list[str] = Field(default_factory=list)


class FeatureSearchResult(BaseModel):
    """Podsumowanie wyszukiwania z filtrami oraz lista dopasowanych próbek dla LLM.

    Filtered search summary and sample matches returned to the LLM.
    """

    selection_id: int
    area_id: int
    total_count: int = Field(ge=0)
    categories: dict[str, int] = Field(default_factory=dict)
    matched_samples: list[MatchedFeatureSample] = Field(default_factory=list)
    truncated: bool = False
