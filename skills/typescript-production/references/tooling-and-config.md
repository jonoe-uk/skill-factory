# Tooling and configuration

Copy these, then adjust. Each setting has its reason next to it, so you can decide when a
project genuinely needs something different.

## tsconfig.json (Node service, library or CLI)

```jsonc
{
  "compilerOptions": {
    "target": "ES2023",
    "module": "NodeNext",            // follows package.json "type"; real Node ESM semantics
    "moduleResolution": "NodeNext",
    "lib": ["ES2023"],

    "strict": true,
    "noUncheckedIndexedAccess": true,     // arr[i] and record[k] are T | undefined
    "exactOptionalPropertyTypes": true,   // `x?: string` does not accept explicit undefined
    "noImplicitOverride": true,
    "noImplicitReturns": true,
    "noFallthroughCasesInSwitch": true,
    "noPropertyAccessFromIndexSignature": true, // forces obj["key"] for dynamic keys

    "verbatimModuleSyntax": true,  // `import type` is explicit; no surprise side effects
    "isolatedModules": true,       // every file can be compiled alone (esbuild, swc, tsx)
    "resolveJsonModule": true,
    "skipLibCheck": true,

    "outDir": "dist",
    "rootDir": "src",
    "declaration": true,
    "sourceMap": true
  },
  "include": ["src"]
}
```

For apps built by a bundler (Next.js, Vite), change only module settings:
`"module": "ESNext"`, `"moduleResolution": "Bundler"`, `"noEmit": true`, add `"DOM"`,
`"DOM.Iterable"` to `lib`, and `"jsx": "preserve"` (Next.js) or `"react-jsx"` (Vite).
Keep every strictness flag.

In a monorepo, put the strict flags in `tsconfig.base.json` and have each package
`extends` it, so no package quietly loosens them.

### Turning strictness on in an existing codebase

Don't flip everything at once and leave the build red. Enable one flag, fix or mark the
errors (`// TODO(strict):` with `@ts-expect-error`), merge, repeat. Order that pays off
fastest: `strict`, `noUncheckedIndexedAccess`, `noImplicitOverride`,
`exactOptionalPropertyTypes`.

## eslint.config.js

```js
// @ts-check
import eslint from "@eslint/js";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist", "coverage", "**/*.gen.ts"] },
  eslint.configs.recommended,
  tseslint.configs.strictTypeChecked,
  tseslint.configs.stylisticTypeChecked,
  {
    languageOptions: {
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
    rules: {
      "@typescript-eslint/no-floating-promises": "error",
      "@typescript-eslint/no-misused-promises": "error",
      "@typescript-eslint/switch-exhaustiveness-check": "error",
      "@typescript-eslint/consistent-type-imports": "error",
      "@typescript-eslint/no-non-null-assertion": "error",
      "@typescript-eslint/ban-ts-comment": ["error", { "ts-expect-error": "allow-with-description" }],
      "no-console": ["error", { allow: ["warn", "error"] }],
    },
  },
  {
    files: ["**/*.test.ts", "**/*.spec.ts"],
    rules: { "@typescript-eslint/no-non-null-assertion": "off" },
  },
);
```

Type-aware rules (`*TypeChecked`) are the point: `no-floating-promises`,
`no-unsafe-*` and `switch-exhaustiveness-check` need type information and catch the bugs
that plain syntax rules can't. Add `eslint-plugin-react-hooks` and `@next/eslint-plugin-next`
for React and Next.js projects.

Keep formatting out of ESLint: Prettier (or Biome) formats, ESLint finds bugs.

## package.json scripts

```json
{
  "type": "module",
  "engines": { "node": ">=22" },
  "packageManager": "pnpm@<version>",
  "scripts": {
    "dev": "tsx watch src/index.ts",
    "build": "tsc -p tsconfig.json",
    "start": "node dist/index.js",
    "typecheck": "tsc --noEmit",
    "lint": "eslint .",
    "format": "prettier --write .",
    "format:check": "prettier --check .",
    "test": "vitest run",
    "test:watch": "vitest",
    "check": "pnpm typecheck && pnpm lint && pnpm format:check && pnpm test"
  }
}
```

## Git hooks

lefthook or husky + lint-staged: format and lint staged files on commit, and run
`typecheck` on push. Hooks are a convenience; CI is the gate.

## CI (GitHub Actions)

```yaml
name: ci
on: [pull_request, push]
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: pnpm/action-setup@v4
      - uses: actions/setup-node@v4
        with: { node-version-file: .nvmrc, cache: pnpm }
      - run: pnpm install --frozen-lockfile
      - run: pnpm check
      - run: pnpm build
```

`--frozen-lockfile` fails the build if `package.json` and the lockfile disagree, so CI
tests exactly what will be deployed.

## Dependencies

- Renovate or Dependabot for updates; `pnpm audit` in CI for known vulnerabilities.
- Pin the toolchain (`packageManager`, `.nvmrc`) so every machine and CI run uses the same versions.
- After adding or upgrading libraries, run `npx library-skills --claude` so any skills
  those libraries ship are linked into `.agents/` and `.claude/skills/`. Commit the links.

## Docker (Node service)

```dockerfile
FROM node:22-slim AS build
WORKDIR /app
RUN corepack enable
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY . .
RUN pnpm build && pnpm prune --prod

FROM node:22-slim
WORKDIR /app
ENV NODE_ENV=production
COPY --from=build /app/node_modules ./node_modules
COPY --from=build /app/dist ./dist
COPY package.json ./
USER node
EXPOSE 3000
CMD ["node", "dist/index.js"]
```

Run as the non-root `node` user, configure through environment variables only, and
handle `SIGTERM` so in-flight requests finish before the container stops.
