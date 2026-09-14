# shortlist dashboard

Next.js 15, App Router, TypeScript strict, Tailwind v4. Reads the FastAPI
service; writes nothing except a skip verdict and watchlist edits.

## Running it

    SHORTLIST_API_URL=http://127.0.0.1:8000 npm run dev

`SHORTLIST_API_URL` is read on the server only. The browser never talks to the
API directly, so the API does not need to be publicly reachable and no token
ever reaches a client bundle.

## Deploying

Vercel, with `SHORTLIST_API_URL` set to the deployed API. Every page is
dynamic: a prerendered queue would show whatever the database held at build
time.
