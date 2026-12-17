import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import {
  evaluateRouteProgress,
  findCurrentStep,
  OFF_ROUTE_THRESHOLD_M,
} from '../utils/navigation';
import { RouteComparisonPanel } from '../components/RouteComparisonPanel';
import { SearchSheet } from '../components/SearchSheet';
import { ApiSetupModal } from '../components/ApiSetupModal';
import type { CompareRoutesResponse, RouteComparisonItem, TeaStopItem } from '../types';

const sampleTeaStop: TeaStopItem = {
  place_id: 'tea-1',
  name: 'Kalady Tea Stall',
  category: 'tea_shop',
  latitude: 10.17,
  longitude: 76.43,
  route_distance_meters: 85,
  detour_minutes: 3.2,
  opening_status: 'unknown',
  is_24_7: false,
  opening_hours_raw: null,
  estimated_passage_time: '2026-12-17T21:15:00+05:30',
  marker: '🫖',
  source: 'OpenStreetMap Overpass',
  confidence: 'medium',
};

const sampleRoute: RouteComparisonItem = {
  id: 'route-1',
  role: 'safety_preferred',
  color_hex: '#2E9E6B',
  label: 'Safety-Preferred Route',
  travel_mode: 'walking',
  departure_time: '2026-12-17T21:00:00+05:30',
  estimated_arrival_time: '2026-12-17T21:28:00+05:30',
  geometry: [
    [76.2673, 9.9312],
    [76.2673, 9.9412],
    [76.2673, 9.9512],
  ],
  distance_m: 2220,
  duration_s: 1680,
  detour_ratio: 1.1,
  detour_minutes: 2.5,
  exceeds_detour_limit: false,
  is_eligible: true,
  ineligibility_reason: null,
  night_score: 78,
  provisional_score: null,
  score_status: 'scored',
  score_display: '78 / 100',
  data_completeness: 0.72,
  confidence_label: 'Medium',
  distribution: {
    corridor_width_m: 50,
    segment_length_m: 250,
    segment_count: 9,
    covered_segments: 7,
    segment_coverage_ratio: 0.778,
    average_segment_support: 0.61,
    thirds_coverage: [0.67, 0.67, 1.0],
    max_unsupported_gap_m: 250,
    clustering_penalty: 0.1,
    effective_distributed_score: 0.76,
    raw_facility_count: 8,
    deduplicated_facility_count: 8,
  },
  factors: [
    {
      key: 'cctv_mapped',
      label: 'Publicly mapped CCTV locations',
      weight: 0.05,
      raw_value_label: 'Unknown / unmapped',
      normalized_score: null,
      status: 'unknown',
      explanation: 'No reliable CCTV dataset mapped.',
      source: 'OpenStreetMap Overpass',
      fetched_at: null,
    },
  ],
  unknown_factors: ['Publicly mapped CCTV locations'],
  nearby_places: [],
  tea_stops: [sampleTeaStop],
  selected_tea_stop: null,
  place_counts: { hospital: 1, police: 1, pharmacy: 2, shop_restaurant: 4, tea_shop: 1, fuel: 0, cctv: 0 },
  open_at_passage_count: 5,
  verified_24_7_count: 2,
  unknown_hours_count: 1,
  cctv_count: 0,
  steps: [
    {
      instruction: 'Head north on MG Road',
      distance_m: 1110,
      duration_s: 840,
      road_name: 'MG Road',
      road_class: 'footway',
      maneuver_type: 'depart',
      location: { lat: 9.9312, lng: 76.2673 },
    },
    {
      instruction: 'Arrive at destination',
      distance_m: 1110,
      duration_s: 840,
      road_name: 'MG Road',
      road_class: 'footway',
      maneuver_type: 'arrive',
      location: { lat: 9.9512, lng: 76.2673 },
    },
  ],
  provider: 'FOSSGIS OSRM Foot',
  data_sources: ['FOSSGIS OSRM Foot', 'OpenStreetMap Overpass'],
  calculated_at: '2026-12-17T15:30:00Z',
  summary: '5 open at passage · 7/9 segments covered',
};

describe('Navigation progress & off-route detection', () => {
  it('detects on-route midpoint accurately', () => {
    const prog = evaluateRouteProgress(
      { lat: 9.9412, lng: 76.2673 },
      sampleRoute,
      OFF_ROUTE_THRESHOLD_M
    );
    expect(prog.isOffRoute).toBe(false);
    expect(prog.distanceToRouteM).toBeLessThan(5);
    expect(prog.progressFraction).toBeCloseTo(0.5, 1);
  });

  it('triggers off-route when position drifts beyond threshold', () => {
    const prog = evaluateRouteProgress(
      { lat: 9.9412, lng: 76.2688 },
      sampleRoute,
      OFF_ROUTE_THRESHOLD_M
    );
    expect(prog.isOffRoute).toBe(true);
    expect(prog.distanceToRouteM).toBeGreaterThan(100);
  });

  it('picks next navigation step from current position', () => {
    const res = findCurrentStep({ lat: 9.932, lng: 76.2673 }, sampleRoute.steps);
    expect(res.step?.instruction).toBe('Arrive at destination');
    expect(res.distanceToNextM).toBeGreaterThan(1500);
  });
});

describe('RouteComparisonPanel v4.0 Night Score, thirds & tea stop UI', () => {
  it('renders Night Score, thirds distribution, tea stop cards, and Add as stop action', () => {
    const onSelect = vi.fn();
    const onAddTea = vi.fn();
    const altRoute: RouteComparisonItem = {
      ...sampleRoute,
      id: 'route-2',
      role: 'fastest',
      color_hex: '#2563EB',
      label: 'Conventional Fastest Route',
      detour_minutes: 0,
      night_score: 61,
      score_display: '61 / 100',
    };
    const data: CompareRoutesResponse = {
      routes: [sampleRoute, altRoute],
      recommended_route_id: 'route-1',
      fastest_route_id: 'route-2',
      travel_mode: 'walking',
      departure_time: '2026-12-17T21:00:00+05:30',
      timezone_name: 'Asia/Kolkata',
      tea_stops_available: true,
      active_tea_stop: null,
      recommendation_explanation: 'Selected for distributed open businesses.',
      disclaimer: 'The Night Score estimates the availability and distribution of selected facilities.',
      is_demo_data: false,
      services: [],
      attributions: ['© OpenStreetMap contributors'],
    };

    render(
      <RouteComparisonPanel
        data={data}
        selectedRouteId="route-1"
        onSelectRoute={onSelect}
        visiblePlaceCategories={new Set(['hospital', 'police', 'shop_restaurant'])}
        onTogglePlaceCategory={vi.fn()}
        onStartNavigation={vi.fn()}
        onBackToSearch={vi.fn()}
        onAddTeaStop={onAddTea}
        onRemoveTeaStop={vi.fn()}
        onFocusTeaStop={vi.fn()}
      />
    );

    expect(screen.getByText(/Night Score: 78 \/ 100/i)).toBeInTheDocument();
    expect(screen.getByText(/Thirds \(S\/M\/E\)/i)).toBeInTheDocument();

    // Open Tea tab and verify Kalady Tea Stall + Hours unknown + Add as stop
    fireEvent.click(screen.getByText(/🫖 Tea \(1\)/i));
    expect(screen.getByText(/Kalady Tea Stall/i)).toBeInTheDocument();
    expect(screen.getByText(/Hours unknown/i)).toBeInTheDocument();
    fireEvent.click(screen.getByText(/Add as stop/i));
    expect(onAddTea).toHaveBeenCalledWith(sampleTeaStop);

    fireEvent.click(screen.getByText('Conventional Fastest Route'));
    expect(onSelect).toHaveBeenCalledWith('route-2');
  });
});

describe('SearchSheet v4.0 3-mode selector, tea toggle & GPS error handling', () => {
  it('switches between Car, Bike, and Walking and toggles tea discovery', () => {
    const onUpdatePrefs = vi.fn();
    render(
      <SearchSheet
        origin={null}
        destination={null}
        onSetOrigin={vi.fn()}
        onSetDestination={vi.fn()}
        onRequestCurrentLocation={vi.fn()}
        gpsLoading={false}
        gpsError="Location permission denied. You can search an origin manually or tap on the map."
        mapPickTarget={null}
        onToggleMapPick={vi.fn()}
        savedPlaces={[]}
        onSaveFavourite={vi.fn()}
        onDeleteSavedPlace={vi.fn()}
        preferences={{
          max_detour_ratio: 1.35,
          travel_mode: 'walking',
          include_places: true,
          tea_stop_discovery: false,
        }}
        onUpdatePreferences={onUpdatePrefs}
        departureMode="now"
        departureLocalValue="2026-12-17T21:00"
        onChangeDepartureMode={vi.fn()}
        onChangeDepartureLocalValue={vi.fn()}
        demoMode={false}
        onToggleDemoMode={vi.fn()}
        onCompareRoutes={vi.fn()}
        comparing={false}
      />
    );

    expect(screen.getByRole('status')).toHaveTextContent('Location permission denied');
    fireEvent.click(screen.getByText('Bike'));
    expect(onUpdatePrefs).toHaveBeenCalledWith(
      expect.objectContaining({ travel_mode: 'motorbike' })
    );
    fireEvent.click(screen.getByText('Car'));
    expect(onUpdatePrefs).toHaveBeenCalledWith(
      expect.objectContaining({ travel_mode: 'car' })
    );
    fireEvent.click(screen.getByLabelText('Want tea on the way?'));
    expect(onUpdatePrefs).toHaveBeenCalledWith(
      expect.objectContaining({ tea_stop_discovery: true })
    );
  });
});

describe('RouteComparisonPanel optional Groq AI visibility & ApiSetupModal', () => {
  it('hides Groq summary box when groqConfigured is false and shows it when true', () => {
    const data: CompareRoutesResponse = {
      routes: [sampleRoute],
      recommended_route_id: 'route-1',
      fastest_route_id: 'route-1',
      travel_mode: 'walking',
      departure_time: '2026-12-17T21:00:00+05:30',
      timezone_name: 'Asia/Kolkata',
      tea_stops_available: false,
      active_tea_stop: null,
      recommendation_explanation: 'Night Score 78/100.',
      disclaimer: 'Not a safety guarantee.',
      is_demo_data: false,
      services: [],
      attributions: [],
    };

    const { rerender } = render(
      <RouteComparisonPanel
        data={data}
        selectedRouteId="route-1"
        onSelectRoute={vi.fn()}
        visiblePlaceCategories={new Set(['hospital'])}
        onTogglePlaceCategory={vi.fn()}
        onStartNavigation={vi.fn()}
        onBackToSearch={vi.fn()}
        onAddTeaStop={vi.fn()}
        onRemoveTeaStop={vi.fn()}
        onFocusTeaStop={vi.fn()}
        groqConfigured={false}
      />
    );
    expect(screen.queryByText(/Optional AI Summary/i)).not.toBeInTheDocument();

    rerender(
      <RouteComparisonPanel
        data={data}
        selectedRouteId="route-1"
        onSelectRoute={vi.fn()}
        visiblePlaceCategories={new Set(['hospital'])}
        onTogglePlaceCategory={vi.fn()}
        onStartNavigation={vi.fn()}
        onBackToSearch={vi.fn()}
        onAddTeaStop={vi.fn()}
        onRemoveTeaStop={vi.fn()}
        onFocusTeaStop={vi.fn()}
        groqConfigured={true}
      />
    );
    expect(screen.getByText(/Optional AI Summary/i)).toBeInTheDocument();
  });

  it('does not render ApiSetupModal when closed', () => {
    render(
      <ApiSetupModal open={false} onClose={vi.fn()} onConfigUpdated={vi.fn()} />
    );
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});
