import React from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Compass,
  Crosshair,
  RefreshCw,
  Square,
  TestTube2,
} from 'lucide-react';
import type { LatLng, RouteComparisonItem } from '../types';
import {
  evaluateRouteProgress,
  findCurrentStep,
  formatDistance,
  formatDuration,
  OFF_ROUTE_THRESHOLD_M,
} from '../utils/navigation';

interface NavigationOverlayProps {
  route: RouteComparisonItem;
  gpsPosition: LatLng | null;
  gpsError: string | null;
  usingSimulator: boolean;
  onToggleSimulator: (enabled: boolean) => void;
  simIndex: number;
  onStepSimulator: (delta: number) => void;
  onSimulateOffRoute: () => void;
  onRecalculateFromPosition: (pos: LatLng) => void;
  recalculating: boolean;
  onStopNavigation: () => void;
}

export const NavigationOverlay: React.FC<NavigationOverlayProps> = ({
  route,
  gpsPosition,
  gpsError,
  usingSimulator,
  onToggleSimulator,
  simIndex,
  onStepSimulator,
  onSimulateOffRoute,
  onRecalculateFromPosition,
  recalculating,
  onStopNavigation,
}) => {
  const effectivePos: LatLng = gpsPosition ?? {
    lat: route.geometry[0][1],
    lng: route.geometry[0][0],
  };

  const progress = evaluateRouteProgress(effectivePos, route, OFF_ROUTE_THRESHOLD_M);
  const { step, distanceToNextM } = findCurrentStep(effectivePos, route.steps);

  return (
    <div className="panel-section">
      <div className="nav-header-card">
        <div className="nav-header-top">
          <div className="route-role-badge">
            <span className="route-color-dot" style={{ backgroundColor: route.color_hex }} />
            <span>Navigating · {route.label}</span>
          </div>
          <button type="button" className="stop-nav-btn" onClick={onStopNavigation}>
            <Square size={12} /> End
          </button>
        </div>

        <div className="nav-next-step">
          <Compass size={22} className="nav-step-icon" />
          <div>
            <div className="nav-step-dist">
              {step ? `In ${formatDistance(distanceToNextM)}` : 'Follow route'}
            </div>
            <div className="nav-step-title">
              {step?.instruction ?? 'Continue along selected route'}
            </div>
          </div>
        </div>

        <div className="nav-metrics-bar">
          <div>
            <small>Remaining</small>
            <strong>{formatDistance(progress.remainingDistanceM)}</strong>
          </div>
          <div>
            <small>Est. ETA</small>
            <strong>{formatDuration(progress.remainingDurationS)}</strong>
          </div>
          <div>
            <small>Progress</small>
            <strong>{Math.round(progress.progressFraction * 100)}%</strong>
          </div>
        </div>
      </div>

      {/* Off-Route Detection & Recalculation */}
      {progress.isOffRoute ? (
        <div className="offroute-banner" role="alert">
          <div className="offroute-title">
            <AlertTriangle size={17} /> Off-route detected ({progress.distanceToRouteM} m from path)
          </div>
          <p className="offroute-sub">
            Your current position is outside the {OFF_ROUTE_THRESHOLD_M} m route corridor. Recalculate from here?
          </p>
          <button
            type="button"
            className="primary-cta"
            disabled={recalculating}
            onClick={() => onRecalculateFromPosition(effectivePos)}
          >
            <RefreshCw size={15} />
            {recalculating ? 'Recalculating live routes…' : 'Recalculate Route'}
          </button>
        </div>
      ) : (
        <div className="onroute-pill">
          <CheckCircle2 size={15} color="#2E9E6B" />
          <span>
            On selected route ({progress.distanceToRouteM} m from centerline)
          </span>
        </div>
      )}

      {gpsError && !usingSimulator && (
        <div className="notice-banner notice-warning">
          <Crosshair size={14} /> {gpsError}
        </div>
      )}

      {/* Testing Control for Desktop / When Device GPS is Unavailable */}
      <div className="sim-card">
        <div className="sim-header">
          <span className="sim-title">
            <TestTube2 size={15} /> Position Test Controls
          </span>
          <label className="sim-switch">
            <input
              type="checkbox"
              checked={usingSimulator}
              onChange={(e) => onToggleSimulator(e.target.checked)}
            />
            <span>Simulate GPS</span>
          </label>
        </div>
        <p className="sim-help">
          Use when testing on desktop or when GPS permission is unavailable. Does not alter live route scoring.
        </p>

        {usingSimulator && (
          <div className="sim-buttons">
            <button
              type="button"
              className="chip-btn"
              onClick={() => onStepSimulator(1)}
              disabled={simIndex >= route.geometry.length - 1}
            >
              Advance along route
            </button>
            <button
              type="button"
              className="chip-btn"
              onClick={() => onStepSimulator(-1)}
              disabled={simIndex <= 0}
            >
              Step back
            </button>
            <button
              type="button"
              className="chip-btn chip-btn-warn"
              onClick={onSimulateOffRoute}
            >
              Simulate off-route (+140 m)
            </button>
          </div>
        )}
      </div>
    </div>
  );
};
