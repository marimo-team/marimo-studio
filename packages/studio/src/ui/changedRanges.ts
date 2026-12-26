/**
 * Find what differs between two versions of a source file, so an editor can
 * take the newer one and leave the text both hold in place.
 *
 * Lines that appear once in both versions and keep their order anchor the
 * comparison, as in a patience diff. A line both hold more than once, such as
 * a closing tag, counts as unchanged only next to an anchor, so two different
 * blocks never match by their closing tags alone. The cost grows with
 * n log n in the number of lines, whatever they hold.
 *
 * @module
 */

/** Text `[fromA, toA)` of one version stands as `[fromB, toB)` in the other. */
export interface Range {
  readonly fromA: number;
  readonly toA: number;
  readonly fromB: number;
  readonly toB: number;
}

/** Two lines with the same text, by their index in each version. */
interface Match {
  readonly a: number;
  readonly b: number;
  readonly previous: Match | undefined;
}

const linesOf = (text: string): ReadonlyArray<string> => text.match(/[^\n]*\n|[^\n]+/g) ?? [];

/** Each line that appears once in `lines`, with its index, in order. */
const single = (lines: ReadonlyArray<string>): ReadonlyMap<string, number> => {
  const found = new Map<string, number>();
  const repeated = new Set<string>();
  for (const [index, line] of lines.entries()) {
    if (found.has(line)) {
      repeated.add(line);
    }
    found.set(line, index);
  }
  for (const line of repeated) {
    found.delete(line);
  }
  return found;
};

/** The most lines that appear once in both versions and keep their order. */
const anchors = (a: ReadonlyArray<string>, b: ReadonlyArray<string>): ReadonlyArray<Match> => {
  const there = single(b);
  // `ends[n]` ends the run of n + 1 matches whose last line comes first in `b`.
  const ends: Array<Match> = [];
  for (const [line, index] of single(a)) {
    const match = there.get(line);
    if (match === undefined) {
      continue;
    }
    let low = 0;
    let high = ends.length;
    while (low < high) {
      const middle = (low + high) >> 1;
      if (ends[middle].b < match) {
        low = middle + 1;
      } else {
        high = middle;
      }
    }
    ends[low] = { a: index, b: match, previous: ends[low - 1] };
  }
  const run: Array<Match> = [];
  for (let match = ends.at(-1); match !== undefined; match = match.previous) {
    run.push(match);
  }
  return run.reverse();
};

/** Half of a surrogate pair counts as a word character, so no range splits one. */
const inWord = (text: string, at: number): boolean =>
  /^[\p{L}\p{N}\p{Cs}_]$/u.test(text.charAt(at));

/** Whether a word of `text` continues across offset `at`. */
const splits = (text: string, at: number): boolean => inWord(text, at - 1) && inWord(text, at);

/** `range` without the whole words that both versions start or end it with. */
const trimmed = (before: string, after: string, range: Range): Range => {
  let { fromA, toA, fromB, toB } = range;
  while (fromA < toA && fromB < toB && before[fromA] === after[fromB]) {
    fromA += 1;
    fromB += 1;
  }
  while (fromA > range.fromA && (splits(before, fromA) || splits(after, fromB))) {
    fromA -= 1;
    fromB -= 1;
  }
  while (toA > fromA && toB > fromB && before[toA - 1] === after[toB - 1]) {
    toA -= 1;
    toB -= 1;
  }
  while (toA < range.toA && (splits(before, toA) || splits(after, toB))) {
    toA += 1;
    toB += 1;
  }
  return { fromA, toA, fromB, toB };
};

/** The characters in the lines `[from, to)`. */
const length = (lines: ReadonlyArray<string>, from: number, to: number): number =>
  lines.slice(from, to).reduce((total, line) => total + line.length, 0);

/** The ranges of `before` that `after` changes, in order. */
export const changedRanges = (before: string, after: string): ReadonlyArray<Range> => {
  const a = linesOf(before);
  const b = linesOf(after);
  const ranges: Array<Range> = [];
  let lineA = 0;
  let lineB = 0;
  let fromA = 0;
  let fromB = 0;
  for (const end of [...anchors(a, b), { a: a.length, b: b.length }]) {
    while (lineA < end.a && lineB < end.b && a[lineA] === b[lineB]) {
      fromA += a[lineA].length;
      fromB += b[lineB].length;
      lineA += 1;
      lineB += 1;
    }
    let lastA = end.a;
    let lastB = end.b;
    while (lastA > lineA && lastB > lineB && a[lastA - 1] === b[lastB - 1]) {
      lastA -= 1;
      lastB -= 1;
    }
    const toA = fromA + length(a, lineA, lastA);
    const toB = fromB + length(b, lineB, lastB);
    if (toA > fromA || toB > fromB) {
      ranges.push(trimmed(before, after, { fromA, toA, fromB, toB }));
    }
    // The next range starts after the unchanged lines and the anchor.
    fromA = toA + length(a, lastA, end.a + 1);
    fromB = toB + length(b, lastB, end.b + 1);
    lineA = end.a + 1;
    lineB = end.b + 1;
  }
  return ranges;
};
