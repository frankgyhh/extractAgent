# ChemExtract Agent Frontend

Vue 3 + TypeScript task workspace for the asynchronous ChemExtract Agent API. It covers the
real workflow rather than simulating extraction in the browser:

1. upload a chemistry PDF;
2. define the natural-language extraction target and canonical fields;
3. create an idempotent background task;
4. poll Worker progress;
5. inspect experiment → field → source-evidence results;
6. export the completed task as JSON or Excel.

## Local development

Requirements: Node.js `^22.18.0` or `>=24.12.0` and a running FastAPI service on port `8000`.

```sh
npm install
npm run dev
```

Vite listens on `http://127.0.0.1:5173` and proxies `/api` and `/health` to
`http://127.0.0.1:8000`. To use a separately hosted API, copy `.env.example` to `.env.local`
and set `VITE_API_BASE_URL`.

## Quality gates

```sh
npm run lint
npm run type-check
npm run test:unit -- --run
npm run build
```

The browser never runs PDF parsing, OCR, retrieval, or LLM calls. Those expensive operations
remain behind the FastAPI → Redis queue → Worker boundary.
