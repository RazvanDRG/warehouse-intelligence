import { skipToken } from "@reduxjs/toolkit/query/react";
import { useState } from "react";

import { useGetOperatorZonesQuery, useGetZonesQuery, type Zone } from "../../api/wiApi";
import { FRESH_FOR } from "./health";
import { Legend } from "./Legend";
import { MapFilters } from "./MapFilters";
import { MapSearch, useProductSearch } from "./MapSearch";
import { WarehouseMap } from "./WarehouseMap";

function errorMessage(error: unknown): string {
  const status = typeof error === "object" && error !== null && "status" in error ? error.status : undefined;
  if (status === 403) {
    return "This account has no access to the warehouse map.";
  }
  if (status === 503) {
    return "Your sign-in could not be checked because the warehouse system did not answer.";
  }
  return "The map could not be loaded.";
}

export function MapPage() {
  const { data: zones, error, isFetching, refetch } = useGetZonesQuery();

  if (error) {
    return (
      <div className="card">
        <p role="alert">{errorMessage(error)}</p>
        <button type="button" onClick={() => refetch()} disabled={isFetching}>
          Try again
        </button>
      </div>
    );
  }
  if (!zones) {
    return <p role="status">Loading the map...</p>;
  }
  if (zones.length === 0) {
    return <p role="status">The map has no zones yet. Run the layout seed command first.</p>;
  }
  return <LoadedMap zones={zones} />;
}

function LoadedMap({ zones }: { zones: Zone[] }) {
  const [operatorId, setOperatorId] = useState<number | null>(null);
  const [typed, setTyped] = useState("");
  // currentData, not data: data would still hold the previous operator's zones while the new ones load.
  const { currentData: operatorZones, isError } = useGetOperatorZonesQuery(operatorId ?? skipToken, {
    refetchOnMountOrArgChange: FRESH_FOR,
  });
  const { result, failed } = useProductSearch(typed);

  return (
    <section aria-labelledby="map-title">
      <h2 id="map-title">Warehouse map</h2>
      <p className="note">Zones and product places are simulated. Stock and orders come from Warehouse Operations.</p>
      <div className="controls">
        <MapSearch typed={typed} onChange={setTyped} result={result} failed={failed} />
        <MapFilters
          operatorId={operatorId}
          onChange={setOperatorId}
          zoneIds={operatorZones}
          failed={operatorId !== null && isError}
        />
      </div>
      <Legend />
      <WarehouseMap
        zones={zones}
        matchIds={result?.zone_ids ?? []}
        operator={operatorId === null || isError ? null : { id: operatorId, zoneIds: operatorZones ?? [] }}
      />
    </section>
  );
}
