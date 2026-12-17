import React, { useEffect, useRef, useState } from 'react';
import maplibregl from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import { Crosshair, Layers, Maximize2, Minus, Plus } from 'lucide-react';
import type {
  LatLng,
  LocationPoint,
  PlaceCategory,
  PlaceItem,
  RouteComparisonItem,
  TeaStopItem,
} from '../types';

interface MapCanvasProps {
  styleUrl: string;
  origin: LocationPoint | null;
  destination: LocationPoint | null;
  gpsPosition: LatLng | null;
  routes: RouteComparisonItem[];
  selectedRouteId: string | null;
  onSelectRoute: (routeId: string) => void;
  mapPickTarget: 'origin' | 'destination' | null;
  onMapPick: (coords: LatLng) => void;
  visiblePlaceCategories: Set<PlaceCategory>;
  teaDiscoveryEnabled: boolean;
  activeTeaStop: TeaStopItem | null;
  focusedTeaStop: TeaStopItem | null;
  onAddTeaStop: (stop: TeaStopItem) => void;
  navigating: boolean;
}

const ROUTE_SOURCE_PREFIX = 'saferoute-src-';
const ROUTE_CASING_PREFIX = 'saferoute-casing-';
const ROUTE_LAYER_PREFIX = 'saferoute-line-';

const CATEGORY_META: Record<
  PlaceCategory,
  { badge: string; color: string; label: string }
> = {
  hospital: { badge: 'H', color: '#DC2626', label: 'Hospital / Clinic' },
  police: { badge: 'P', color: '#1D4ED8', label: 'Police Station' },
  pharmacy: { badge: '+', color: '#059669', label: 'Pharmacy' },
  fuel: { badge: 'G', color: '#7C3AED', label: 'Petrol Pump / Fuel' },
  tea_shop: { badge: '🫖', color: '#B45309', label: 'Tea Shop / Café' },
  shop_restaurant: { badge: 'S', color: '#D97706', label: 'Shop / Restaurant' },
  public_facility: { badge: 'F', color: '#6B7280', label: 'Public Facility' },
  cctv: { badge: 'C', color: '#0F766E', label: 'Publicly Mapped Camera' },
};

function escapeHtml(text: string): string {
  return text
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

export const MapCanvas: React.FC<MapCanvasProps> = ({
  styleUrl,
  origin,
  destination,
  gpsPosition,
  routes,
  selectedRouteId,
  onSelectRoute,
  mapPickTarget,
  onMapPick,
  visiblePlaceCategories,
  teaDiscoveryEnabled,
  activeTeaStop,
  focusedTeaStop,
  onAddTeaStop,
  navigating,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const [mapReady, setMapReady] = useState(false);
  const [tileError, setTileError] = useState<string | null>(null);
  const [showLegend, setShowLegend] = useState(true);

  const originMarkerRef = useRef<maplibregl.Marker | null>(null);
  const destMarkerRef = useRef<maplibregl.Marker | null>(null);
  const gpsMarkerRef = useRef<maplibregl.Marker | null>(null);
  const placeMarkersRef = useRef<maplibregl.Marker[]>([]);
  const teaMarkersRef = useRef<maplibregl.Marker[]>([]);
  const renderedLayerIdsRef = useRef<string[]>([]);
  const renderedSourceIdsRef = useRef<string[]>([]);

  const mapPickTargetRef = useRef(mapPickTarget);
  mapPickTargetRef.current = mapPickTarget;
  const onMapPickRef = useRef(onMapPick);
  onMapPickRef.current = onMapPick;
  const onSelectRouteRef = useRef(onSelectRoute);
  onSelectRouteRef.current = onSelectRoute;
  const onAddTeaStopRef = useRef(onAddTeaStop);
  onAddTeaStopRef.current = onAddTeaStop;

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const map = new maplibregl.Map({
      container: containerRef.current,
      style: styleUrl,
      center: [76.38, 10.12],
      zoom: 11.6,
      attributionControl: false,
    });

    map.addControl(new maplibregl.AttributionControl({ compact: false }), 'bottom-right');

    map.on('load', () => {
      setMapReady(true);
      setTileError(null);
    });

    map.on('error', (evt) => {
      const msg = evt?.error?.message ?? '';
      if (
        msg.toLowerCase().includes('style') ||
        msg.toLowerCase().includes('tile') ||
        msg.toLowerCase().includes('fetch')
      ) {
        setTileError(
          'Map tiles or style failed to load. Check your network connection or tile provider configuration.'
        );
      }
    });

    map.on('click', (evt) => {
      if (mapPickTargetRef.current) {
        onMapPickRef.current({ lat: evt.lngLat.lat, lng: evt.lngLat.lng });
      }
    });

    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, [styleUrl]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    map.getCanvas().style.cursor = mapPickTarget ? 'crosshair' : '';
  }, [mapPickTarget]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    if (originMarkerRef.current) {
      originMarkerRef.current.remove();
      originMarkerRef.current = null;
    }
    if (origin) {
      const el = document.createElement('div');
      el.className = 'map-pin map-pin-origin';
      el.innerHTML = '<span>A</span>';
      originMarkerRef.current = new maplibregl.Marker({ element: el })
        .setLngLat([origin.lng, origin.lat])
        .setPopup(
          new maplibregl.Popup({ offset: 18 }).setHTML(
            `<strong>Origin</strong><br/>${escapeHtml(origin.label)}`
          )
        )
        .addTo(map);
    }

    if (destMarkerRef.current) {
      destMarkerRef.current.remove();
      destMarkerRef.current = null;
    }
    if (destination) {
      const el = document.createElement('div');
      el.className = 'map-pin map-pin-dest';
      el.innerHTML = '<span>B</span>';
      destMarkerRef.current = new maplibregl.Marker({ element: el })
        .setLngLat([destination.lng, destination.lat])
        .setPopup(
          new maplibregl.Popup({ offset: 18 }).setHTML(
            `<strong>Destination</strong><br/>${escapeHtml(destination.label)}`
          )
        )
        .addTo(map);
    }
  }, [origin, destination]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (gpsMarkerRef.current) {
      gpsMarkerRef.current.remove();
      gpsMarkerRef.current = null;
    }
    if (gpsPosition) {
      const el = document.createElement('div');
      el.className = 'gps-puck';
      gpsMarkerRef.current = new maplibregl.Marker({ element: el })
        .setLngLat([gpsPosition.lng, gpsPosition.lat])
        .addTo(map);
      if (navigating) {
        map.easeTo({ center: [gpsPosition.lng, gpsPosition.lat], duration: 500 });
      }
    }
  }, [gpsPosition, navigating]);

  // Render simultaneous multi-route polylines
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;

    for (const lid of renderedLayerIdsRef.current) {
      if (map.getLayer(lid)) map.removeLayer(lid);
    }
    for (const sid of renderedSourceIdsRef.current) {
      if (map.getSource(sid)) map.removeSource(sid);
    }
    renderedLayerIdsRef.current = [];
    renderedSourceIdsRef.current = [];

    if (routes.length === 0) return;

    const ordered = [...routes].sort((a, b) => {
      if (a.id === selectedRouteId) return 1;
      if (b.id === selectedRouteId) return -1;
      return 0;
    });

    for (const route of ordered) {
      const isSelected = route.id === selectedRouteId;
      const srcId = `${ROUTE_SOURCE_PREFIX}${route.id}`;
      const casingId = `${ROUTE_CASING_PREFIX}${route.id}`;
      const layerId = `${ROUTE_LAYER_PREFIX}${route.id}`;

      const opacity = isSelected
        ? 0.72 + route.data_completeness * 0.26
        : 0.42 + route.data_completeness * 0.25;

      map.addSource(srcId, {
        type: 'geojson',
        data: {
          type: 'Feature',
          properties: { routeId: route.id },
          geometry: {
            type: 'LineString',
            coordinates: route.geometry,
          },
        },
      });
      renderedSourceIdsRef.current.push(srcId);

      map.addLayer({
        id: casingId,
        type: 'line',
        source: srcId,
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: {
          'line-color': isSelected ? '#FFFDF6' : '#F3EAD0',
          'line-width': isSelected ? 11 : 7,
          'line-opacity': isSelected ? 0.95 : 0.7,
        },
      });
      renderedLayerIdsRef.current.push(casingId);

      map.addLayer({
        id: layerId,
        type: 'line',
        source: srcId,
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: {
          'line-color': route.color_hex,
          'line-width': isSelected ? 6.5 : 4.2,
          'line-opacity': Number(opacity.toFixed(2)),
        },
      });
      renderedLayerIdsRef.current.push(layerId);

      map.on('click', layerId, (e) => {
        if (mapPickTargetRef.current) return;
        e.originalEvent.stopPropagation();
        onSelectRouteRef.current(route.id);
      });
      map.on('mouseenter', layerId, () => {
        if (!mapPickTargetRef.current) map.getCanvas().style.cursor = 'pointer';
      });
      map.on('mouseleave', layerId, () => {
        map.getCanvas().style.cursor = mapPickTargetRef.current ? 'crosshair' : '';
      });
    }
  }, [mapReady, routes, selectedRouteId]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady || routes.length === 0 || navigating) return;
    const bounds = new maplibregl.LngLatBounds();
    for (const r of routes) {
      for (const coord of r.geometry) {
        bounds.extend(coord);
      }
    }
    if (!bounds.isEmpty()) {
      map.fitBounds(bounds, {
        padding: { top: 80, bottom: 90, left: 60, right: 60 },
        duration: 650,
      });
    }
  }, [mapReady, routes, navigating]);

  // Nearby place & CCTV markers for selected route
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;

    for (const m of placeMarkersRef.current) {
      m.remove();
    }
    placeMarkersRef.current = [];

    const activeRoute = routes.find((r) => r.id === selectedRouteId);
    if (!activeRoute) return;

    const filtered: PlaceItem[] = activeRoute.nearby_places
      .filter((p) => {
        if (teaDiscoveryEnabled && p.category === 'tea_shop') return false; // shown as tea-cup markers
        return visiblePlaceCategories.has(p.category);
      })
      .slice(0, 50);

    for (const place of filtered) {
      const meta = CATEGORY_META[place.category];
      const el = document.createElement('div');
      el.className = 'poi-marker';
      el.style.backgroundColor = meta.color;
      el.textContent = meta.badge;
      el.title = place.name;

      const passageLabel = place.estimated_passage_time
        ? new Date(place.estimated_passage_time).toLocaleTimeString([], {
            hour: '2-digit',
            minute: '2-digit',
          })
        : '';

      const statusText =
        place.category === 'cctv'
          ? 'Publicly mapped camera location'
          : place.opening_status === 'open'
          ? `Open at passage (${passageLabel})${place.is_24_7 ? ' · 24/7' : ''}`
          : place.opening_status === 'closed'
          ? `Closed at passage (${passageLabel})`
          : 'Hours unknown';

      const popupHtml = `
        <div class="poi-popup">
          <div class="poi-popup-cat">${escapeHtml(meta.label)}</div>
          <div class="poi-popup-name">${escapeHtml(place.name)}</div>
          <div class="poi-popup-meta">${Math.round(place.distance_to_route_m)} m from route · <strong>${escapeHtml(statusText)}</strong></div>
          ${place.opening_hours_raw ? `<div class="poi-popup-hours">Hours: ${escapeHtml(place.opening_hours_raw)}</div>` : ''}
          ${place.cctv_caveat ? `<div class="poi-popup-hours">${escapeHtml(place.cctv_caveat)}</div>` : ''}
          <div class="poi-popup-src">Source: ${escapeHtml(place.source)}</div>
        </div>
      `;

      const marker = new maplibregl.Marker({ element: el })
        .setLngLat([place.lng, place.lat])
        .setPopup(new maplibregl.Popup({ offset: 14 }).setHTML(popupHtml))
        .addTo(map);
      placeMarkersRef.current.push(marker);
    }
  }, [mapReady, routes, selectedRouteId, visiblePlaceCategories, teaDiscoveryEnabled]);

  // Tea-cup markers (🫖 / ☕) when "Want tea on the way?" is enabled
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;

    for (const m of teaMarkersRef.current) {
      m.remove();
    }
    teaMarkersRef.current = [];

    if (!teaDiscoveryEnabled && !activeTeaStop) return;

    const activeRoute = routes.find((r) => r.id === selectedRouteId);
    const stopsToDraw: TeaStopItem[] = activeTeaStop
      ? [activeTeaStop]
      : activeRoute?.tea_stops ?? [];

    for (const stop of stopsToDraw) {
      const isSelectedStop = activeTeaStop?.place_id === stop.place_id;
      const el = document.createElement('div');
      el.className = `tea-marker ${isSelectedStop ? 'tea-marker-active' : ''}`;
      el.textContent = stop.marker || '🫖';
      el.title = `${stop.name} (${Math.round(stop.route_distance_meters)} m away)`;
      el.setAttribute('aria-label', `Tea stop: ${stop.name}`);

      const statusText =
        stop.opening_status === 'open'
          ? `Open at passage${stop.is_24_7 ? ' · 24/7' : ''}`
          : stop.opening_status === 'closed'
          ? 'Closed at passage'
          : 'Hours unknown';

      const popupNode = document.createElement('div');
      popupNode.className = 'poi-popup';
      popupNode.innerHTML = `
        <div class="poi-popup-cat">${stop.marker} ${stop.category === 'tea_shop' ? 'Tea Shop' : 'Café / Refreshment'}</div>
        <div class="poi-popup-name">${escapeHtml(stop.name)}</div>
        <div class="poi-popup-meta">${Math.round(stop.route_distance_meters)} m from route · ~+${stop.detour_minutes} min detour</div>
        <div class="poi-popup-meta"><strong>${escapeHtml(statusText)}</strong> · ${escapeHtml(stop.source)}</div>
      `;

      if (!isSelectedStop) {
        const addBtn = document.createElement('button');
        addBtn.type = 'button';
        addBtn.className = 'popup-add-stop-btn';
        addBtn.textContent = 'Add as stop';
        addBtn.onclick = () => onAddTeaStopRef.current(stop);
        popupNode.appendChild(addBtn);
      }

      const marker = new maplibregl.Marker({ element: el })
        .setLngLat([stop.longitude, stop.latitude])
        .setPopup(new maplibregl.Popup({ offset: 16 }).setDOMContent(popupNode))
        .addTo(map);
      teaMarkersRef.current.push(marker);
    }
  }, [mapReady, routes, selectedRouteId, teaDiscoveryEnabled, activeTeaStop]);

  // Fly to focused tea stop when user clicks "View on map"
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !focusedTeaStop) return;
    map.flyTo({
      center: [focusedTeaStop.longitude, focusedTeaStop.latitude],
      zoom: 15.2,
      duration: 500,
    });
  }, [focusedTeaStop]);

  function handleFitAll() {
    const map = mapRef.current;
    if (!map) return;
    const bounds = new maplibregl.LngLatBounds();
    for (const r of routes) {
      for (const c of r.geometry) bounds.extend(c);
    }
    if (origin) bounds.extend([origin.lng, origin.lat]);
    if (destination) bounds.extend([destination.lng, destination.lat]);
    if (!bounds.isEmpty()) {
      map.fitBounds(bounds, { padding: 70, duration: 500 });
    }
  }

  function handleCenterGps() {
    const map = mapRef.current;
    if (!map) return;
    if (gpsPosition) {
      map.flyTo({ center: [gpsPosition.lng, gpsPosition.lat], zoom: 15, duration: 500 });
    } else if (origin) {
      map.flyTo({ center: [origin.lng, origin.lat], zoom: 14, duration: 500 });
    }
  }

  return (
    <div className="map-wrapper">
      <div ref={containerRef} className="map-container" aria-label="Interactive SafeRoute map" />

      {mapPickTarget && (
        <div className="map-pick-banner">
          Tap anywhere on the map to place your{' '}
          <strong>{mapPickTarget === 'origin' ? 'starting point (A)' : 'destination (B)'}</strong>
        </div>
      )}

      {tileError && (
        <div className="map-error-banner" role="alert">
          {tileError}
        </div>
      )}

      <div className="map-controls">
        <button
          type="button"
          className="map-ctrl-btn"
          onClick={() => mapRef.current?.zoomIn()}
          title="Zoom in"
          aria-label="Zoom in"
        >
          <Plus size={18} />
        </button>
        <button
          type="button"
          className="map-ctrl-btn"
          onClick={() => mapRef.current?.zoomOut()}
          title="Zoom out"
          aria-label="Zoom out"
        >
          <Minus size={18} />
        </button>
        <button
          type="button"
          className="map-ctrl-btn"
          onClick={handleFitAll}
          title="Fit routes"
          aria-label="Fit routes"
        >
          <Maximize2 size={16} />
        </button>
        <button
          type="button"
          className="map-ctrl-btn"
          onClick={handleCenterGps}
          title="Center on current location"
          aria-label="Center on location"
        >
          <Crosshair size={17} />
        </button>
        <button
          type="button"
          className={`map-ctrl-btn ${showLegend ? 'map-ctrl-btn-active' : ''}`}
          onClick={() => setShowLegend((s) => !s)}
          title="Toggle route legend"
          aria-label="Toggle route legend"
        >
          <Layers size={17} />
        </button>
      </div>

      {showLegend && (
        <div className="map-legend">
          <div className="legend-title">Route &amp; Night Score Legend</div>
          <div className="legend-row">
            <span className="legend-swatch" style={{ background: '#2563EB' }} />
            <span>Conventional / fastest route (also scored)</span>
          </div>
          <div className="legend-row">
            <span className="legend-swatch" style={{ background: '#2E9E6B' }} />
            <span>Safety-preferred (highest Night Score)</span>
          </div>
          <div className="legend-row">
            <span className="legend-swatch" style={{ background: '#F59E0B' }} />
            <span>Alternative route</span>
          </div>
          {teaDiscoveryEnabled && (
            <div className="legend-row">
              <span>🫖</span>
              <span>Discovered tea shop / café (hours checked if mapped)</span>
            </div>
          )}
          <div className="legend-note">
            Line intensity reflects evidence completeness, not a safety guarantee.
          </div>
        </div>
      )}
    </div>
  );
};
