import React, { useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  Bike,
  Camera,
  Car,
  CheckCircle2,
  ChevronRight,
  Clock,
  Coffee,
  Compass,
  Footprints,
  Fuel,
  HelpCircle,
  Hospital,
  Info,
  MapPin,
  Navigation,
  Pill,
  Shield,
  ShieldCheck,
  Sparkles,
  Store,
  XCircle,
} from 'lucide-react';
import { explainRouteWithAi } from '../api/client';
import type {
  CompareRoutesResponse,
  PlaceCategory,
  RouteComparisonItem,
  TeaStopItem,
  TravelMode,
} from '../types';
import { formatDistance, formatDuration } from '../utils/navigation';

interface RouteComparisonPanelProps {
  data: CompareRoutesResponse;
  selectedRouteId: string | null;
  onSelectRoute: (routeId: string) => void;
  visiblePlaceCategories: Set<PlaceCategory>;
  onTogglePlaceCategory: (cat: PlaceCategory) => void;
  onStartNavigation: (route: RouteComparisonItem) => void;
  onBackToSearch: () => void;
  onAddTeaStop: (stop: TeaStopItem) => void;
  onRemoveTeaStop: () => void;
  onFocusTeaStop: (stop: TeaStopItem) => void;
  addingStop?: boolean;
  groqConfigured?: boolean;
}

const CATEGORY_INFO: {
  id: PlaceCategory;
  label: string;
  icon: React.ReactNode;
}[] = [
  { id: 'shop_restaurant', label: 'Shops', icon: <Store size={13} /> },
  { id: 'tea_shop', label: 'Tea/Cafés', icon: <Coffee size={13} /> },
  { id: 'pharmacy', label: 'Pharmacies', icon: <Pill size={13} /> },
  { id: 'fuel', label: 'Petrol Pumps', icon: <Fuel size={13} /> },
  { id: 'hospital', label: 'Hospitals', icon: <Hospital size={13} /> },
  { id: 'police', label: 'Police', icon: <Shield size={13} /> },
  { id: 'cctv', label: 'Public CCTV', icon: <Camera size={13} /> },
];

function formatLocalTime(iso: string): string {
  try {
    return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch {
    return '';
  }
}

function ModeIcon({ mode }: { mode: TravelMode }) {
  if (mode === 'car') return <Car size={12} />;
  if (mode === 'motorbike') return <Bike size={12} />;
  return <Footprints size={12} />;
}

export const RouteComparisonPanel: React.FC<RouteComparisonPanelProps> = ({
  data,
  selectedRouteId,
  onSelectRoute,
  visiblePlaceCategories,
  onTogglePlaceCategory,
  onStartNavigation,
  onBackToSearch,
  onAddTeaStop,
  onRemoveTeaStop,
  onFocusTeaStop,
  addingStop = false,
  groqConfigured = false,
}) => {
  const [activeTab, setActiveTab] = useState<'factors' | 'tea' | 'places' | 'steps'>('factors');
  const [aiQuestion, setAiQuestion] = useState('');
  const [aiLoading, setAiLoading] = useState(false);
  const [aiAnswer, setAiAnswer] = useState<{
    text: string;
    usedAi: boolean;
    model: string | null;
    notice?: string | null;
  } | null>(null);

  const selectedRoute =
    data.routes.find((r) => r.id === selectedRouteId) ?? data.routes[0] ?? null;

  async function handleAskGroq(e?: React.FormEvent) {
    if (e) e.preventDefault();
    if (!selectedRoute) return;
    setAiLoading(true);
    try {
      const res = await explainRouteWithAi({
        route: selectedRoute,
        recommendation_explanation: data.recommendation_explanation,
        question: aiQuestion.trim() || undefined,
      });
      setAiAnswer({
        text: res.explanation,
        usedAi: res.used_ai,
        model: res.model_used,
        notice: res.notice,
      });
    } catch {
      setAiAnswer({
        text: data.recommendation_explanation,
        usedAi: false,
        model: null,
        notice: 'Groq helper unavailable; showing deterministic explanation.',
      });
    } finally {
      setAiLoading(false);
    }
  }

  return (
    <div className="panel-section">
      <div className="comparison-topbar">
        <button type="button" className="back-pill-btn" onClick={onBackToSearch}>
          <ArrowLeft size={15} /> Edit trip
        </button>
        <div className="context-pills">
          <span className="route-count-pill">
            <ModeIcon mode={data.travel_mode} />{' '}
            {data.travel_mode === 'motorbike' ? 'Bike (Motorbike)' : data.travel_mode}
          </span>
          <span className="route-count-pill">
            <Clock size={12} /> {formatLocalTime(data.departure_time)}
          </span>
        </div>
      </div>

      {data.active_tea_stop && (
        <div className="tea-active-banner">
          <div>
            <strong>{data.active_tea_stop.marker} Tea stop active:</strong>{' '}
            {data.active_tea_stop.name}
            <div className="tea-active-sub">
              Night Score and travel time reflect the complete journey including this stop.
            </div>
          </div>
          <button
            type="button"
            className="chip-btn"
            onClick={onRemoveTeaStop}
            disabled={addingStop}
          >
            <XCircle size={13} /> Remove stop
          </button>
        </div>
      )}

      {data.is_demo_data && (
        <div className="notice-banner notice-warning">
          <strong>Simulated Demo Mode:</strong> Previewing offline sample geometry—not real routing or live safety data.
        </div>
      )}

      {data.services
        .filter((s) => s.status === 'unavailable' || s.status === 'degraded')
        .map((svc, idx) => (
          <div key={`${svc.name}-${idx}`} className="notice-banner notice-warning">
            <strong>{svc.name}:</strong> {svc.message}
          </div>
        ))}

      {/* Recommendation Summary */}
      <div className="summary-card dotted-surface">
        <div className="summary-header">
          <ShieldCheck size={18} color="#2E9E6B" />
          <span>Night Score Comparison</span>
        </div>
        <p className="summary-body">{data.recommendation_explanation}</p>
        <div className="disclaimer-inline">
          <Info size={13} />
          <span>{data.disclaimer}</span>
        </div>
      </div>

      {/* Route Selector Cards */}
      <div className="route-cards-list" role="radiogroup" aria-label="Route options">
        {data.routes.map((route) => {
          const isSelected = selectedRoute?.id === route.id;
          const isRecommended = route.id === data.recommended_route_id;
          return (
            <button
              key={route.id}
              type="button"
              className={`route-card ${isSelected ? 'route-card-selected' : ''}`}
              style={{ borderColor: isSelected ? route.color_hex : undefined }}
              onClick={() => onSelectRoute(route.id)}
            >
              <div className="route-card-top">
                <div className="route-role-badge">
                  <span
                    className="route-color-dot"
                    style={{ backgroundColor: route.color_hex }}
                  />
                  <span>{route.label}</span>
                  {isRecommended && <span className="rec-tag">Recommended</span>}
                </div>
                <span
                  className={`night-score-badge ${
                    route.score_status === 'scored'
                      ? 'night-score-valid'
                      : 'night-score-insufficient'
                  }`}
                >
                  Night Score: {route.score_display}
                </span>
              </div>

              <div className="route-card-metrics">
                <div className="metric-primary">
                  <strong>{formatDuration(route.duration_s)}</strong>
                  <span>· {formatDistance(route.distance_m)}</span>
                </div>
                <div className="metric-secondary">
                  {route.detour_minutes <= 0
                    ? 'Fastest time'
                    : `+${route.detour_minutes} min vs fastest`}
                </div>
              </div>

              <div className="route-card-bottom">
                <span className="route-facilities-mini">
                  {route.open_at_passage_count} open at passage ·{' '}
                  {route.distribution.covered_segments}/{route.distribution.segment_count} segments ·{' '}
                  gap {Math.round(route.distribution.max_unsupported_gap_m)} m
                </span>
                <span className="evidence-pill">
                  {route.confidence_label} ({Math.round(route.data_completeness * 100)}%)
                </span>
              </div>

              {route.mode_experimental_notice && (
                <div className="provisional-note">{route.mode_experimental_notice}</div>
              )}

              {route.score_status === 'insufficient_data' && route.provisional_score !== null && (
                <div className="provisional-note">
                  Provisional sparse estimate: {Math.round(route.provisional_score)}/100 (insufficient evidence)
                </div>
              )}

              {!route.is_eligible && route.ineligibility_reason && (
                <div className="detour-warn">
                  <AlertTriangle size={12} /> {route.ineligibility_reason}
                </div>
              )}
            </button>
          );
        })}
      </div>

      {/* Selected Route Detailed Breakdown */}
      {selectedRoute && (
        <div className="detail-box">
          <div className="detail-actions-bar">
            <button
              type="button"
              className="primary-cta"
              onClick={() => onStartNavigation(selectedRoute)}
            >
              <Navigation size={16} /> Start Navigation on Selected Route
            </button>
          </div>

          {groqConfigured && (
            <div className="groq-box">
              <div className="groq-top">
                <span className="groq-label">
                  <Sparkles size={13} /> Optional AI Summary (Groq · read-only)
                </span>
                <button
                  type="button"
                  className="chip-btn"
                  onClick={() => void handleAskGroq()}
                  disabled={aiLoading}
                >
                  {aiLoading ? 'Summarizing…' : 'Summarize route'}
                </button>
              </div>
              <form className="groq-form" onSubmit={(e) => void handleAskGroq(e)}>
                <input
                  type="text"
                  className="setup-input"
                  placeholder="Ask about this route's factors or missing data…"
                  value={aiQuestion}
                  onChange={(e) => setAiQuestion(e.target.value)}
                />
                <button type="submit" className="chip-btn" disabled={aiLoading}>
                  Ask
                </button>
              </form>
              {aiAnswer && (
                <div className="groq-reply">
                  <p>{aiAnswer.text}</p>
                  <small>
                    {aiAnswer.usedAi
                      ? `Groq (${aiAnswer.model}) · Grounded in backend metrics only`
                      : aiAnswer.notice ?? 'Deterministic summary'}
                  </small>
                </div>
              )}
            </div>
          )}

          {/* Spatial Distribution & Route-Thirds Summary */}
          <div className="dist-grid">
            <div className="dist-cell">
              <small>Thirds (S/M/E)</small>
              <strong>
                {selectedRoute.distribution.thirds_coverage
                  .map((t) => `${Math.round(t * 100)}%`)
                  .join(' / ')}
              </strong>
              <span>
                {selectedRoute.distribution.covered_segments}/{selectedRoute.distribution.segment_count} segments
              </span>
            </div>
            <div className="dist-cell">
              <small>Max unsupported gap</small>
              <strong>{Math.round(selectedRoute.distribution.max_unsupported_gap_m)} m</strong>
              <span>{Math.round(selectedRoute.distribution.segment_length_m)} m segs</span>
            </div>
            <div className="dist-cell">
              <small>Open at passage</small>
              <strong>{selectedRoute.open_at_passage_count}</strong>
              <span>{selectedRoute.verified_24_7_count} verified 24/7</span>
            </div>
          </div>

          <div className="tabs-row" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'factors'}
              className={`tab-pill ${activeTab === 'factors' ? 'tab-pill-active' : ''}`}
              onClick={() => setActiveTab('factors')}
            >
              Factors
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'tea'}
              className={`tab-pill ${activeTab === 'tea' ? 'tab-pill-active' : ''}`}
              onClick={() => setActiveTab('tea')}
            >
              🫖 Tea ({selectedRoute.tea_stops.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'places'}
              className={`tab-pill ${activeTab === 'places' ? 'tab-pill-active' : ''}`}
              onClick={() => setActiveTab('places')}
            >
              Places ({selectedRoute.nearby_places.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'steps'}
              className={`tab-pill ${activeTab === 'steps' ? 'tab-pill-active' : ''}`}
              onClick={() => setActiveTab('steps')}
            >
              Steps ({selectedRoute.steps.length})
            </button>
          </div>

          {activeTab === 'factors' && (
            <div className="tab-content">
              {selectedRoute.unknown_factors.length > 0 && (
                <div className="missing-box">
                  <div className="missing-title">
                    <HelpCircle size={14} /> Missing or unknown data ({selectedRoute.unknown_factors.length})
                  </div>
                  <ul>
                    {selectedRoute.unknown_factors.map((mf, i) => (
                      <li key={i}>{mf}</li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="factors-list">
                {selectedRoute.factors.map((factor) => (
                  <div key={factor.key} className="factor-row">
                    <div className="factor-head">
                      <span className="factor-name">{factor.label}</span>
                      <span
                        className={`status-pill ${
                          factor.status === 'known' ? 'status-known' : 'status-unknown'
                        }`}
                      >
                        {factor.status === 'known' ? (
                          <>
                            <CheckCircle2 size={11} /> Known
                          </>
                        ) : (
                          <>
                            <HelpCircle size={11} /> Unknown
                          </>
                        )}
                      </span>
                    </div>

                    <div className="factor-value-row">
                      <span>{factor.raw_value_label}</span>
                      <span className="factor-weight">Weight {Math.round(factor.weight * 100)}%</span>
                    </div>

                    {factor.normalized_score !== null && (
                      <div className="factor-bar-track">
                        <div
                          className="factor-bar-fill"
                          style={{
                            width: `${Math.round(factor.normalized_score * 100)}%`,
                            backgroundColor: selectedRoute.color_hex,
                          }}
                        />
                      </div>
                    )}

                    <p className="factor-exp">{factor.explanation}</p>
                    <div className="factor-meta">
                      Source: {factor.source}
                      {factor.fetched_at ? ` · Checked ${formatLocalTime(factor.fetched_at)}` : ''}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {activeTab === 'tea' && (
            <div className="tab-content">
              {selectedRoute.tea_stops.length === 0 ? (
                <div className="empty-state">
                  No tea shops or cafés discovered within 300 m of this route (or enable “Want tea on the way?” on the search screen).
                </div>
              ) : (
                <div className="places-list">
                  {selectedRoute.tea_stops.map((stop) => {
                    const isActive = data.active_tea_stop?.place_id === stop.place_id;
                    return (
                      <div key={stop.place_id} className="tea-stop-card">
                        <div className="tea-stop-head">
                          <div>
                            <div className="place-name">
                              {stop.marker} {stop.name}
                              {stop.is_24_7 && <span className="tag-247">24/7</span>}
                            </div>
                            <div className="place-sub">
                              {Math.round(stop.route_distance_meters)} m from route · ~+
                              {stop.detour_minutes} min detour · {stop.source} ({stop.confidence})
                            </div>
                            {stop.opening_hours_raw && (
                              <div className="place-hours">OSM hours: {stop.opening_hours_raw}</div>
                            )}
                          </div>
                          <span className={`open-badge open-${stop.opening_status}`}>
                            {stop.opening_status === 'open'
                              ? 'Open at pass'
                              : stop.opening_status === 'closed'
                              ? 'Closed at pass'
                              : 'Hours unknown'}
                          </span>
                        </div>
                        <div className="tea-stop-actions">
                          <button
                            type="button"
                            className="chip-btn"
                            onClick={() => onFocusTeaStop(stop)}
                          >
                            <MapPin size={12} /> View on map
                          </button>
                          {isActive ? (
                            <button
                              type="button"
                              className="chip-btn chip-btn-warn"
                              onClick={onRemoveTeaStop}
                              disabled={addingStop}
                            >
                              <XCircle size={12} /> Remove stop
                            </button>
                          ) : (
                            <button
                              type="button"
                              className="chip-btn chip-btn-active"
                              onClick={() => onAddTeaStop(stop)}
                              disabled={addingStop}
                            >
                              <Coffee size={12} /> {addingStop ? 'Routing…' : 'Add as stop'}
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {activeTab === 'places' && (
            <div className="tab-content">
              <div className="category-filters">
                {CATEGORY_INFO.map((cat) => {
                  const active = visiblePlaceCategories.has(cat.id);
                  const count = selectedRoute.place_counts[cat.id] ?? 0;
                  return (
                    <button
                      key={cat.id}
                      type="button"
                      className={`cat-chip ${active ? 'cat-chip-active' : ''}`}
                      onClick={() => onTogglePlaceCategory(cat.id)}
                    >
                      {cat.icon}
                      <span>
                        {cat.label} ({count})
                      </span>
                    </button>
                  );
                })}
              </div>

              {selectedRoute.cctv_count > 0 && visiblePlaceCategories.has('cctv') && (
                <div className="notice-banner notice-warning">
                  Publicly mapped camera locations do not prove cameras are operational, recording, or actively monitored.
                </div>
              )}

              {selectedRoute.nearby_places.length === 0 ? (
                <div className="empty-state">
                  No mapped places within {Math.round(selectedRoute.distribution.corridor_width_m)} m of this route (or places lookup was unavailable).
                </div>
              ) : (
                <div className="places-list">
                  {selectedRoute.nearby_places
                    .filter((p) => visiblePlaceCategories.has(p.category))
                    .slice(0, 45)
                    .map((place) => (
                      <div key={place.id} className="place-row">
                        <div className="place-main">
                          <div className="place-name">
                            {place.name}
                            {place.is_24_7 && <span className="tag-247">24/7</span>}
                          </div>
                          <div className="place-sub">
                            {place.category.replace('_', ' / ')} ·{' '}
                            {Math.round(place.distance_to_route_m)} m away · Seg {place.segment_index + 1} ·{' '}
                            Pass ~{formatLocalTime(place.estimated_passage_time)}
                            {place.mode_relevance === 'low' ? ' · Low relevance for walking' : ''}
                          </div>
                          {place.opening_hours_raw && (
                            <div className="place-hours">OSM hours: {place.opening_hours_raw}</div>
                          )}
                          {place.cctv_caveat && (
                            <div className="place-hours">{place.cctv_caveat}</div>
                          )}
                        </div>
                        <span
                          className={`open-badge open-${
                            place.category === 'cctv' ? 'unknown' : place.opening_status
                          }`}
                        >
                          {place.category === 'cctv'
                            ? 'Public CCTV'
                            : place.opening_status === 'open'
                            ? 'Open at pass'
                            : place.opening_status === 'closed'
                            ? 'Closed at pass'
                            : 'Hours unknown'}
                        </span>
                      </div>
                    ))}
                </div>
              )}
            </div>
          )}

          {activeTab === 'steps' && (
            <div className="tab-content">
              {selectedRoute.steps.length === 0 ? (
                <div className="empty-state">
                  Turn-by-turn steps were not returned by the routing provider.
                </div>
              ) : (
                <ol className="steps-list">
                  {selectedRoute.steps.map((step, idx) => (
                    <li key={idx} className="step-row">
                      <Compass size={15} className="step-icon" />
                      <div className="step-text">
                        <div className="step-instruction">{step.instruction}</div>
                        <div className="step-meta">
                          {formatDistance(step.distance_m)} · {formatDuration(step.duration_s)}
                          {step.road_class ? ` · ${step.road_class}` : ''}
                        </div>
                      </div>
                      <ChevronRight size={14} color="#A69D8A" />
                    </li>
                  ))}
                </ol>
              )}
            </div>
          )}

          <div className="attribution-footer">
            Calculated {formatLocalTime(selectedRoute.calculated_at)} ·{' '}
            {data.attributions.join(' · ')}
          </div>
        </div>
      )}
    </div>
  );
};
