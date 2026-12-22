// Text helpers the tests share: read a repo file, flatten whitespace, cut a section out of a
// markdown file, and parse a template's front block.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export const ROOT = fileURLToPath(new URL('..', import.meta.url));

// A file of the repo, by its path from the repo root.
export const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), 'utf8');

export const flat = (s) => s.replace(/\s+/g, ' ');

// `text` from `start` up to (not including) `end`, or to the end when `end` is missing or absent.
export const section = (text, start, end) => {
  const i = text.indexOf(start);
  assert.ok(i >= 0, `section ${start}`);
  const j = end ? text.indexOf(end, i + start.length) : -1;
  return text.slice(i, j >= 0 ? j : undefined);
};

// The front block of a template, as {key: {value, comment}} with the comment lines just above it.
export function frontEntries(text) {
  const lines = text.split('\n');
  const fences = lines.map((l, i) => (l.trim() === '---' ? i : -1)).filter((i) => i >= 0);
  assert.ok(fences.length >= 2, 'a front block');
  const out = {};
  let comment = [];
  for (const raw of lines.slice(fences[0] + 1, fences[1])) {
    const line = raw.trim();
    if (line.startsWith('#')) { comment.push(line.slice(1).trim()); continue; }
    if (!line.includes(':')) continue;
    const k = line.slice(0, line.indexOf(':')).trim();
    out[k] = { value: line.slice(line.indexOf(':') + 1).trim(), comment: comment.join(' ') };
    comment = [];
  }
  return out;
}

// The front block of a template, as {key: value}.
export const frontBlock = (text) =>
  Object.fromEntries(Object.entries(frontEntries(text)).map(([k, e]) => [k, e.value]));
