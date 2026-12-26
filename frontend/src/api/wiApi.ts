import {
  createApi,
  fetchBaseQuery,
  type BaseQueryFn,
  type FetchArgs,
  type FetchBaseQueryError,
} from "@reduxjs/toolkit/query/react";

import { signedOut, type AuthState } from "../features/auth/authSlice";

/** The WI API behind the dev server's proxy (vite.config.ts). */
export const API_URL = `${window.location.origin}/api`;

export type ProductHealth = "unknown" | "ok" | "low" | "out";
export type ZoneHealth = ProductHealth | "empty";

/** The fields the page uses from GET /map (api/routers/map.py). */
export interface Zone {
  id: number;
  name: string;
  x: number;
  y: number;
  w: number;
  h: number;
  product_count: number;
  active_order_count: number;
  stock_health: ZoneHealth;
  has_picking: boolean;
}

export interface Product {
  product_id: number;
  sku: string | null;
  name: string | null;
  stock_qty: number | null;
  stock_health: ProductHealth;
}

export interface ZoneDetail {
  id: number;
  racks: { bins: { products: Product[] }[] }[];
}

/** GET /map/operators: an admin gets everyone with active orders, an operator only themselves. */
export interface Operator {
  operator_id: number;
  active_order_count: number;
}

export interface FoundProduct {
  product_id: number;
  sku: string;
  name: string;
  stock_qty: number;
  stock_health: ProductHealth;
  /** The place is empty for a product with no bin yet. */
  zone_id: number | null;
  zone_name: string | null;
  rack_name: string | null;
  bin_name: string | null;
}

/** GET /map/search: products is a short list, total and zone_ids cover every match. */
export interface SearchResult {
  products: FoundProduct[];
  total: number;
  zone_ids: number[];
}

type WithAuth ={ auth: AuthState };

const send = fetchBaseQuery({
  baseUrl: API_URL,
  prepareHeaders: (headers, { getState }) => {
    const { token } = (getState() as WithAuth).auth;
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
    return headers;
  },
});

const sendOrSignOut: BaseQueryFn<string | FetchArgs, unknown, FetchBaseQueryError> = async (args, api, extra) => {
  const used = (api.getState() as WithAuth).auth.token;
  const result = await send(args, api, extra);
  // A late 401 for an earlier token must not end the sign-in that replaced it.
  if (result.error?.status === 401 && used !== null && (api.getState() as WithAuth).auth.token === used) {
    api.dispatch(signedOut({ expired: true }));
  }
  return result;
};

export const wiApi = createApi({
  reducerPath: "wiApi",
  baseQuery: sendOrSignOut,
  endpoints: (build) => ({
    getZones: build.query<Zone[], void>({
      query: () => "/map",
      transformResponse: (answer: { zones: Zone[] }) => answer.zones,
    }),
    getZone: build.query<ZoneDetail, number>({
      query: (id) => `/map/zones/${id}`,
    }),
    getOperators: build.query<Operator[], void>({
      query: () => "/map/operators",
      transformResponse: (answer: { operators: Operator[] }) => answer.operators,
    }),
    getOperatorZones: build.query<number[], number>({
      query: (operator_id) => ({ url: "/map/route", params: { operator_id } }),
      transformResponse: (answer: { zone_ids: number[] }) => answer.zone_ids,
    }),
    searchProducts: build.query<SearchResult, string>({
      query: (q) => ({ url: "/map/search", params: { q } }),
    }),
  }),
});

export const {
  useGetZonesQuery,
  useGetZoneQuery,
  useGetOperatorsQuery,
  useGetOperatorZonesQuery,
  useSearchProductsQuery,
} = wiApi;
