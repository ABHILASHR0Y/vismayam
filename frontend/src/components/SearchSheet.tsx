import React, { useState } from 'react';
import {
  ArrowUpDown,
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
import { searchLocations } from '../api/client';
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
    try {
      const results = await searchLocations(q, 5);
      setSearchResults(results);
      if (results.length === 0) {
        setSearchError(`No locations found for "${q}". Try adding a city or landmark.`);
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
          Evaluates distributed open businesses at your expected passage time, mode-specific paths, and facility gaps.
        </p>
      </div>

      {/* Travel Mode Selector: Walking vs Driving */}
      <div className="mode-switcher" role="group" aria-label="Travel mode">
        <button
          type="button"
          className={`mode-pill ${preferences.travel_mode === 'walking' ? 'mode-pill-active' : ''}`}
          onClick={() => handleSetMode('walking')}
        >
          <Footprints size={16} />
          <span>Walking</span>
        </button>
        <button
          type="button"
          className={`mode-pill ${preferences.travel_mode === 'driving' ? 'mode-pill-active' : ''}`}
          onClick={() => handleSetMode('driving')}
        >
          <Car size={16} />
          <span>Driving</span>
        </button>
      </div>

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
            placeholder="Search starting address or landmark…"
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
            placeholder="Search destination & press Enter…"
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
      {searchResults.length > 0 && (
        <div className="results-card" role="listbox" aria-label="Search results">
          <div className="results-header">
            <span>
              Select {activeSearchField === 'origin' ? 'starting point' : 'destination'}
            </span>
            <button
              type="button"
              className="text-btn"
              onClick={() => setSearchResults([])}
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
                <div className="result-title">{res.short_name}</div>
                <div className="result-sub">{res.display_name}</div>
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
            {preferences.travel_mode === 'walking' ? 'Walking profile' : 'Driving profile'}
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
              <span>Fetch nearby places, fuel, pharmacies &amp; public CCTV (Overpass)</span>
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
          : `Compare ${preferences.travel_mode === 'walking' ? 'Walking' : 'Driving'} Routes`}
      </button>

      {/* Quick Test Route Sample */}
      {!origin && !destination && (
        <div className="quick-try">
          <Sparkles size={14} />
          <span>Want a quick live test?</span>
          <button
            type="button"
            className="text-btn"
            onClick={() => {
              onSetOrigin({
                label: 'Ernakulam South',
                displayName: 'Ernakulam Junction, Kochi, Kerala',
                lat: 9.9685,
                lng: 76.2903,
              });
              onSetDestination({
                label: 'Marine Drive Kochi',
                displayName: 'Marine Drive, Ernakulam, Kochi',
                lat: 9.9816,
                lng: 76.2756,
              });
            }}
          >
            Load Kochi sample trip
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
