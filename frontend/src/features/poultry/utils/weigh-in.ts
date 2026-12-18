/** Keep the entry order so staff can recheck a particular scale reading. */
export function readBirdWeights(text: string) {
  if (!text.trim()) return { error: "Enter a weight for each bird." };
  // A comma in 1,266 would otherwise turn one bird into two.
  if (/\b\d{1,2},\d{3}\b/.test(text)) {
    return { error: "Use spaces between readings and write 1266 without a thousands separator." };
  }
  const parts = text.trim().split(/\s*,\s*|\s+/);
  const invalid = parts.findIndex((part) => !/^\d+$/.test(part) || Number(part) < 1 || Number(part) > 2147483647);
  if (invalid >= 0) return { error: `Reading ${invalid + 1} needs a positive whole number of grams.` };

  const weights = parts.map(Number);
  const mean = weights.reduce((total, grams) => total + grams, 0) / weights.length;
  return {
    weights,
    average: Math.round(mean),
    low: weights.reduce((min, w) => Math.min(min, w)),
    high: weights.reduce((max, w) => Math.max(max, w)),
  };
}
