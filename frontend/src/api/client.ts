import type {
  AiExplainResponse,
  CompareRoutesResponse,
  GeocodeResult,
  GeocodeSearchResponse,
  LatLng,
  ProviderConfig,
  ProviderSetupItem,
  RouteComparisonItem,
  SavedPlaceRecord,
  SetupTestResponse,
  TeaStopItem,
  TravelMode,
  UserPreferences,
} from '../types';

async function requestJson<T>(input: RequestInfo, init?: RequestInit): Promise<T> {
  const res = await fetch(input, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const payload = (await res.json()) as { detail?: string };
      if (payload?.detail) {
        message = payload.detail;
      }
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(message);
  }
  return (await res.json()) as T;
}

export function fetchProviderConfig(): Promise<ProviderConfig> {
  return requestJson<ProviderConfig>('/api/config/providers');
}

export function searchPlacesStructured(
  query: string,
  bias?: LatLng | null,
  limit = 5
): Promise<GeocodeSearchResponse> {
  const params = new URLSearchParams({ q: query, limit: String(limit) });
  if (bias) {
    params.set('bias_lat', String(bias.lat));
    params.set('bias_lng', String(bias.lng));
  }
  return requestJson<GeocodeSearchResponse>(`/api/search?${params.toString()}`);
}

export function reverseGeocodePoint(lat: number, lng: number): Promise<GeocodeResult> {
  const params = new URLSearchParams({ lat: String(lat), lng: String(lng) });
  return requestJson<GeocodeResult>(`/api/reverse-geocode?${params.toString()}`);
}

export function compareRoutes(payload: {
  origin: LatLng;
  destination: LatLng;
  origin_label?: string;
  destination_label?: string;
  travel_mode: TravelMode;
  departure_time: string | null;
  timezone_name: string;
  max_detour_ratio: number;
  include_places: boolean;
  tea_stop_discovery: boolean;
  waypoint_stop?: TeaStopItem | null;
  demo_mode: boolean;
}): Promise<CompareRoutesResponse> {
  return requestJson<CompareRoutesResponse>('/api/routes/compare', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function addTeaStopToRoute(
  routeId: string,
  payload: {
    origin: LatLng;
    destination: LatLng;
    travel_mode: TravelMode;
    departure_time: string | null;
    timezone_name: string;
    max_detour_ratio: number;
    include_places: boolean;
    tea_stop: TeaStopItem;
    demo_mode: boolean;
  }
): Promise<CompareRoutesResponse> {
  return requestJson<CompareRoutesResponse>(
    `/api/routes/${encodeURIComponent(routeId)}/add-stop`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    }
  );
}

export function fetchSavedPlaces(): Promise<SavedPlaceRecord[]> {
  return requestJson<SavedPlaceRecord[]>('/api/saved-places');
}

export function savePlace(item: {
  label: string;
  display_name: string;
  lat: number;
  lng: number;
  kind: 'recent' | 'favourite';
}): Promise<SavedPlaceRecord> {
  return requestJson<SavedPlaceRecord>('/api/saved-places', {
    method: 'POST',
    body: JSON.stringify(item),
  });
}

export function deleteSavedPlace(id: number): Promise<{ deleted: boolean }> {
  return requestJson<{ deleted: boolean }>(`/api/saved-places/${id}`, {
    method: 'DELETE',
  });
}

export function fetchPreferences(): Promise<UserPreferences> {
  return requestJson<UserPreferences>('/api/preferences');
}

export function updatePreferences(prefs: UserPreferences): Promise<UserPreferences> {
  return requestJson<UserPreferences>('/api/preferences', {
    method: 'PUT',
    body: JSON.stringify(prefs),
  });
}

export function fetchSetupStatus(): Promise<ProviderSetupItem[]> {
  return requestJson<ProviderSetupItem[]>('/api/setup/status');
}

export function saveSetupKeys(updates: Record<string, string>): Promise<ProviderSetupItem[]> {
  return requestJson<ProviderSetupItem[]>('/api/setup/keys', {
    method: 'POST',
    body: JSON.stringify(updates),
  });
}

export function deleteSetupKey(keyName: string): Promise<ProviderSetupItem[]> {
  return requestJson<ProviderSetupItem[]>(`/api/setup/keys/${encodeURIComponent(keyName)}`, {
    method: 'DELETE',
  });
}

export function testProviderKey(
  providerId: string,
  apiKey?: string
): Promise<SetupTestResponse> {
  return requestJson<SetupTestResponse>(`/api/setup/test/${encodeURIComponent(providerId)}`, {
    method: 'POST',
    body: JSON.stringify(apiKey !== undefined ? { api_key: apiKey } : {}),
  });
}

export function explainRouteWithAi(payload: {
  route: RouteComparisonItem;
  recommendation_explanation: string;
  question?: string;
}): Promise<AiExplainResponse> {
  return requestJson<AiExplainResponse>('/api/ai/explain', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}
