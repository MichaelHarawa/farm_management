/** One negative observation on an explicit diagnostic read. Never adjust system time. */
export function rollbackClock() {
  let armed = false;
  return {
    now() {
      if (!armed) return Date.now();
      armed = false;
      return Date.now() - 86_400_000;
    },
    async probe(read: () => Promise<unknown>) {
      if (armed) throw new Error('financial_compartment_busy');
      armed = true;
      try { await read(); }
      finally { armed = false; }
      throw new Error('financial_rollback_not_refused');
    },
  };
}
