(function () {
    "use strict";

    var statusNode = document.getElementById("map-status");
    var hasBridge = typeof QWebChannel !== "undefined" && window.qt && qt.webChannelTransport;
    if (hasBridge) {
        document.body.classList.add("caist-embedded");
    }

    function report(message) {
        statusNode.textContent = message;
        if (window.caistBridge) {
            window.caistBridge.reportStatus(message);
        }
    }

    if (typeof L === "undefined") {
        var leafletError = "Leaflet lokal tidak termuat. Periksa file map/vendor dan konfigurasi WebEngine.";
        report(leafletError);
        if (hasBridge) {
            new QWebChannel(qt.webChannelTransport, function (channel) {
                channel.objects.caistBridge.reportStatus(leafletError);
            });
        }
        return;
    }

    var map = L.map("map").setView([-6.9175, 107.6191], 10);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    }).addTo(map);

    var mapNode = map.getContainer();
    var initialFitPending = false;
    var resizeFrame = 0;

    function scheduleSizeRefresh() {
        if (resizeFrame) {
            return;
        }
        resizeFrame = window.requestAnimationFrame(function () {
            resizeFrame = 0;
            if (document.hidden || !mapNode.clientWidth || !mapNode.clientHeight) {
                return;
            }
            map.invalidateSize({animate: false, debounceMoveend: true});
            if (initialFitPending) {
                initialFitPending = false;
                fitToData();
            }
        });
    }

    new ResizeObserver(scheduleSizeRefresh).observe(mapNode);
    document.addEventListener("visibilitychange", scheduleSizeRefresh);

    function popupContent(properties, keys) {
        var root = document.createElement("div");
        keys.forEach(function (key) {
            if (properties[key] === null || properties[key] === undefined || properties[key] === "") {
                return;
            }
            var row = document.createElement("div");
            var label = document.createElement("strong");
            label.textContent = key + ": ";
            row.appendChild(label);
            row.appendChild(document.createTextNode(String(properties[key])));
            root.appendChild(row);
        });
        return root;
    }

    var overlays = {};
    var fitLayers = [];
    var indexLayer;
    var indexLegend;
    var districtFeatures = [];

    function indexColor(score) {
        var fraction = Math.min(100, Math.max(0, score)) / 100;
        var light = [245, 239, 255];
        var dark = [91, 33, 182];
        return "rgb(" + light.map(function (value, i) {
            return Math.round(value + fraction * (dark[i] - value));
        }).join(", ") + ")";
    }

    function syncIndexLegend() {
        if (indexLegend) {
            indexLegend.hidden = !(indexLayer && map.hasLayer(indexLayer) && indexLayer.getLayers().length);
        }
    }

    function updateH1Index(serialized) {
        if (!indexLayer) {
            return;
        }
        var values = JSON.parse(serialized);
        indexLayer.clearLayers();
        districtFeatures.forEach(function (feature) {
            var result = values[feature.properties.district_code];
            if (!result || !Number.isFinite(result.score) || !Number.isFinite(result.rain_mm)) {
                return;
            }
            indexLayer.addData({
                type: "Feature",
                geometry: feature.geometry,
                properties: Object.assign({}, feature.properties, result)
            });
        });
        syncIndexLegend();
    }
    function addLayer(layer, name, style, popupKeys) {
        if (!layer || layer.status !== "available" || !layer.geojson) {
            return;
        }
        var geoLayer = L.geoJSON(layer.geojson, {
            style: style,
            attribution: "&copy; OpenStreetMap contributors",
            onEachFeature: function (feature, item) {
                item.bindPopup(popupContent(feature.properties || {}, popupKeys));
            }
        });
        geoLayer.addTo(map);
        overlays[name] = geoLayer;
        fitLayers.push(geoLayer);
    }

    function fitToData() {
        if (!fitLayers.length) {
            return;
        }
        var group = L.featureGroup(fitLayers);
        if (group.getBounds().isValid()) {
            map.fitBounds(group.getBounds(), {padding: [18, 18], maxZoom: 12, animate: false});
        }
    }

    function addLegend() {
        var legend = L.control({position: "bottomleft"});
        legend.onAdd = function () {
            var div = L.DomUtil.create("div", "map-legend");
            [["legend-area", "Batas kecamatan"], ["legend-line", "Jaringan sungai"]]
                .forEach(function (entry) {
                    var row = document.createElement("div");
                    var swatch = document.createElement("span");
                    swatch.className = entry[0];
                    row.appendChild(swatch);
                    row.appendChild(document.createTextNode(entry[1]));
                    div.appendChild(row);
                });
            indexLegend = document.createElement("div");
            indexLegend.className = "h1-legend";
            indexLegend.hidden = true;
            indexLegend.textContent = "Indeks H+1 eksperimental";
            var gradient = document.createElement("div");
            gradient.className = "h1-gradient";
            indexLegend.appendChild(gradient);
            var range = document.createElement("div");
            range.className = "h1-scale";
            range.appendChild(document.createElement("span")).textContent = "0";
            range.appendChild(document.createElement("span")).textContent = "100";
            indexLegend.appendChild(range);
            div.appendChild(indexLegend);
            return div;
        };
        legend.addTo(map);
    }

    function initialize(payload) {
        addLayer(payload.boundaries, "Batas administrasi", {
            color: "#475569", weight: 1, fillColor: "#bfdbfe", fillOpacity: 0.22
        }, ["district_name", "district_code", "parent_name", "parent_code", "source_name"]);
        addLayer(payload.rivers, "Jaringan sungai", {
            color: "#168aad", weight: 1.5, opacity: 0.85
        }, ["name", "waterway", "width", "@id"]);

        if (payload.boundaries.status === "available" && payload.boundaries.geojson) {
            districtFeatures = payload.boundaries.geojson.features;
            indexLayer = L.geoJSON(null, {
                style: function (feature) {
                    return {color: "#5b21b6", weight: 1, fillColor: indexColor(feature.properties.score), fillOpacity: 0.72};
                },
                onEachFeature: function (feature, item) {
                    var properties = feature.properties;
                    item.bindPopup(popupContent({
                        "Kecamatan": properties.district_name,
                        "Kabupaten/kota": properties.parent_name,
                        "Hujan H+1": properties.rain_mm.toLocaleString("id-ID", {maximumFractionDigits: 1}) + " mm",
                        "Indeks H+1 eksperimental": properties.score.toLocaleString("id-ID", {maximumFractionDigits: 1}) + " / 100"
                    }, ["Kecamatan", "Kabupaten/kota", "Hujan H+1", "Indeks H+1 eksperimental"]));
                }
            });
            indexLayer.addTo(map);
            overlays["Indeks potensi banjir H+1"] = indexLayer;
            map.on("overlayadd overlayremove", syncIndexLegend);
        }
        if (Object.keys(overlays).length) {
            L.control.layers(null, overlays, {collapsed: false}).addTo(map);
            initialFitPending = true;
            scheduleSizeRefresh();
        }
        addLegend();
        var b = payload.boundaries;
        var r = payload.rivers;
        var boundaryMessage = b.message ? " — " + b.message : "";
        var riverMessage = r.message ? " — " + r.message : "";
        report(
            "Batas: " + (b.count || 0) + " poligon (" + b.status + boundaryMessage + ") | " +
            "Sungai: " + (r.count || 0) + " garis (" + r.status + riverMessage + ") | " +
            payload.coverage_note + " | Basemap OpenStreetMap memerlukan internet."
        );
    }

    var FitControl = L.Control.extend({
        onAdd: function () {
            var button = L.DomUtil.create("button", "fit-map");
            button.type = "button";
            button.textContent = "Fit data";
            button.title = "Sesuaikan tampilan dengan cakupan layer";
            L.DomEvent.disableClickPropagation(button);
            L.DomEvent.on(button, "click", fitToData);
            return button;
        }
    });
    new FitControl({position: "topleft"}).addTo(map);

    window.caistMap = {map: map, fitToData: fitToData, scheduleSizeRefresh: scheduleSizeRefresh};

    if (!hasBridge) {
        report("Bridge data peta desktop tidak tersedia.");
        return;
    }
    new QWebChannel(qt.webChannelTransport, function (channel) {
        window.caistBridge = channel.objects.caistBridge;
        window.caistBridge.getMapData(function (serialized) {
            try {
                initialize(JSON.parse(serialized));
                window.caistBridge.h1IndexChanged.connect(updateH1Index);
                window.caistBridge.getH1Index(updateH1Index);
            } catch (error) {
                report("Data peta gagal diproses: " + error.message);
            }
        });
    });
})();
