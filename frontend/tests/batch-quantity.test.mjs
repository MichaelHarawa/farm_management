import test from "node:test";
import assert from "node:assert/strict";
import { getBatchQuantityDisplay } from "../src/features/poultry/utils/batch-quantity.ts";

const booking = {
  status: "booked",
  quantity: 0,
  expected_quantity: 220,
  actual_quantity_received: null,
};

test("220 booked chicks display without becoming received stock", () => {
  assert.deepEqual(getBatchQuantityDisplay(booking), {
    quantity: 220,
    label: "Booked chicks",
  });
  assert.equal(booking.quantity, 0);
  assert.equal(booking.actual_quantity_received, null);
});

test("marking delivered still shows expected chicks before actual confirmation", () => {
  assert.deepEqual(getBatchQuantityDisplay({ ...booking, status: "delivered" }), {
    quantity: 220,
    label: "Expected chicks",
  });
});

test("after confirmation, every production status displays actual arrivals even for a short delivery", () => {
  for (const status of ["planned", "active", "mature", "selling", "closed"]) {
    assert.deepEqual(getBatchQuantityDisplay({
      ...booking, status, quantity: 215, actual_quantity_received: 215,
    }), { quantity: 215, label: "Initial birds" });
  }
});

test("legacy records fall back to quantity when the stage-specific count is missing", () => {
  for (const status of ["booked", "delivered", "planned", "active", "closed"]) {
    assert.equal(getBatchQuantityDisplay({ status, quantity: 120 }).quantity, 120);
    assert.equal(getBatchQuantityDisplay({
      status, quantity: 120, expected_quantity: null, actual_quantity_received: null,
    }).quantity, 120);
  }
});

test("zero counts do not fall back to expected or legacy stock", () => {
  assert.equal(getBatchQuantityDisplay({ ...booking, expected_quantity: 0 }).quantity, 0);
  assert.equal(getBatchQuantityDisplay({
    ...booking, status: "active", quantity: 220, actual_quantity_received: 0,
  }).quantity, 0);
  assert.equal(getBatchQuantityDisplay({ ...booking, status: "active" }).quantity, 0);
});
