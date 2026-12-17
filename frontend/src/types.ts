export type TravelMode = 'car' | 'motorbike' | 'walking';

export interface LatLng {
  lat: number;
  lng: number;
}

export interface GeocodeResult {
  display_name: string;
  short_name: string;
  lat: number;
  lng: number;
  place_type: string;
  category: string;
  source: string;
  match_confidence: 'high' | 'medium' | 'low';
}

export interface GeocodeSearchResponse {
  query: string;
  exact_match_found: boolean;
  notice: string | null;
  results: GeocodeResult[];
}

export interface NavigationStep {
  instruction: string;
  distance_m: number;
  duration_s: number;
  road_name: string;
  road_class: string;
  maneuver_type: string;
  location: LatLng;
}

export type PlaceCategory =
  | 'shop_restaurant'
  | 'tea_shop'
  | 'pharmacy'
  | 'fuel'
  | 'hospital'
  | 'police'
  | 'public_facility'
  | 'cctv';

export interface PlaceItem {
  id: string;
  name: string;
  category: PlaceCategory;
  lat: number;
  lng: number;
  distance_to_route_m: number;
  segment_index: number;
  route_progress_fraction: number;
  estimated_passage_time: string;
  opening_status: 'open' | 'closed' | 'unknown';
  is_24_7: boolean;
  opening_hours_raw: string | null;
  mode_relevance: 'high' | 'moderate' | 'low';
  cctv_caveat: string | null;
  source: string;
  source_id?: string | null;
  fetched_at: string;
  data_confidence?: 'high' | 'medium' | 'low';
}

export interface TeaStopItem {
  place_id: string;
  name: string;
  category: 'tea_shop' | 'cafe';
  latitude: number;
  longitude: number;
  route_distance_meters: number;
  detour_minutes: number;
  opening_status: 'open' | 'closed' | 'unknown';
  is_24_7: boolean;
  opening_hours_raw: string | null;
  estimated_passage_time: string;
  marker: string;
  source: string;
  confidence: 'high' | 'medium' | 'low';
}

export interface DistributionMetrics {
  corridor_width_m: number;
  segment_length_m: number;
  segment_count: number;
  covered_segments: number;
  segment_coverage_ratio: number;
  average_segment_support: number;
  thirds_coverage: number[];
  max_unsupported_gap_m: number;
  clustering_penalty: number;
  effective_distributed_score: number;
  raw_facility_count: number;
  deduplicated_facility_count: number;
}

export interface FactorEvaluation {
  key: string;
  label: string;
  weight: number;
  raw_value_label: string;
  normalized_score: number | null;
  status: 'known' | 'unknown';
  explanation: string;
  source: string;
  fetched_at: string | null;
}

export type RouteRole = 'fastest' | 'safety_preferred' | 'alternative';

export interface RouteComparisonItem {
  id: string;
  role: RouteRole;
  color_hex: string;
  label: string;
  travel_mode: TravelMode;
  mode_experimental_notice?: string | null;
  departure_time: string;
  estimated_arrival_time: string;
  geometry: [number, number][]; // [lng, lat]
  distance_m: number;
  duration_s: number;
  detour_ratio: number;
  detour_minutes: number;
  exceeds_detour_limit: boolean;
  is_eligible: boolean;
  ineligibility_reason: string | null;
  night_score: number | null;
  provisional_score: number | null;
  score_status: 'scored' | 'insufficient_data';
  score_display: string;
  data_completeness: number;
  confidence_label: string;
  distribution: DistributionMetrics;
  factors: FactorEvaluation[];
  unknown_factors: string[];
  nearby_places: PlaceItem[];
  tea_stops: TeaStopItem[];
  selected_tea_stop: TeaStopItem | null;
  place_counts: Record<string, number>;
  open_at_passage_count: number;
  verified_24_7_count: number;
  unknown_hours_count: number;
  cctv_count: number;
  steps: NavigationStep[];
  provider: string;
  data_sources: string[];
  calculated_at: string;
  summary: string;
}

export interface ServiceStatus {
  name: string;
  status: 'ok' | 'degraded' | 'unavailable' | 'not_configured';
  message: string;
  attribution?: string | null;
}

export interface CompareRoutesResponse {
  routes: RouteComparisonItem[];
  recommended_route_id: string | null;
  fastest_route_id: string | null;
  travel_mode: TravelMode;
  departure_time: string;
  timezone_name: string;
  tea_stops_available: boolean;
  active_tea_stop: TeaStopItem | null;
  recommendation_explanation: string;
  disclaimer: string;
  is_demo_data: boolean;
  services: ServiceStatus[];
  attributions: string[];
}

export interface UserPreferences {
  max_detour_ratio: number;
  travel_mode: TravelMode;
  include_places: boolean;
  tea_stop_discovery: boolean;
}

export interface SavedPlaceRecord {
  id: number;
  label: string;
  display_name: string;
  lat: number;
  lng: number;
  kind: 'recent' | 'favourite';
  created_at: string;
}

export interface ProviderConfig {
  map_style_url: string;
  tile_provider: string;
  routing_provider: string;
  geocoding_provider?: string;
  ors_configured?: boolean;
  graphhopper_configured: boolean;
  google_places_configured: boolean;
  maptiler_configured: boolean;
  groq_configured?: boolean;
  groq_model_id?: string;
  default_max_detour_ratio: number;
  attributions: string[];
}

export type SetupStatusValue =
  | 'Connected'
  | 'Missing key'
  | 'Invalid key'
  | 'Rate limited'
  | 'Temporarily unavailable'
  | 'Not tested';

export interface ProviderSetupItem {
  id: string;
  name: string;
  purpose: string;
  key_name: string | null;
  key_required: boolean;
  configured: boolean;
  masked_key: string | null;
  status: SetupStatusValue;
  status_message: string;
  docs_url: string;
  extra_config: {
    maptiler_style_url?: string;
    groq_model_id?: string;
    available_models?: string[];
  };
}

export interface SetupTestResponse {
  provider_id: string;
  status: SetupStatusValue;
  message: string;
  models: string[];
}

export interface AiExplainResponse {
  explanation: string;
  used_ai: boolean;
  model_used: string | null;
  notice?: string | null;
}

export interface LocationPoint {
  label: string;
  displayName: string;
  lat: number;
  lng: number;
  source?: string;
}
