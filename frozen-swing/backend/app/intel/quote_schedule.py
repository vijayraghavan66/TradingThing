"""Bounded quote scheduling: held symbols on every pass, candidates round-robin."""


class QuoteSchedule:
    def __init__(self, batch_size=200, max_batches=2):
        if not 1 <= batch_size <= 200 or not 1 <= max_batches <= 3:
            raise ValueError('Invalid quote request budget')
        self.batch_size = batch_size
        self.max_batches = max_batches
        self.cursor = None

    def plan(self, held, candidates):
        held = sorted(set(held))
        others = sorted(set(candidates) - set(held))
        if len(held) > self.batch_size * self.max_batches:
            raise ValueError('Held positions exceed the entire quote budget')
        capacity = self.batch_size * self.max_batches - len(held)
        if others and capacity:
            from bisect import bisect_right
            offset = bisect_right(others, self.cursor) if self.cursor is not None else 0
            chosen = (others[offset:] + others[:offset])[:capacity]
        else:
            chosen = []
        symbols = held + chosen
        held_count = len(held)
        for i in range(0, len(symbols), self.batch_size):
            batch = symbols[i:i+self.batch_size]
            yield batch
            # A transport failure must not acknowledge an unqueried batch.
            if i + len(batch) > held_count:
                self.cursor = batch[-1]
