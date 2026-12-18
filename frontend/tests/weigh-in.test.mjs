import test from "node:test";
import assert from "node:assert/strict";
import { readBirdWeights } from "../src/features/poultry/utils/weigh-in.ts";

test("ten readings keep entry order and repeated weights even with a wide range", () => {
  assert.deepEqual(readBirdWeights("330 765 770\n780 785 795 795\t800 804, 1266"), {
    weights: [330, 765, 770, 780, 785, 795, 795, 800, 804, 1266],
    average: 789, low: 330, high: 1266,
  });
});

test("rounds positive half grams up and accepts a single bird", () => {
  assert.equal(readBirdWeights("800 801").average, 801);
  assert.deepEqual(readBirdWeights(" 330 ").weights, [330]);
});

test("ambiguous thousands, empty readings and invalid grams cannot silently change the count", () => {
  for (const text of ["", "1,266", "330 1,266", "330,,700", "330 0", "330 -4", "900.1", "1e3", "5kg", "2147483648"]) {
    assert.ok(readBirdWeights(text).error, text);
  }
});
