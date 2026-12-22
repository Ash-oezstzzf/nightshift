// GitHub Pages answers unknown paths with 404.html. A copy of index.html there makes deep links such as
// /nightshift/replays/<id> open the app.
import { copyFile } from 'node:fs/promises';

const dir = new URL('../dist/nightshift-pages/browser/', import.meta.url);
await copyFile(new URL('index.html', dir), new URL('404.html', dir));
