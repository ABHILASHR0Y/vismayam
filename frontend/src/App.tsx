import { useCallback, useEffect, useRef, useState } from 'react';
import { Settings2, Shield } from 'lucide-react';
import {
  addTeaStopToRoute,
  compareRoutes,
  deleteSavedPlace,
  fetchPreferences,
  fetchProviderConfig,
  fetchSavedPlaces,
  reverseGeocodePoint,
  savePlace,
  updatePreferences,
} from './api/client';
import { ApiSetupModal } from './components/ApiSetupModal';
import { MapCanvas } from './components/MapCanvas';
import { NavigationOverlay } from './components/NavigationOverlay';
import { RouteComparisonPanel } from './components/RouteComparisonPanel';
import { SearchSheet } from './components/SearchSheet';
import type {
  CompareRoutesResponse,
  LatLng,
  LocationPoint,
  PlaceCategory,
  ProviderConfig,
  RouteComparisonItem,
  SavedPlaceRecord,
  TeaStopItem,
  UserPreferences,
} from './types';

const DEFAULT_STYLE_URL = 'https://tiles.openfreemap.org/styles/liberty';

function defaultNightLocalValue(): string {
  const d = new Date();
  d.setHours(22, 0, 0, 0);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function App() {
  const [providerConfig, setProviderConfig] = useState<ProviderConfig | null>(null);
  const [configError, setConfigError] = useState<string | null>(null);

  const [origin, setOrigin] = useState<LocationPoint | null>(null);
  const [destination, setDestination] = useState<LocationPoint | null>(null);
  const [mapPickTarget, setMapPickTarget] = useState<'origin' | 'destination' | null>(null);

  const [gpsPosition, setGpsPosition] = useState<LatLng | null>(null);
  const [gpsLoading, setGpsLoading] = useState(false);
  const [gpsError, setGpsError] = useState<string | null>(null);

  const [savedPlaces, setSavedPlaces] = useState<SavedPlaceRecord[]>([]);
  const [preferences, setPreferences] = useState<UserPreferences>({
    max_detour_ratio: 1.35,
    travel_mode: 'walking',
    include_places: true,
    tea_stop_discovery: false,
  });
  const [departureMode, setDepartureMode] = useState<'now' | 'custom'>('now');
  const [departureLocalValue, setDepartureLocalValue] = useState<string>(defaultNightLocalValue);
  const [demoMode, setDemoMode] = useState(false);

  const [comparing, setComparing] = useState(false);
  const [addingStop, setAddingStop] = useState(false);
  const [compareError, setCompareError] = useState<string | null>(null);
  const [comparison, setComparison] = useState<CompareRoutesResponse | null>(null);
  const [selectedRouteId, setSelectedRouteId] = useState<string | null>(null);
  const [focusedTeaStop, setFocusedTeaStop] = useState<TeaStopItem | null>(null);

  const [visiblePlaceCategories, setVisiblePlaceCategories] = useState<Set<PlaceCategory>>(
    () =>
      new Set<PlaceCategory>([
        'shop_restaurant',
        'tea_shop',
        'pharmacy',
        'fuel',
        'hospital',
        'police',
        'cctv',
      ])
  );

  const [navigating, setNavigating] = useState(false);
  const [usingSimulator, setUsingSimulator] = useState(false);
  const [simIndex, setSimIndex] = useState(0);
  const [setupOpen, setSetupOpen] = useState(false);
  const watchIdRef = useRef<number | null>(null);

  const localTimezone =
    Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';

  const refreshProviderConfig = useCallback(() => {
    fetchProviderConfig()
      .then((cfg) => {
        setProviderConfig(cfg);
        setConfigError(null);
      })
      .catch((err) => {
        setConfigError(
          err instanceof Error
            ? `Backend unavailable: ${err.message}`
            : 'Unable to reach SafeRoute backend.'
        );
      });
  }, []);

  useEffect(() => {
    refreshProviderConfig();
    fetchSavedPlaces().then(setSavedPlaces).catch(() => {});
    fetchPreferences().then(setPreferences).catch(() => {});
  }, [refreshProviderConfig]);

  const requestCurrentLocation = useCallback(() => {
    if (!('geolocation' in navigator)) {
      setGpsError(
        'Geolocation is not supported by this browser. Enter an origin manually or tap the map.'
      );
      return;
    }
    setGpsLoading(true);
    setGpsError(null);
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        const coords: LatLng = {
          lat: pos.coords.latitude,
          lng: pos.coords.longitude,
        };
        setGpsPosition(coords);
        try {
          const rev = await reverseGeocodePoint(coords.lat, coords.lng);
          setOrigin({
            label: `Current GPS (${rev.short_name})`,
            displayName: rev.display_name,
            lat: coords.lat,
            lng: coords.lng,
            source: 'Device GPS',
          });
        } catch {
          setOrigin({
            label: `Current GPS (${coords.lat.toFixed(4)}, ${coords.lng.toFixed(4)})`,
            displayName: `${coords.lat.toFixed(5)}, ${coords.lng.toFixed(5)}`,
            lat: coords.lat,
            lng: coords.lng,
            source: 'Device GPS',
          });
        } finally {
          setGpsLoading(false);
        }
      },
      (err) => {
        setGpsLoading(false);
        if (err.code === err.PERMISSION_DENIED) {
          setGpsError(
            'Location permission denied. You can search an origin manually or tap on the map.'
          );
        } else if (err.code === err.TIMEOUT) {
          setGpsError('GPS request timed out. Try again or pick your starting point manually.');
        } else {
          setGpsError('Current GPS location is unavailable. Use manual search or tap the map.');
        }
      },
      { enableHighAccuracy: true, timeout: 9000, maximumAge: 15000 }
    );
  }, []);

  useEffect(() => {
    if (!navigating || usingSimulator) {
      if (watchIdRef.current !== null && 'geolocation' in navigator) {
        navigator.geolocation.clearWatch(watchIdRef.current);
        watchIdRef.current = null;
      }
      return;
    }

    if (!('geolocation' in navigator)) {
      setGpsError('Browser GPS unavailable; enable "Simulate GPS" below to test navigation.');
      return;
    }

    watchIdRef.current = navigator.geolocation.watchPosition(
      (pos) => {
        setGpsError(null);
        setGpsPosition({ lat: pos.coords.latitude, lng: pos.coords.longitude });
      },
      (err) => {
        if (err.code === err.PERMISSION_DENIED) {
          setGpsError(
            'GPS permission denied. Enable "Simulate GPS" below to test navigation & off-route detection.'
          );
        } else {
          setGpsError('Waiting for live GPS signal. You can enable "Simulate GPS" to test movement.');
        }
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 5000 }
    );

    return () => {
      if (watchIdRef.current !== null && 'geolocation' in navigator) {
        navigator.geolocation.clearWatch(watchIdRef.current);
        watchIdRef.current = null;
      }
    };
  }, [navigating, usingSimulator]);

  async function handleMapPick(coords: LatLng) {
    const target = mapPickTarget;
    if (!target) return;
    setMapPickTarget(null);

    let point: LocationPoint = {
      label: `${coords.lat.toFixed(4)}, ${coords.lng.toFixed(4)}`,
      displayName: `${coords.lat.toFixed(5)}, ${coords.lng.toFixed(5)}`,
      lat: coords.lat,
      lng: coords.lng,
      source: 'Map tap',
    };

    try {
      const rev = await reverseGeocodePoint(coords.lat, coords.lng);
      point = {
        label: rev.short_name,
        displayName: rev.display_name,
        lat: coords.lat,
        lng: coords.lng,
        source: rev.source,
      };
    } catch {
      // Keep coordinate label
    }

    if (target === 'origin') {
      setOrigin(point);
    } else {
      setDestination(point);
    }
  }

  async function runCompare(customOrigin?: LocationPoint, waypointStop?: TeaStopItem | null) {
    const activeOrigin = customOrigin ?? origin;
    if (!activeOrigin || !destination) return;
    setComparing(true);
    setCompareError(null);
    try {
      const res = await compareRoutes({
        origin: { lat: activeOrigin.lat, lng: activeOrigin.lng },
        destination: { lat: destination.lat, lng: destination.lng },
        origin_label: activeOrigin.label,
        destination_label: destination.label,
        travel_mode: preferences.travel_mode,
        departure_time: departureMode === 'custom' ? departureLocalValue : null,
        timezone_name: localTimezone,
        max_detour_ratio: preferences.max_detour_ratio,
        include_places: preferences.include_places,
        tea_stop_discovery: preferences.tea_stop_discovery,
        waypoint_stop: waypointStop ?? null,
        demo_mode: demoMode,
      });
      setComparison(res);
      setSelectedRouteId(res.recommended_route_id ?? res.routes[0]?.id ?? null);

      try {
        await savePlace({
          label: destination.label,
          display_name: destination.displayName,
          lat: destination.lat,
          lng: destination.lng,
          kind: 'recent',
        });
        setSavedPlaces(await fetchSavedPlaces());
      } catch {
        // Non-blocking
      }
    } catch (err) {
      setCompareError(
        err instanceof Error ? err.message : 'Unable to compare routes right now.'
      );
    } finally {
      setComparing(false);
    }
  }

  async function handleAddTeaStop(stop: TeaStopItem) {
    if (!origin || !destination) return;
    const routeId = selectedRouteId ?? comparison?.routes[0]?.id ?? 'route-1';
    setAddingStop(true);
    setCompareError(null);
    try {
      const res = await addTeaStopToRoute(routeId, {
        origin: { lat: origin.lat, lng: origin.lng },
        destination: { lat: destination.lat, lng: destination.lng },
        travel_mode: preferences.travel_mode,
        departure_time: departureMode === 'custom' ? departureLocalValue : null,
        timezone_name: localTimezone,
        max_detour_ratio: preferences.max_detour_ratio,
        include_places: preferences.include_places,
        tea_stop: stop,
        demo_mode: demoMode,
      });
      setComparison(res);
      setSelectedRouteId(res.recommended_route_id ?? res.routes[0]?.id ?? null);
    } catch (err) {
      setCompareError(
        err instanceof Error ? err.message : 'Unable to recalculate route through selected tea stop.'
      );
    } finally {
      setAddingStop(false);
    }
  }

  async function handleRemoveTeaStop() {
    setAddingStop(true);
    try {
      await runCompare(undefined, null);
    } finally {
      setAddingStop(false);
    }
  }

  async function handleSaveFavourite(point: LocationPoint) {
    try {
      await savePlace({
        label: point.label,
        display_name: point.displayName,
        lat: point.lat,
        lng: point.lng,
        kind: 'favourite',
      });
      setSavedPlaces(await fetchSavedPlaces());
    } catch {
      // ignore
    }
  }

  async function handleDeleteSavedPlace(id: number) {
    try {
      await deleteSavedPlace(id);
      setSavedPlaces((prev) => prev.filter((p) => p.id !== id));
    } catch {
      // ignore
    }
  }

  async function handleUpdatePreferences(next: UserPreferences) {
    setPreferences(next);
    try {
      await updatePreferences(next);
    } catch {
      // keep local state
    }
  }

  function handleToggleCategory(cat: PlaceCategory) {
    setVisiblePlaceCategories((prev) => {
      const next = new Set(prev);
      if (next.has(cat)) next.delete(cat);
      else next.add(cat);
      return next;
    });
  }

  const activeNavRoute: RouteComparisonItem | null =
    navigating && comparison
      ? comparison.routes.find((r) => r.id === selectedRouteId) ?? comparison.routes[0] ?? null
      : null;

  function handleStartNavigation(route: RouteComparisonItem) {
    setSelectedRouteId(route.id);
    setNavigating(true);
    setSimIndex(0);
    if (!gpsPosition && route.geometry.length > 0) {
      setGpsPosition({ lat: route.geometry[0][1], lng: route.geometry[0][0] });
    }
  }

  function handleToggleSimulator(enabled: boolean) {
    setUsingSimulator(enabled);
    if (enabled && activeNavRoute && activeNavRoute.geometry.length > 0) {
      const idx = Math.min(simIndex, activeNavRoute.geometry.length - 1);
      const pt = activeNavRoute.geometry[idx];
      setGpsPosition({ lat: pt[1], lng: pt[0] });
    }
  }

  function handleStepSimulator(delta: number) {
    if (!activeNavRoute || activeNavRoute.geometry.length === 0) return;
    const stepStride = Math.max(1, Math.floor(activeNavRoute.geometry.length / 10));
    const nextIdx = Math.max(
      0,
      Math.min(activeNavRoute.geometry.length - 1, simIndex + delta * stepStride)
    );
    setSimIndex(nextIdx);
    const pt = activeNavRoute.geometry[nextIdx];
    setGpsPosition({ lat: pt[1], lng: pt[0] });
  }

  function handleSimulateOffRoute() {
    if (!activeNavRoute || activeNavRoute.geometry.length === 0) return;
    const pt = activeNavRoute.geometry[Math.min(simIndex, activeNavRoute.geometry.length - 1)];
    setGpsPosition({ lat: pt[1] + 0.0013, lng: pt[0] + 0.0005 });
  }

  async function handleRecalculateFromPosition(pos: LatLng) {
    const newOrigin: LocationPoint = {
      label: `Current Pos (${pos.lat.toFixed(4)}, ${pos.lng.toFixed(4)})`,
      displayName: `${pos.lat.toFixed(5)}, ${pos.lng.toFixed(5)}`,
      lat: pos.lat,
      lng: pos.lng,
      source: 'Recalculated GPS',
    };
    setOrigin(newOrigin);
    setSimIndex(0);
    await runCompare(newOrigin, comparison?.active_tea_stop ?? null);
  }

  return (
    <div className="app-shell">
      <aside className="sidebar-panel" aria-label="SafeRoute Controls">
        <header className="brand-header">
          <div className="brand-mark">
            <Shield size={18} strokeWidth={2.4} />
          </div>
          <div>
            <h1 className="brand-name">SafeRoute</h1>
            <span className="brand-tag">Night Score navigation</span>
          </div>
          <div className="header-right">
            {providerConfig && (
              <span className="provider-pill" title="Active routing & tile providers">
                {providerConfig.routing_provider.toUpperCase()} · {providerConfig.tile_provider}
              </span>
            )}
            <button
              type="button"
              className="chip-btn"
              onClick={() => setSetupOpen(true)}
              title="Open API Setup & Provider Health"
            >
              <Settings2 size={13} /> API Setup
            </button>
          </div>
        </header>

        {configError && (
          <div className="notice-banner notice-error" role="alert">
            {configError}
          </div>
        )}

        {compareError && (
          <div className="notice-banner notice-error" role="alert">
            {compareError}
          </div>
        )}

        <div className="panel-scroll">
          {navigating && activeNavRoute ? (
            <NavigationOverlay
              route={activeNavRoute}
              gpsPosition={gpsPosition}
              gpsError={gpsError}
              usingSimulator={usingSimulator}
              onToggleSimulator={handleToggleSimulator}
              simIndex={simIndex}
              onStepSimulator={handleStepSimulator}
              onSimulateOffRoute={handleSimulateOffRoute}
              onRecalculateFromPosition={handleRecalculateFromPosition}
              recalculating={comparing}
              onStopNavigation={() => {
                setNavigating(false);
                setUsingSimulator(false);
              }}
            />
          ) : comparison ? (
            <RouteComparisonPanel
              data={comparison}
              selectedRouteId={selectedRouteId}
              onSelectRoute={(rid) => setSelectedRouteId(rid)}
              visiblePlaceCategories={visiblePlaceCategories}
              onTogglePlaceCategory={handleToggleCategory}
              onStartNavigation={handleStartNavigation}
              onBackToSearch={() => {
                setComparison(null);
                setSelectedRouteId(null);
                setFocusedTeaStop(null);
              }}
              onAddTeaStop={(stop) => void handleAddTeaStop(stop)}
              onRemoveTeaStop={() => void handleRemoveTeaStop()}
              onFocusTeaStop={(stop) => setFocusedTeaStop(stop)}
              addingStop={addingStop}
              groqConfigured={Boolean(providerConfig?.groq_configured)}
            />
          ) : (
            <SearchSheet
              origin={origin}
              destination={destination}
              onSetOrigin={setOrigin}
              onSetDestination={setDestination}
              onRequestCurrentLocation={requestCurrentLocation}
              gpsLoading={gpsLoading}
              gpsError={gpsError}
              mapPickTarget={mapPickTarget}
              onToggleMapPick={setMapPickTarget}
              savedPlaces={savedPlaces}
              onSaveFavourite={handleSaveFavourite}
              onDeleteSavedPlace={handleDeleteSavedPlace}
              preferences={preferences}
              onUpdatePreferences={handleUpdatePreferences}
              departureMode={departureMode}
              departureLocalValue={departureLocalValue}
              onChangeDepartureMode={setDepartureMode}
              onChangeDepartureLocalValue={setDepartureLocalValue}
              demoMode={demoMode}
              onToggleDemoMode={setDemoMode}
              onCompareRoutes={() => void runCompare()}
              comparing={comparing}
            />
          )}
        </div>
      </aside>

      <main className="map-stage">
        <MapCanvas
          styleUrl={providerConfig?.map_style_url ?? DEFAULT_STYLE_URL}
          origin={origin}
          destination={destination}
          gpsPosition={gpsPosition}
          routes={comparison?.routes ?? []}
          selectedRouteId={selectedRouteId}
          onSelectRoute={(rid) => setSelectedRouteId(rid)}
          mapPickTarget={mapPickTarget}
          onMapPick={handleMapPick}
          visiblePlaceCategories={visiblePlaceCategories}
          teaDiscoveryEnabled={preferences.tea_stop_discovery}
          activeTeaStop={comparison?.active_tea_stop ?? null}
          focusedTeaStop={focusedTeaStop}
          onAddTeaStop={(stop) => void handleAddTeaStop(stop)}
          navigating={navigating}
        />
      </main>

      <ApiSetupModal
        open={setupOpen}
        onClose={() => setSetupOpen(false)}
        onConfigUpdated={refreshProviderConfig}
      />
    </div>
  );
}

export default App;
