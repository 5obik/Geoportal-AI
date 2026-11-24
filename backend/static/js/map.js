(function () {
    const mapElement = document.getElementById("map");
    if (!mapElement) {
        return;
    }

    const DEFAULT_CENTER = [52.2297, 21.0122];
    const DEFAULT_ZOOM = 12;

    const statusEl = document.getElementById("map-status");
    const saveBar = document.getElementById("save-polygon-bar");
    const nameInput = document.getElementById("new-area-name");
    const btnSave = document.getElementById("btn-save-polygon");
    const btnCancel = document.getElementById("btn-cancel-polygon");
    const btnResetView = document.getElementById("btn-reset-view");
    const btnClearSelection = document.getElementById("btn-clear-selection");
    const activeBadge = document.getElementById("active-area-badge");
    const chatAreaInput = document.getElementById("chat-area-id");
    const chatForm = document.getElementById("chat-form");
    const chatInput = document.getElementById("chat-input");

    let pendingLayer = null;
    let activeAreaId = null;
    const layersByAreaId = new Map();

    function escapeHtml(value) {
        return String(value ?? "")
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    function getCsrfToken() {
        const meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.content : "";
    }

    function setStatus(message, type) {
        statusEl.textContent = message;
        statusEl.className = "map-status" + (type ? " " + type : "");
    }

    async function apiRequest(url, options) {
        const headers = {
            "Content-Type": "application/json",
            "X-CSRFToken": getCsrfToken(),
            ...(options && options.headers ? options.headers : {}),
        };
        const response = await fetch(url, { ...options, headers });
        if (!response.ok) {
            let detail = "Błąd komunikacji z serwerem.";
            try {
                const body = await response.json();
                detail = JSON.stringify(body);
            } catch (_err) {
                detail = response.statusText || detail;
            }
            throw new Error(detail);
        }
        if (response.status === 204) {
            return null;
        }
        return response.json();
    }

    const map = L.map("map").setView(DEFAULT_CENTER, DEFAULT_ZOOM);

    const geoportalOrto = L.tileLayer(
        "https://mapy.geoportal.gov.pl/wss/service/PZGIK/ORTO/WMTS/StandardResolution" +
            "?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=ORTOFOTOMAPA&STYLE=default" +
            "&TILEMATRIXSET=EPSG:3857&TILEMATRIX=EPSG:3857:{z}&TILEROW={y}&TILECOL={x}" +
            "&FORMAT=image/jpeg",
        {
            minZoom: 0,
            maxZoom: 19,
            tileSize: 256,
            attribution:
                '&copy; <a href="https://www.geoportal.gov.pl/">Geoportal.gov.pl (GUGiK)</a>',
        }
    );

    const osmStandard = L.tileLayer("/gis/tiles/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    });

    const osmCartoVoyager = L.tileLayer(
        "https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png",
        {
            maxZoom: 20,
            subdomains: "abcd",
            attribution:
                '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; CARTO',
        }
    );

    const osmCartoLight = L.tileLayer(
        "https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png",
        {
            maxZoom: 20,
            subdomains: "abcd",
            attribution:
                '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; CARTO',
        }
    );

    geoportalOrto.addTo(map);
    L.control.layers(
        {
            "Ortofotomapa (Geoportal WMTS)": geoportalOrto,
            "OpenStreetMap": osmStandard,
            "OSM CARTO Voyager": osmCartoVoyager,
            "OSM CARTO Jasny": osmCartoLight,
        },
        {},
        { position: "topright" }
    ).addTo(map);

    const drawnItems = new L.FeatureGroup();
    map.addLayer(drawnItems);

    const selectionLayer = L.geoJSON(null, {
        style: {
            color: "#d97706",
            weight: 2,
            fillColor: "#f59e0b",
            fillOpacity: 0.45,
        },
        pointToLayer: function (_feature, latlng) {
            return L.circleMarker(latlng, {
                radius: 7,
                color: "#d97706",
                weight: 2,
                fillColor: "#f59e0b",
                fillOpacity: 0.8,
            });
        },
        onEachFeature: function (feature, layer) {
            const props = feature.properties || {};
            const isPlace = props.feature_kind === "place";
            const displayName = props.name || props.informacja_dodatkowa;
            const title = escapeHtml(displayName || (isPlace ? "Miejsce BDOT10k" : "Budynek"));
            const kind = escapeHtml(props.building_type || "unspecified");
            const lines = [`<strong>${title}</strong>`, `${isPlace ? "Rodzaj" : "Typ"}: ${kind}`];
            if (!isPlace && props.name && props.informacja_dodatkowa) {
                lines.push(`Info: ${escapeHtml(props.informacja_dodatkowa)}`);
            }
            if (isPlace) {
                if (props.category) {
                    lines.push(`Kategoria: ${escapeHtml(props.category)}`);
                }
                if (props.source_layer) {
                    lines.push(`Warstwa BDOT10k: ${escapeHtml(props.source_layer)}`);
                }
                lines.push(`ID lokalne: ${escapeHtml(props.lokalny_id || props.id)}`);
            } else {
                if (props.address) {
                    lines.push(`Adres: ${escapeHtml(props.address)}`);
                }
                if (props.funkcja_szczegolowa && props.funkcja_szczegolowa !== props.building_type) {
                    lines.push(
                        `Funkcje szczegółowe: ${escapeHtml(props.funkcja_szczegolowa.replace(/\|/g, ", "))}`
                    );
                }
                if (props.funkcja_ogolna && props.funkcja_ogolna !== props.building_type) {
                    lines.push(`Funkcja ogólna: ${escapeHtml(props.funkcja_ogolna)}`);
                }
                if (props.levels !== null && props.levels !== undefined) {
                    lines.push(`Kondygnacje: ${escapeHtml(props.levels)}`);
                }
                if (props.kategoria_istnienia && props.kategoria_istnienia !== "eksploatowany") {
                    lines.push(`Stan: ${escapeHtml(props.kategoria_istnienia)}`);
                }
                if (props.idegib) {
                    lines.push(`ID EGiB: ${escapeHtml(props.idegib)}`);
                } else if (props.lokalny_id) {
                    lines.push(`ID lokalne: ${escapeHtml(props.lokalny_id)}`);
                } else {
                    lines.push(`ID: ${escapeHtml(props.id)}`);
                }
            }
            layer.bindPopup(lines.join("<br>"));
        },
    }).addTo(map);

    const drawControl = new L.Control.Draw({
        position: "topleft",
        draw: {
            polygon: {
                allowIntersection: false,
                showArea: true,
                shapeOptions: { color: "#2563eb", weight: 2 },
            },
            rectangle: {
                shapeOptions: { color: "#2563eb", weight: 2 },
            },
            polyline: false,
            circle: false,
            marker: false,
            circlemarker: false,
        },
        edit: {
            featureGroup: drawnItems,
            edit: true,
            remove: true,
        },
    });
    map.addControl(drawControl);

    function applyLayerStyle(layer, isActive) {
        if (typeof layer.setStyle === "function") {
            layer.setStyle({
                color: isActive ? "#1d4ed8" : "#2563eb",
                weight: isActive ? 3 : 2,
                fillOpacity: isActive ? 0.3 : 0.15,
            });
        }
    }

    function updateSidebarActiveState() {
        document.querySelectorAll(".area-card").forEach((card) => {
            const cardId = Number(card.dataset.areaId);
            card.classList.toggle("active", cardId === activeAreaId);
        });
    }

    function selectArea(areaId, areaName) {
        activeAreaId = areaId;
        chatAreaInput.value = areaId ? String(areaId) : "";
        activeBadge.textContent = areaId ? areaName : "Rozmowa ogólna";

        layersByAreaId.forEach((layer, id) => {
            applyLayerStyle(layer, id === activeAreaId);
        });
        updateSidebarActiveState();

        if (window.htmx) {
            const historyUrl = areaId
                ? "/chat/partials/history/?area_id=" + encodeURIComponent(areaId)
                : "/chat/partials/history/";
            window.htmx.ajax("GET", historyUrl, {
                target: "#chat-messages",
                swap: "innerHTML",
            });
        }
    }

    function bindSavedLayer(layer, area) {
        layer.areaId = area.id;
        layer.areaName = area.name;
        layersByAreaId.set(area.id, layer);
        layer.bindTooltip(`${area.name} (${area.area_ha} ha)`);
        layer.on("click", function () {
            selectArea(area.id, area.name);
        });
    }

    function addAreaToMap(area) {
        const geoJsonGroup = L.geoJSON(area.geometry);
        let addedLayer = null;
        geoJsonGroup.eachLayer(function (layer) {
            drawnItems.addLayer(layer);
            bindSavedLayer(layer, area);
            addedLayer = layer;
        });
        return addedLayer;
    }

    async function loadSavedAreas() {
        try {
            const data = await apiRequest("/api/gis/areas/", { method: "GET" });
            const areas = data.results || data;
            drawnItems.clearLayers();
            layersByAreaId.clear();
            areas.forEach(addAreaToMap);
            if (areas.length > 0) {
                setStatus(`Wczytano zapisane obszary (${areas.length}).`, "success");
            }
        } catch (err) {
            setStatus("Nie udało się wczytać zapisanych obszarów: " + err.message, "error");
        }
    }

    function refreshAreasSidebar() {
        if (window.htmx) {
            window.htmx.trigger(document.body, "areasChanged");
        }
    }

    function hideSaveBar() {
        saveBar.classList.add("hidden");
        nameInput.value = "";
    }

    map.on(L.Draw.Event.CREATED, function (event) {
        if (pendingLayer && drawnItems.hasLayer(pendingLayer)) {
            drawnItems.removeLayer(pendingLayer);
        }
        pendingLayer = event.layer;
        drawnItems.addLayer(pendingLayer);
        const suggestedCount = layersByAreaId.size + 1;
        nameInput.value = `Obszar ${suggestedCount}`;
        saveBar.classList.remove("hidden");
        nameInput.focus();
        setStatus("Nadaj nazwę i kliknij „Zapisz poligon”, aby zapisać go w bazie.", "");
    });

    btnSave.addEventListener("click", async function () {
        if (!pendingLayer) {
            return;
        }
        const name = nameInput.value.trim();
        if (!name) {
            setStatus("Podaj nazwę obszaru przed zapisem.", "error");
            nameInput.focus();
            return;
        }
        try {
            const geojson = pendingLayer.toGeoJSON();
            const created = await apiRequest("/api/gis/areas/", {
                method: "POST",
                body: JSON.stringify({
                    name: name,
                    geometry: geojson.geometry,
                }),
            });
            bindSavedLayer(pendingLayer, created);
            pendingLayer = null;
            hideSaveBar();
            selectArea(created.id, created.name);
            refreshAreasSidebar();
            setStatus(`Zapisano obszar „${created.name}” (${created.area_ha} ha).`, "success");
        } catch (err) {
            setStatus("Błąd zapisu poligonu: " + err.message, "error");
        }
    });

    btnCancel.addEventListener("click", function () {
        if (pendingLayer && drawnItems.hasLayer(pendingLayer)) {
            drawnItems.removeLayer(pendingLayer);
        }
        pendingLayer = null;
        hideSaveBar();
        setStatus("Anulowano zapis nowego poligonu.", "");
    });

    map.on(L.Draw.Event.EDITED, async function (event) {
        const editedLayers = event.layers;
        const updates = [];
        editedLayers.eachLayer(function (layer) {
            if (!layer.areaId) {
                return;
            }
            const geojson = layer.toGeoJSON();
            updates.push(
                apiRequest(`/api/gis/areas/${layer.areaId}/`, {
                    method: "PATCH",
                    body: JSON.stringify({ geometry: geojson.geometry }),
                }).then(function (updated) {
                    bindSavedLayer(layer, updated);
                })
            );
        });
        if (updates.length === 0) {
            return;
        }
        try {
            await Promise.all(updates);
            refreshAreasSidebar();
            setStatus(`Zaktualizowano geometrię (${updates.length}).`, "success");
        } catch (err) {
            setStatus("Błąd edycji poligonu: " + err.message, "error");
            loadSavedAreas();
        }
    });

    map.on(L.Draw.Event.DELETED, async function (event) {
        const deletedLayers = event.layers;
        const deletions = [];
        deletedLayers.eachLayer(function (layer) {
            if (layer === pendingLayer) {
                pendingLayer = null;
                hideSaveBar();
            }
            if (!layer.areaId) {
                return;
            }
            const deletedId = layer.areaId;
            deletions.push(
                apiRequest(`/api/gis/areas/${deletedId}/`, {
                    method: "DELETE",
                }).then(function () {
                    layersByAreaId.delete(deletedId);
                    if (activeAreaId === deletedId) {
                        selectArea(null, "");
                    }
                })
            );
        });
        if (deletions.length === 0) {
            return;
        }
        try {
            await Promise.all(deletions);
            refreshAreasSidebar();
            setStatus(`Usunięto obszar(y): ${deletions.length}.`, "success");
        } catch (err) {
            setStatus("Błąd usuwania poligonu: " + err.message, "error");
            loadSavedAreas();
        }
    });

    btnResetView.addEventListener("click", function () {
        map.setView(DEFAULT_CENTER, DEFAULT_ZOOM);
    });

    if (btnClearSelection) {
        btnClearSelection.addEventListener("click", function () {
            selectionLayer.clearLayers();
            setStatus("Wyczyszczono podświetlenie selekcji.", "");
        });
    }

    document.body.addEventListener("click", function (event) {
        const quickBtn = event.target.closest(".quick-prompt-btn");
        if (!quickBtn || !chatForm || !chatInput) {
            return;
        }
        const promptText = quickBtn.dataset.prompt || quickBtn.textContent || "";
        if (!promptText.trim()) {
            return;
        }
        chatInput.value = promptText.trim();
        if (typeof chatForm.requestSubmit === "function") {
            chatForm.requestSubmit();
        } else {
            chatForm.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
        }
    });

    document.body.addEventListener("htmx:afterSwap", function (event) {
        if (event.detail && event.detail.target && event.detail.target.id === "areas-list") {
            updateSidebarActiveState();
        }
        if (event.detail && event.detail.target && event.detail.target.id === "chat-messages") {
            const chatBox = event.detail.target;
            if (chatBox.querySelector(".chat-bubble")) {
                const welcomeCard = chatBox.querySelector(".chat-welcome-card");
                if (welcomeCard) {
                    welcomeCard.remove();
                }
            }
            chatBox.scrollTop = chatBox.scrollHeight;
            const bubbles = chatBox.querySelectorAll("[data-selection-id]");
            if (bubbles.length > 0) {
                const latest = bubbles[bubbles.length - 1];
                const selectionId = Number(latest.dataset.selectionId);
                if (selectionId) {
                    window.geoportalMap.showSelection(selectionId);
                }
            }
        }
    });

    window.geoportalMap = {
        showSelection: async function (selectionId) {
            try {
                const geojson = await apiRequest(`/api/gis/selections/${selectionId}/geojson/`, {
                    method: "GET",
                });
                selectionLayer.clearLayers();
                selectionLayer.addData(geojson);
                const count = geojson.feature_count || (geojson.features ? geojson.features.length : 0);
                setStatus(`Wyświetlono selekcję #${selectionId} (${count} obiektów).`, "success");
            } catch (err) {
                setStatus("Nie udało się pobrać selekcji: " + err.message, "error");
            }
        },
        focusArea: function (areaId) {
            const layer = layersByAreaId.get(areaId);
            if (!layer) {
                return;
            }
            map.fitBounds(layer.getBounds(), { padding: [30, 30] });
            selectArea(areaId, layer.areaName);
        },
        renameArea: async function (areaId, currentName) {
            const newName = window.prompt("Nowa nazwa obszaru:", currentName);
            if (!newName || !newName.trim() || newName.trim() === currentName) {
                return;
            }
            try {
                const updated = await apiRequest(`/api/gis/areas/${areaId}/`, {
                    method: "PATCH",
                    body: JSON.stringify({ name: newName.trim() }),
                });
                const layer = layersByAreaId.get(areaId);
                if (layer) {
                    bindSavedLayer(layer, updated);
                }
                if (activeAreaId === areaId) {
                    activeBadge.textContent = updated.name;
                }
                refreshAreasSidebar();
                setStatus(`Zmieniono nazwę na „${updated.name}”.`, "success");
            } catch (err) {
                setStatus("Błąd zmiany nazwy: " + err.message, "error");
            }
        },
        deleteArea: async function (areaId) {
            if (!window.confirm("Czy na pewno chcesz usunąć ten obszar?")) {
                return;
            }
            try {
                await apiRequest(`/api/gis/areas/${areaId}/`, { method: "DELETE" });
                const layer = layersByAreaId.get(areaId);
                if (layer && drawnItems.hasLayer(layer)) {
                    drawnItems.removeLayer(layer);
                }
                layersByAreaId.delete(areaId);
                if (activeAreaId === areaId) {
                    selectArea(null, "");
                }
                refreshAreasSidebar();
                setStatus("Usunięto wybrany obszar.", "success");
            } catch (err) {
                setStatus("Błąd usuwania obszaru: " + err.message, "error");
            }
        },
    };

    loadSavedAreas();
})();
