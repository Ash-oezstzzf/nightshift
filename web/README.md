# Nightshift web app

Angular 22: standalone components, signals, no zone.js. `../docs/design-system.md` is the visual contract
and `../SPEC.md` sections 10 to 12 are the API, replay and security contracts.

## Commands

| Command                                | What it does                                                                                    |
| -------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `npm start`                            | Development server on port 4200; `/api` goes to the server on 127.0.0.1:8000                    |
| `npm run build`                        | Production build in `dist/nightshift-web/browser`                                               |
| `npm run build:pages`                  | Recorded runs only, for static hosting under `/nightshift/`, in `dist/nightshift-pages/browser` |
| `npm run mock`                         | Serves the production build with a mock API on http://127.0.0.1:4310                            |
| `npm run test:ci`                      | Unit tests once, with coverage (at least 80% of statements)                                     |
| `npm run lint`, `npm run format:check` | ESLint and Prettier                                                                             |
| `npm run replays:sample`               | Writes the sample recordings in `public/replays` from the fixtures                              |

`npm run mock` needs a build first. Its states, sign-in names and settings are described at the top of
`scripts/mock-api.mjs`.

## Where things are

- `src/app/core`: API types and client, session, guards, connection, event stream, replay, incident source
- `src/app/shared`: status pill, icons, dialogs, evidence chips, sparkline, messages
- `src/app/shell`: header, shift clock, banners
- `src/app/features`: one folder per page, loaded on demand
- `src/styles`: all CSS. The Content-Security-Policy allows no inline styles, so components have none
- `src/testing`: fixtures for every API answer and incident outcome, and test helpers

An incident is always shown through `IncidentSource` (`core/incident-source.ts`), which has a live and a
replay implementation, so the view does not know which one it has.
