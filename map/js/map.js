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

    var map = L.map("map", {preferCanvas: true, zoomSnap: 0.25}).setView([-6.9175, 107.6191], 10);
    var osmAttribution = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';
    var bigAttribution = "Batas © Badan Informasi Geospasial";
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: osmAttribution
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
    var villageLayerName = "Batas kelurahan/desa";
    var fitLayers = [];
    var indexLayer;
    var indexLegend;
    var villageFeatures = [];
    var villageItems = new Map();
    var villageHistory;
    var villageData = {};

    function indexGroup(code) {
        var groups = villageData.h1_groups;
        return groups ? groups.levels[groups.by_village[code]] : undefined;
    }

    function syncIndexLegend() {
        if (!indexLegend) {
            return;
        }
        indexLegend.hidden = !(indexLayer && map.hasLayer(indexLayer) && indexLayer.getLayers().length);
        var legendGroups = indexLegend.querySelector(".h1-groups");
        legendGroups.replaceChildren();
        var groups = villageData.h1_groups;
        if (groups) {
            groups.levels.slice().reverse().forEach(function (group) {
                var row = document.createElement("div");
                var swatch = appendText(row, "span", "", "legend-index");
                swatch.style.backgroundColor = group.color;
                row.appendChild(document.createTextNode(group.label));
                legendGroups.appendChild(row);
            });
        }
    }

    function appendText(parent, tag, content, style) {
        var node = document.createElement(tag);
        node.textContent = content;
        if (style) {
            node.className = style;
        }
        parent.appendChild(node);
        return node;
    }

    function indonesiaNumber(value, precision = 1) {
        return value.toLocaleString("id-ID", {maximumFractionDigits: precision});
    }


    function appendH1Details(content, code) {
        var forecast = villageData.h1 || {};
        if (!forecast.target) {
            return;
        }
        appendText(content, "h3", "Indeks banjir H+1 · " + forecast.target + " WIB");
        var rankings = forecast.rankings || {};
        var result = rankings[code];
        if (!result) {
            appendText(content, "p", "Prakiraan hujan 24 jam untuk wilayah ini belum tersedia.");
            return;
        }
        var group = indexGroup(code);
        var score = "Skor indeks " + indonesiaNumber(result.score, 3);
        appendText(content, "p", group ? group.label + " · " + score : score, "village-index");
        if (!group) {
            appendText(content, "p", "Ambang kategori belum tersedia.");
        }
        var fields = [
            ["Prakiraan hujan ECMWF", indonesiaNumber(result.rain_mm) + " mm"],
            ["Hari banjir terlapor s.d. 2023", result.report_days],
            ["Elevasi (persentil ke-10)", indonesiaNumber(result.elevation_p10_m) + " m"],
            ["Lahan terbangun", indonesiaNumber(result.built_up_share * 100) + "%"],
            ["Tinggi muka air", result.river ? indonesiaNumber(result.river.water_level_m, 2) + " m" : "—"],
            ["Debit sungai", result.river ? indonesiaNumber(result.river.discharge_m3_s, 2) + " m³/s" : "—"]
        ];
        var table = document.createElement("table");
        var body = table.createTBody();
        fields.forEach(function (entry) {
            var row = body.insertRow();
            appendText(row, "th", entry[0]).scope = "row";
            row.insertCell().textContent = entry[1];
        });
        content.appendChild(table);
        appendText(content, "p", "Arsip ECMWF " + forecast.retrieved, "village-source");
        if (result.river) {
            appendText(content, "p", "FFWS Pos " + result.station + " · " + forecast.river_time, "village-source");
        } else {
            appendText(content, "p", result.station ?
                "Pos " + result.station + " belum memiliki pembacaan yang cocok." :
                "Wilayah belum memiliki pasangan pos sungai dalam model.", "village-source");
        }
    }

    function villagePopup(properties) {
        var code = properties.adm4_code;
        var weather = (villageData.weather || {})[code];
        var history = villageHistory && villageHistory[code];
        var content = document.createElement("div");
        content.className = "village-popup";
        appendText(content, "h2", properties.village_name);
        appendText(content, "p", "Kec. " + properties.district_name + " · " + properties.parent_name, "village-parent");
        if (history) {
            var day = history.last_report.split("-").reverse().join("/");
            appendText(content, "p", "BNPB: " + history.reported_days + " tanggal terlapor · terakhir " + day);
        } else if (villageHistory) {
            appendText(content, "p", "BNPB: belum ada laporan yang cocok ke wilayah ini.");
        }

        appendH1Details(content, code);

        appendText(content, "h3", "Prakiraan cuaca BMKG");
        if (!weather || !weather.slots.length) {
            appendText(content, "p", "Belum ada prakiraan mendatang dalam arsip.");
            return content;
        }
        var table = document.createElement("table");
        var head = document.createElement("tr");
        ["Waktu (WIB)", "Cuaca", "°C", "% RH", "km/jam"].forEach(function (label) {
            var cell = appendText(head, "th", label);
            cell.scope = "col";
        });
        table.createTHead().appendChild(head);
        var body = table.createTBody();
        weather.slots.forEach(function (slot) {
            var row = body.insertRow();
            [slot.valid, slot.weather, slot.temperature, slot.humidity, slot.wind].forEach(function (value) {
                row.insertCell().textContent = value === "" || value == null ? "—" : value;
            });
        });
        content.appendChild(table);
        appendText(content, "p", "Sumber BMKG (Badan Meteorologi, Klimatologi, dan Geofisika) · Siklus " +
            weather.cycle, "village-source");
        return content;
    }

    function updateVillageData(serialized) {
        villageData = JSON.parse(serialized);
        if (!indexLayer) {
            return;
        }
        var values = (villageData.h1 || {}).rankings || {};
        indexLayer.clearLayers();
        villageFeatures.forEach(function (feature) {
            var code = feature.properties.adm4_code;
            var result = values[code];
            var group = indexGroup(code);
            if (result && group && Number.isFinite(result.score)) {
                indexLayer.addData({
                    type: "Feature",
                    geometry: feature.geometry,
                    properties: Object.assign({}, feature.properties, {indexScore: result.score, indexColor: group.color})
                });
            }
        });
        villageItems.forEach(function (item) {
            if (item.isPopupOpen()) {
                item.setPopupContent(villagePopup(item.feature.properties));
            }
        });
        syncIndexLegend();
    }

    function openVillage(code) {
        var village = villageItems.get(code);
        if (!village) {
            return false;
        }
        var areas = overlays[villageLayerName];
        if (!map.hasLayer(areas)) {
            areas.addTo(map);
        }
        initialFitPending = false;
        map.fitBounds(village.getBounds(), {padding: [35, 35], maxZoom: 15, animate: false});
        village.openPopup();
        return true;
    }

    function addLayer(layer, name, style, popupKeys, attribution) {
        if (!layer || layer.status !== "available" || !layer.geojson) {
            return;
        }
        var geoLayer = L.geoJSON(layer.geojson, {
            style: style,
            attribution: attribution,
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
            [
                [villageLayerName, "legend-area"],
                ["Batas kecamatan", "legend-district"],
                ["Jaringan sungai", "legend-line"]
            ].forEach(function (entry) {
                var name = entry[0];
                if (overlays[name]) {
                    var row = document.createElement("div");
                    appendText(row, "span", "", entry[1]);
                    row.appendChild(document.createTextNode(name));
                    div.appendChild(row);
                }
            });
            indexLegend = document.createElement("div");
            indexLegend.className = "h1-legend";
            indexLegend.hidden = true;
            appendText(indexLegend, "div", "Indeks banjir H+1 · eksperimen", "h1-legend-label");
            appendText(indexLegend, "div", "", "h1-groups");
            div.appendChild(indexLegend);
            return div;
        };
        legend.addTo(map);
    }

    function initialize(payload) {
        if (payload.outside_mask) {
            var maskPane = map.createPane("study-mask");
            maskPane.style.zIndex = "350";
            maskPane.style.pointerEvents = "none";
            L.geoJSON(payload.outside_mask, {
                pane: "study-mask",
                interactive: false,
                stroke: false,
                fillColor: "#6b7280",
                fillOpacity: 0.56
            }).addTo(map);
        }
        var villages = payload.villages || {};
        var villagesReady = villages.status === "available" && !!villages.geojson;
        addLayer(payload.rivers, "Jaringan sungai", {
            color: "#168aad", weight: 1.4, opacity: 0.85
        }, ["name", "waterway", "width", "@id"], osmAttribution);
        addLayer(payload.boundaries, "Batas kecamatan", {
            color: "#334155", weight: 1.4, fill: !villagesReady, fillColor: "#bfdbfe",
            fillOpacity: 0.22, interactive: !villagesReady
        }, ["district_name", "district_code", "parent_name", "parent_code"], bigAttribution);

        if (villagesReady) {
            villageFeatures = villages.geojson.features;
            villageHistory = payload.village_history;
            var areas = L.geoJSON(villages.geojson, {
                style: {color: "#537691", weight: 0.8, fillColor: "#c8e1ec", fillOpacity: 0.22},
                attribution: bigAttribution,
                onEachFeature: function (feature, item) {
                    villageItems.set(feature.properties.adm4_code, item);
                    item.bindPopup(function () { return villagePopup(feature.properties); }, {
                        maxWidth: 392, maxHeight: 310, autoPanPadding: [12, 18]
                    });
                    item.on("popupopen", function () {
                        item.setPopupContent(villagePopup(feature.properties));
                    });
                }
            }).addTo(map);
            overlays[villageLayerName] = areas;
            fitLayers.push(areas);
            indexLayer = L.geoJSON(null, {
                interactive: false,
                style: function (feature) {
                    return {color: "#076354", weight: 1.2,
                        fillColor: feature.properties.indexColor, fillOpacity: 0.72};
                }
            }).addTo(map);
            overlays["Indeks banjir H+1"] = indexLayer;
            map.on("overlayadd overlayremove", syncIndexLegend);
            map.on("popupopen", function () { mapNode.classList.add("village-popup-open"); });
            map.on("popupclose", function () { mapNode.classList.remove("village-popup-open"); });
        }

        if (Object.keys(overlays).length) {
            L.control.layers(null, overlays, {collapsed: false}).addTo(map);
            initialFitPending = true;
            scheduleSizeRefresh();
        }
        addLegend();
        var districts = payload.boundaries || {};
        report((villages.count || 0) + " kelurahan dan desa · " + (districts.count || 0) + " kecamatan");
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

    window.caistMap = {
        map: map, fitToData: fitToData, scheduleSizeRefresh: scheduleSizeRefresh, openVillage: openVillage
    };

    if (!hasBridge) {
        report("Bridge data peta desktop tidak tersedia.");
        return;
    }
    new QWebChannel(qt.webChannelTransport, function (channel) {
        window.caistBridge = channel.objects.caistBridge;
        window.caistBridge.getMapData(function (serialized) {
            try {
                initialize(JSON.parse(serialized));
                window.caistBridge.villageDataChanged.connect(updateVillageData);
                window.caistBridge.getVillageData(updateVillageData);
            } catch (error) {
                report("Data peta gagal diproses: " + error.message);
            }
        });
    });
})();
