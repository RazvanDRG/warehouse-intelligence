import { useGetOperatorsQuery, type Operator } from "../../api/wiApi";
import { count, FRESH_FOR } from "./health";

function message(operators: Operator[] | undefined, isError: boolean, zoneIds: number[] | undefined, failed: boolean) {
  if (isError) {
    return "The operators could not be loaded.";
  }
  if (operators?.length === 0) {
    return "No active orders are assigned to an operator.";
  }
  if (failed) {
    return "This operator's zones could not be loaded.";
  }
  if (zoneIds?.length === 0) {
    return "The products of these orders have no place on the map yet.";
  }
  return null;
}

interface Props {
  operatorId: number | null;
  onChange: (operatorId: number | null) => void;
  /** The chosen operator's zones, once loaded. */
  zoneIds: number[] | undefined;
  /** True when those zones could not be loaded. */
  failed: boolean;
}

/** The server decides who is listed: an operator gets only their own entry (D-064). */
export function MapFilters({ operatorId, onChange, zoneIds, failed }: Props) {
  const { data: operators, isError } = useGetOperatorsQuery(undefined, { refetchOnMountOrArgChange: FRESH_FOR });
  const text = message(operators, isError, zoneIds, failed);
  return (
    <div className="control">
      <label>
        Operator
        <select
          value={operatorId ?? ""}
          disabled={!operators || operators.length === 0}
          onChange={(event) => onChange(event.target.value === "" ? null : Number(event.target.value))}
        >
          <option value="">No operator chosen</option>
          {operators?.map((operator) => (
            <option key={operator.operator_id} value={operator.operator_id}>
              Operator {operator.operator_id} ({count(operator.active_order_count, "active order")})
            </option>
          ))}
        </select>
      </label>
      {text && <p className="hint">{text}</p>}
    </div>
  );
}
