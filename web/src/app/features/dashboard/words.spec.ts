import { formatMoment, humanize, tileValue } from './words';

describe('dashboard words', () => {
  it('writes moments in local time', () => {
    const local = new Date(2026, 11, 7, 9, 5, 3);
    expect(formatMoment(local.toISOString())).toBe('7 Dec 2026, 09:05');
    expect(formatMoment(local.toISOString(), true)).toBe('7 Dec 2026, 09:05:03');
    expect(formatMoment('soon')).toBe('soon');
  });

  it('writes values and names', () => {
    expect(tileValue('rps', 13.57)).toBe('13.6');
    expect(tileValue('p99_ms', 674.2)).toBe('674 ms');
    expect(tileValue('p99_ms', undefined)).toBe('No data');
    expect(humanize('leak_per_tick')).toBe('Leak per tick');
  });
});
