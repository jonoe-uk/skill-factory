# Frontend: React and Next.js

## Next.js App Router defaults

- **Server Components by default.** Add `"use client"` only to the components that need
  state, effects or browser APIs, as far down the tree as possible. Everything above
  stays on the server and ships no JavaScript.
- **Fetch data on the server** in Server Components or route handlers. Secrets and API
  keys stay server-side; anything in a `NEXT_PUBLIC_` variable is public.
- **Server Actions are public endpoints.** Validate their input with Zod and check the
  session inside every action, exactly as for an API route, because anyone can call
  them with any arguments.
- Keep tokens out of the browser: an httpOnly session cookie, with the server calling the
  backend on the user's behalf. JavaScript-readable tokens (`localStorage`) are stolen by
  any XSS.

## Client-side state

- Server state (anything fetched): TanStack Query. It handles caching, retries,
  deduplication and stale data, which hand-rolled `useEffect` + `useState` gets wrong.
- Form state: React Hook Form with `zodResolver`, reusing the same schema the server
  validates with.
- Global client state: keep it small. Context for rarely changing values (theme,
  session); Zustand if you really need a store.
- Model UI states as a discriminated union (`idle | loading | success | error`), not
  several booleans that can contradict each other.

## Calling a typed backend (FastAPI or any OpenAPI service)

Generate types from the spec rather than copying them:

```bash
pnpm add openapi-fetch
pnpm add -D openapi-typescript
pnpm exec openapi-typescript http://localhost:8000/openapi.json -o src/api/schema.gen.ts
```

```ts
// src/api/client.ts
import createClient from "openapi-fetch";
import type { paths } from "./schema.gen";

export const api = createClient<paths>({ baseUrl: process.env.API_URL });

const { data, error } = await api.GET("/api/v1/invoices/{invoice_id}", {
  params: { path: { invoice_id: id } },
  signal: AbortSignal.timeout(5_000),
});
```

- Commit the generated file and regenerate it in CI from the backend's exported
  `openapi.json`; fail CI if it changes unexpectedly. A changed field then breaks the
  frontend build instead of production.
- Exclude `*.gen.ts` from linting and never edit it by hand.
- Give backend routes stable operation IDs so generated names are readable.

## Rendering safety

- Never pass user or API content to `dangerouslySetInnerHTML`. If HTML or Markdown must
  be rendered, sanitise it (DOMPurify) with an allowlist.
- Don't build URLs from user input into `href` without checking the scheme; a
  `javascript:` URL runs code.
- Validate data from `localStorage`, URL params and `postMessage` with Zod before use.

## Accessibility (required, not polish)

- Semantic elements first: `button` for actions, `a` for navigation, real `label`s for inputs.
- Everything works by keyboard, with visible focus.
- Images have `alt` text (empty `alt=""` for decorative ones).
- Use `eslint-plugin-jsx-a11y` and test with Playwright's `getByRole` locators, which fail
  when the accessible name is missing.

## Performance

- Measure before optimising (React DevTools Profiler, Lighthouse, Web Vitals).
- Keep client bundles small: dynamic `import()` for heavy, rarely used components.
- Stable keys in lists (an ID, never the array index for reorderable lists).
- `useMemo`/`useCallback` only where profiling shows re-render cost.
