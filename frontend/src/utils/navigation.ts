import type { LatLng, NavigationStep, RouteComparisonItem } from '../types';

const EARTH_RADIUS_M = 6_371_000;
export const OFF_ROUTE_THRESHOLD_M = 65;

export function toRad(deg: number): number {
  return (deg * Math.PI) / 180;
}

export function haversineMeters(a: LatLng, b: LatLng): number {
  const phi1 = toRad(a.lat);
  const phi2 = toRad(b.lat);
  const dPhi = toRad(b.lat - a.lat);
  const dLambda = toRad(b.lng - a.lng);
  const h =
    Math.sin(dPhi / 2) ** 2 +
    Math.cos(phi1) * Math.cos(phi2) * Math.sin(dLambda / 2) ** 2;
  return 2 * EARTH_RADIUS_M * Math.atan2(Math.sqrt(h), Math.sqrt(Math.max(0, 1 - h)));
}

function pointToSegmentMeters(
  p: LatLng,
  a: [number, number],
  b: [number, number]
): { distanceM: number; t: number } {
  const aLat = a[1];
  const aLng = a[0];
  const bLat = b[1];
  const bLng = b[0];
  if (aLat === bLat && aLng === bLng) {
    return { distanceM: haversineMeters(p, { lat: aLat, lng: aLng }), t: 0 };
  }
  const refLat = toRad((aLat + bLat) * 0.5);
  const cosLat = Math.max(0.05, Math.cos(refLat));
  const mLat = 111_320;
  const mLng = 111_320 * cosLat;

  const ax = aLng * mLng;
  const ay = aLat * mLat;
  const bx = bLng * mLng;
  const by = bLat * mLat;
  const px = p.lng * mLng;
  const py = p.lat * mLat;

  const dx = bx - ax;
  const dy = by - ay;
  const lenSq = dx * dx + dy * dy;
  const t = lenSq === 0 ? 0 : Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / lenSq));
  const projX = ax + t * dx;
  const projY = ay + t * dy;
  return { distanceM: Math.hypot(px - projX, py - projY), t };
}

export interface PolylineProgress {
  distanceToRouteM: number;
  isOffRoute: boolean;
  progressFraction: number;
  remainingDistanceM: number;
  remainingDurationS: number;
}

export function evaluateRouteProgress(
  position: LatLng,
  route: RouteComparisonItem,
  offRouteThresholdM = OFF_ROUTE_THRESHOLD_M
): PolylineProgress {
  const coords = route.geometry;
  if (coords.length < 2) {
    return {
      distanceToRouteM: 0,
      isOffRoute: false,
      progressFraction: 0,
      remainingDistanceM: route.distance_m,
      remainingDurationS: route.duration_s,
    };
  }

  let totalLen = 0;
  const segLens: number[] = [];
  for (let i = 0; i < coords.length - 1; i++) {
    const len = haversineMeters(
      { lat: coords[i][1], lng: coords[i][0] },
      { lat: coords[i + 1][1], lng: coords[i + 1][0] }
    );
    segLens.push(len);
    totalLen += len;
  }

  let bestDist = Infinity;
  let traversedAtBest = 0;
  let running = 0;

  for (let i = 0; i < coords.length - 1; i++) {
    const { distanceM, t } = pointToSegmentMeters(position, coords[i], coords[i + 1]);
    if (distanceM < bestDist) {
      bestDist = distanceM;
      traversedAtBest = running + t * segLens[i];
    }
    running += segLens[i];
  }

  const fraction = totalLen > 0 ? Math.max(0, Math.min(1, traversedAtBest / totalLen)) : 0;
  const remainingFraction = 1 - fraction;

  return {
    distanceToRouteM: Math.round(bestDist),
    isOffRoute: bestDist > offRouteThresholdM,
    progressFraction: fraction,
    remainingDistanceM: Math.round(route.distance_m * remainingFraction),
    remainingDurationS: Math.round(route.duration_s * remainingFraction),
  };
}

export function findCurrentStep(
  position: LatLng,
  steps: NavigationStep[]
): { step: NavigationStep | null; index: number; distanceToNextM: number } {
  if (steps.length === 0) {
    return { step: null, index: 0, distanceToNextM: 0 };
  }
  let closestIdx = 0;
  let closestDist = Infinity;
  for (let i = 0; i < steps.length; i++) {
    const d = haversineMeters(position, steps[i].location);
    if (d < closestDist) {
      closestDist = d;
      closestIdx = i;
    }
  }
  const nextIdx = Math.min(steps.length - 1, closestIdx + 1);
  const distToNext = Math.round(haversineMeters(position, steps[nextIdx].location));
  return {
    step: steps[nextIdx] ?? steps[closestIdx],
    index: nextIdx,
    distanceToNextM: distToNext,
  };
}

export function formatDistance(meters: number): string {
  if (meters < 1000) {
    return `${Math.round(meters)} m`;
  }
  return `${(meters / 1000).toFixed(1)} km`;
}

export function formatDuration(seconds: number): string {
  const mins = Math.max(1, Math.round(seconds / 60));
  if (mins < 60) {
    return `${mins} min`;
  }
  const hrs = Math.floor(mins / 60);
  const rem = mins % 60;
  return rem === 0 ? `${hrs} hr` : `${hrs} hr ${rem} min`;
}
