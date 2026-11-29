import type { PoultryBatch } from "../types";

type BatchQuantity = Pick<
  PoultryBatch,
  "status" | "quantity" | "expected_quantity" | "actual_quantity_received"
>;

// Bookings (including those marked delivered) establish stock only when
// actual arrival is confirmed. Use this readout for display, not flock maths.
export function getBatchQuantityDisplay(batch: BatchQuantity) {
  if (batch.status === "booked" || batch.status === "delivered") {
    return {
      quantity: batch.expected_quantity ?? batch.quantity,
      label: batch.status === "booked" ? "Booked chicks" : "Expected chicks",
    };
  }

  return {
    quantity: batch.actual_quantity_received ?? batch.quantity,
    label: "Initial birds",
  };
}
