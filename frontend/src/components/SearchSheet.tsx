import React, { useState } from 'react';
import {
  ArrowUpDown,
  Bike,
  Bookmark,
  Car,
  Clock,
  Crosshair,
  Footprints,
  Heart,
  MapPin,
  Navigation,
  Search,
  SlidersHorizontal,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { searchPlacesStructured } from '../api/client';
import type {
  GeocodeResult,
  LocationPoint,
  SavedPlaceRecord,
  TravelMode,
  UserPreferences,
} from '../types';

interface SearchSheetProps {
  origin: LocationPoint | null;
  destination: LocationPoint | null;
  onSetOrigin: (point: LocationPoint | null) => void;
  onSetDestination: (point: LocationPoint | null) => void;
  onRequestCurrentLocation: () => void;
  gpsLoading: boolean;
  gpsError: string | null;
  mapPickTarget: 'origin' | 'destination' | null;
  onToggleMapPick: (target: 'origin' | 'destination' | null) => void;
  savedPlaces: SavedPlaceRecord[];
  onSaveFavourite: (point: LocationPoint) => void;
  onDeleteSavedPlace: (id: number) => void;
  preferences: UserPreferences;
  onUpdatePreferences: (prefs: UserPreferences) => void;
  departureMode: 'now' | 'custom';
  departureLocalValue: string;
  onChangeDepartureMode: (mode: 'now' | 'custom') => void;
  onChangeDepartureLocalValue: (val: string) => void;
  demoMode: boolean;
  onToggleDemoMode: (enabled: boolean) => void;
  onCompareRoutes: () => void;
  comparing: boolean;
}

export const SearchSheet: React.FC<SearchSheetProps> = ({
  origin,
  destination,
  onSetOrigin,
  onSetDestination,
  onRequestCurrentLocation,
  gpsLoading,
  gpsError,
  mapPickTarget,
  onToggleMapPick,
  savedPlaces,
  onSaveFavourite,
  onDeleteSavedPlace,
  preferences,
  onUpdatePreferences,
  departureMode,
  departureLocalValue,
  onChangeDepartureMode,
  onChangeDepartureLocalValue,
  demoMode,
  onToggleDemoMode,
  onCompareRoutes,
  comparing,
}) => {
  const [originQuery, setOriginQuery] = useState(origin?.label ?? '');
  const [destQuery, setDestQuery] = useState(destination?.label ?? '');
  const [activeSearchField, setActiveSearchField] = useState<'origin' | 'destination' | null>(null);
  const [searchResults, setSearchResults] = useState<GeocodeResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [searchNotice, setSearchNotice] = useState<string | null>(null);
  const [showPrefs, setShowPrefs] = useState(false);

  React.useEffect(() => {
    setOriginQuery(origin?.label ?? '');
  }, [origin]);

  React.useEffect(() => {
    setDestQuery(destination?.label ?? '');
  }, [destination]);

  async function handleSearchSubmit(field: 'origin' | 'destination', e?: React.FormEvent) {
    if (e) e.preventDefault();
    const q = (field === 'origin' ? originQuery : destQuery).trim();
    if (q.length < 2) {
      setSearchError('Enter at least 2 characters and press Search.');
      return;
    }
    setActiveSearchField(field);
    setSearching(true);
    setSearchError(null);
    setSearchNotice(null);
    try {
      const bias = origin ? { lat: origin.lat, lng: origin.lng } : null;
      const res = await searchPlacesStructured(q, bias, 5);
      setSearchResults(res.results);
      if (!res.exact_match_found || res.results.length === 0) {
        setSearchError(
          res.notice ?? `Could not find a matching place for "${q}".`
        );
      } else if (res.notice) {
        setSearchNotice(res.notice);
      }
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : 'Location search failed.');
      setSearchResults([]);
    } finally {
      setSearching(false);
    }
  }

  function handleSelectResult(res: GeocodeResult) {
    const point: LocationPoint = {
      label: res.short_name,
      displayName: res.display_name,
      lat: res.lat,
      lng: res.lng,
      source: res.source,
    };
    if (activeSearchField === 'origin') {
      onSetOrigin(point);
    } else {
      onSetDestination(point);
    }
    setSearchResults([]);
    setSearchNotice(null);
    setActiveSearchField(null);
  }

  function handleSwap() {
    const prevOrigin = origin;
    const prevDest = destination;
    onSetOrigin(prevDest);
    onSetDestination(prevOrigin);
  }

  function handleSelectSaved(item: SavedPlaceRecord, target: 'origin' | 'destination') {
    const point: LocationPoint = {
      label: item.label,
      displayName: item.display_name,
      lat: item.lat,
      lng: item.lng,
      source: 'Saved place',
    };
    if (target === 'origin') {
      onSetOrigin(point);
    } else {
      onSetDestination(point);
    }
  }

  function handleSetMode(mode: TravelMode) {
    onUpdatePreferences({ ...preferences, travel_mode: mode });
  }

  const favourites = savedPlaces.filter((p) => p.kind === 'favourite');
  const recents = savedPlaces.filter((p) => p.kind === 'recent');
  const canCompare = Boolean(origin && destination) && !comparing;

  return (
    <div className="panel-section">
      <div className="hero-banner dotted-surface">
        <div className="hero-badge">SafeRoute · Night Score</div>
        <h2 className="hero-title">Compare routes by real-world support</h2>
        <p className="hero-subtitle">
          Evaluates Car, Bike (Motorbike) &amp; Walking routes with distributed facilities and passage-time hours.
        </p>
      </div>

      {/* 3-Mode Selector: Car, Bike (Motorbike), Walking */}
      <div className="mode-switcher-3" role="group" aria-label="Travel mode">
        <button
          type="button"
          className={`mode-pill ${preferences.travel_mode === 'car' ? 'mode-pill-active' : ''}`}
          onClick={() => handleSetMode('car')}
        >
          <Car size={15} />
          <span>Car</span>
        </button>
        <button
          type="button"
          className={`mode-pill ${preferences.travel_mode === 'motorbike' ? 'mode-pill-active' : ''}`}
          onClick={() => handleSetMode('motorbike')}
          title="Motorbike / motorcycle routing"
        >
          <Bike size={15} />
          <span>Bike</span>
        </button>
        <button
          type="button"
          className={`mode-pill ${preferences.travel_mode === 'walking' ? 'mode-pill-active' : ''}`}
          onClick={() => handleSetMode('walking')}
        >
          <Footprints size={15} />
          <span>Walking</span>
        </button>
      </div>

      {/* Want tea on the way? Toggle */}
      <label className="tea-toggle-card">
        <div className="tea-toggle-text">
          <strong>🫖 Want tea on the way?</strong>
          <span>Show tea shops and cafés near your route</span>
        </div>
        <input
          type="checkbox"
          checked={preferences.tea_stop_discovery}
          onChange={(e) =>
            onUpdatePreferences({ ...preferences, tea_stop_discovery: e.target.checked })
          }
          aria-label="Want tea on the way?"
        />
      </label>

      {/* Departure Time Selector */}
      <div className="departure-bar">
        <div className="departure-top">
          <span className="field-label">
            <Clock size={14} /> Departure time
          </span>
          <div className="pill-options">
            <button
              type="button"
              className={`option-pill ${departureMode === 'now' ? 'option-pill-active' : ''}`}
              onClick={() => onChangeDepartureMode('now')}
            >
              Leave now
            </button>
            <button
              type="button"
              className={`option-pill ${departureMode === 'custom' ? 'option-pill-active' : ''}`}
              onClick={() => onChangeDepartureMode('custom')}
            >
              Plan time
            </button>
          </div>
        </div>
        {departureMode === 'custom' && (
          <input
            type="datetime-local"
            className="datetime-input"
            value={departureLocalValue}
            onChange={(e) => onChangeDepartureLocalValue(e.target.value)}
            aria-label="Planned departure time"
          />
        )}
      </div>

      {/* Origin Search */}
      <form className="search-box" onSubmit={(e) => handleSearchSubmit('origin', e)}>
        <div className="field-label-row">
          <span className="field-label">
            <span className="dot-indicator dot-origin" /> Starting point
          </span>
          <div className="inline-actions">
            <button
              type="button"
              className="chip-btn"
              onClick={onRequestCurrentLocation}
              disabled={gpsLoading}
              title="Use current device GPS"
            >
              <Crosshair size={13} />
              {gpsLoading ? 'Locating…' : 'Use GPS'}
            </button>
            <button
              type="button"
              className={`chip-btn ${mapPickTarget === 'origin' ? 'chip-btn-active' : ''}`}
              onClick={() => onToggleMapPick(mapPickTarget === 'origin' ? null : 'origin')}
              title="Click directly on map to set starting point"
            >
              <MapPin size={13} />
              {mapPickTarget === 'origin' ? 'Tap map…' : 'Pick on map'}
            </button>
          </div>
        </div>
        <div className="input-pill-row">
          <input
            type="text"
            className="pill-input"
            placeholder="Search locality, landmark, or address…"
            value={originQuery}
            onChange={(e) => setOriginQuery(e.target.value)}
            aria-label="Origin search"
          />
          <button type="submit" className="icon-pill-btn" disabled={searching} aria-label="Search origin">
            <Search size={16} />
          </button>
        </div>
      </form>

      {gpsError && (
        <div className="notice-banner notice-warning" role="status">
          {gpsError}
        </div>
      )}

      <div className="swap-row">
        <button
          type="button"
          className="swap-btn"
          onClick={handleSwap}
          disabled={!origin && !destination}
          title="Swap origin and destination"
        >
          <ArrowUpDown size={14} /> Swap
        </button>
      </div>

      {/* Destination Search */}
      <form className="search-box" onSubmit={(e) => handleSearchSubmit('destination', e)}>
        <div className="field-label-row">
          <span className="field-label">
            <span className="dot-indicator dot-dest" /> Destination
          </span>
          <div className="inline-actions">
            {destination && (
              <button
                type="button"
                className="chip-btn"
                onClick={() => onSaveFavourite(destination)}
                title="Save destination to favourites"
              >
                <Heart size={13} /> Save
              </button>
            )}
            <button
              type="button"
              className={`chip-btn ${mapPickTarget === 'destination' ? 'chip-btn-active' : ''}`}
              onClick={() =>
                onToggleMapPick(mapPickTarget === 'destination' ? null : 'destination')
              }
              title="Click directly on map to set destination"
            >
              <MapPin size={13} />
              {mapPickTarget === 'destination' ? 'Tap map…' : 'Pick on map'}
            </button>
          </div>
        </div>
        <div className="input-pill-row">
          <input
            type="text"
            className="pill-input"
            placeholder="e.g. Kalady, Angamaly, landmark, or POI…"
            value={destQuery}
            onChange={(e) => setDestQuery(e.target.value)}
            aria-label="Destination search"
          />
          <button
            type="submit"
            className="icon-pill-btn"
            disabled={searching}
            aria-label="Search destination"
          >
            <Search size={16} />
          </button>
        </div>
      </form>

      {/* Search Results Dropdown */}
      {searchError && <div className="notice-banner notice-error">{searchError}</div>}
      {searchNotice && !searchError && (
        <div className="notice-banner notice-warning">{searchNotice}</div>
      )}
      {searchResults.length > 0 && (
        <div className="results-card" role="listbox" aria-label="Search results">
          <div className="results-header">
            <span>
              Select {activeSearchField === 'origin' ? 'starting point' : 'destination'}
            </span>
            <button
              type="button"
              className="text-btn"
              onClick={() => {
                setSearchResults([]);
                setSearchNotice(null);
              }}
            >
              Close
            </button>
          </div>
          {searchResults.map((res, idx) => (
            <button
              key={`${res.lat}-${res.lng}-${idx}`}
              type="button"
              className="result-item"
              onClick={() => handleSelectResult(res)}
            >
              <MapPin size={16} className="result-icon" />
              <div className="result-text">
                <div className="result-title">
                  {res.short_name}{' '}
                  <span className="conf-mini">{res.match_confidence}</span>
                </div>
                <div className="result-sub">{res.display_name}</div>
                <div className="result-sub">
                  {res.place_type} · {res.source}
                </div>
              </div>
            </button>
          ))}
        </div>
      )}

      {/* Travel Preferences Toggle */}
      <div className="prefs-wrap">
        <button
          type="button"
          className="prefs-toggle"
          onClick={() => setShowPrefs((s) => !s)}
        >
          <span className="prefs-toggle-left">
            <SlidersHorizontal size={15} />
            Scoring &amp; detour settings
          </span>
          <span className="prefs-summary">
            Max +{Math.round((preferences.max_detour_ratio - 1) * 100)}% detour ·{' '}
            {preferences.travel_mode === 'motorbike'
              ? 'Motorbike profile'
              : preferences.travel_mode === 'car'
              ? 'Car profile'
              : 'Walking profile'}
          </span>
        </button>

        {showPrefs && (
          <div className="prefs-card">
            <div className="pref-group">
              <label className="pref-label">Detour tolerance</label>
              <div className="pill-options">
                {[
                  { label: '+15% max', ratio: 1.15 },
                  { label: '+35% max', ratio: 1.35 },
                  { label: '+50% max', ratio: 1.5 },
                ].map((opt) => (
                  <button
                    key={opt.ratio}
                    type="button"
                    className={`option-pill ${
                      Math.abs(preferences.max_detour_ratio - opt.ratio) < 0.02
                        ? 'option-pill-active'
                        : ''
                    }`}
                    onClick={() =>
                      onUpdatePreferences({ ...preferences, max_detour_ratio: opt.ratio })
                    }
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            <label className="toggle-row">
              <span>Fetch nearby places, tea shops, fuel &amp; public CCTV (Overpass)</span>
              <input
                type="checkbox"
                checked={preferences.include_places}
                onChange={(e) =>
                  onUpdatePreferences({ ...preferences, include_places: e.target.checked })
                }
              />
            </label>

            <label className="toggle-row">
              <span>
                Simulated Demo Mode <small>(offline UI preview only)</small>
              </span>
              <input
                type="checkbox"
                checked={demoMode}
                onChange={(e) => onToggleDemoMode(e.target.checked)}
              />
            </label>
          </div>
        )}
      </div>

      {/* Primary Action */}
      <button
        type="button"
        className="primary-cta"
        disabled={!canCompare}
        onClick={onCompareRoutes}
      >
        <Navigation size={17} />
        {comparing
          ? `Computing ${preferences.travel_mode} Night Scores…`
          : `Compare ${
              preferences.travel_mode === 'motorbike'
                ? 'Bike (Motorbike)'
                : preferences.travel_mode === 'car'
                ? 'Car'
                : 'Walking'
            } Routes`}
      </button>

      {/* Quick Test Route Sample (Angamaly -> Kalady) */}
      {!origin && !destination && (
        <div className="quick-try">
          <Sparkles size={14} />
          <span>Want a quick live test?</span>
          <button
            type="button"
            className="text-btn"
            onClick={() => {
              onSetOrigin({
                label: 'Angamaly',
                displayName: 'Angamaly, Ernakulam, Kerala',
                lat: 10.191,
                lng: 76.3874,
              });
              onSetDestination({
                label: 'Kalady',
                displayName: 'Kalady, Ernakulam, Kerala',
                lat: 10.1687,
                lng: 76.4429,
              });
            }}
          >
            Load Angamaly → Kalady trip
          </button>
        </div>
      )}

      {/* Favourites & Recents */}
      {(favourites.length > 0 || recents.length > 0) && (
        <div className="saved-section">
          {favourites.length > 0 && (
            <div className="saved-group">
              <div className="saved-heading">
                <Bookmark size={13} /> Favourites
              </div>
              <div className="saved-list">
                {favourites.map((item) => (
                  <div key={item.id} className="saved-pill">
                    <button
                      type="button"
                      className="saved-pill-main"
                      onClick={() => handleSelectSaved(item, 'destination')}
                      title={`Set destination: ${item.display_name}`}
                    >
                      {item.label}
                    </button>
                    <button
                      type="button"
                      className="saved-pill-del"
                      onClick={() => onDeleteSavedPlace(item.id)}
                      aria-label={`Remove ${item.label}`}
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {recents.length > 0 && (
            <div className="saved-group">
              <div className="saved-heading">
                <Clock size={13} /> Recent destinations
              </div>
              <div className="saved-list">
                {recents.slice(0, 5).map((item) => (
                  <div key={item.id} className="saved-pill">
                    <button
                      type="button"
                      className="saved-pill-main"
                      onClick={() => handleSelectSaved(item, 'destination')}
                      title={`Set destination: ${item.display_name}`}
                    >
                      {item.label}
                    </button>
                    <button
                      type="button"
                      className="saved-pill-del"
                      onClick={() => onDeleteSavedPlace(item.id)}
                      aria-label={`Remove ${item.label}`}
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
