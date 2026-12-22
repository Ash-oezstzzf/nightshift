// Writes the sample recordings from the fixtures to public/replays. Recorded runs from
// scripts/record_replays.py replace them later, so this never touches files that are not samples.
import { readFile, writeFile } from 'node:fs/promises';
import { fixtures } from './lib-fixtures.mjs';

const dir = new URL('../public/replays/', import.meta.url);

let recorded = [];
try {
  recorded = JSON.parse(await readFile(new URL('index.json', dir), 'utf8')).filter(
    (e) => !e.sample,
  );
} catch {
  // No index yet.
}
for (const replay of fixtures.SAMPLE_REPLAYS) {
  await writeFile(new URL(`${replay.id}.json`, dir), `${JSON.stringify(replay, null, 1)}\n`);
}
const index = [...recorded, ...fixtures.SAMPLE_INDEX];
await writeFile(new URL('index.json', dir), `${JSON.stringify(index, null, 2)}\n`);
process.stdout.write(`${fixtures.SAMPLE_REPLAYS.length} samples written\n`);
